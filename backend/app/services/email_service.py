"""Serviço de envio de NFS-e (XML + DANFSe em PDF) por e-mail via SMTP configurado por Prestador."""

from __future__ import annotations

from email.message import EmailMessage
import html
import ipaddress
import json
import os
from pathlib import Path
import re
import smtplib
import socket
from typing import Any, Dict, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.config import allow_private_smtp, is_desktop_smtp_ui_allowed, load_dotenv_if_present
from app.database import SessionLocal, engine
from app.models import Client, Invoice, SystemSetting

SMTP_DEFAULT_SETTING_KEY = "desktop_smtp_default"

EMAIL_TEMPLATE_PLACEHOLDERS = (
    "{{tomador}}",
    "{{prestador}}",
    "{{numero}}",
    "{{valor}}",
    "{{competencia}}",
    "{{chave}}",
)


def _format_brl(value: Optional[float]) -> str:
    return f"R$ {float(value or 0.0):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _sanitize_smtp_header(value: Optional[str]) -> str:
    """Remove CR/LF e caracteres de controle para evitar SMTP Header Injection e ValueError no EmailMessage."""
    cleaned = re.sub(r"[\r\n\u2028\u2029\x00-\x1f\x7f]+", " ", str(value or ""))
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def _validate_single_email(raw: Optional[str], field_label: str = "e-mail") -> str:
    val = (raw or "").strip()
    if not val:
        return ""
    if re.search(r"[\r\n\u2028\u2029\x00-\x1f\x7f,;]", val) or not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", val):
        raise HTTPException(status_code=400, detail=f"Endereço de {field_label} inválido.")
    return val


def _is_blocked_ssrf_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def _validate_smtp_host_ssrf(host: str, port: int) -> None:
    """Bloqueia destinos SMTP em loopback/rede privada/link-local (proteção SSRF), salvo `NFSE_ALLOW_PRIVATE_SMTP=1`."""
    if allow_private_smtp():
        return
    clean = (host or "").strip().strip("[]").lower()
    if not clean:
        raise HTTPException(status_code=400, detail="Servidor SMTP (host) inválido.")
    if clean in {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"} or clean.endswith(".local"):
        raise HTTPException(
            status_code=400,
            detail="Servidor SMTP apontando para endereço local/privado bloqueado por segurança (SSRF).",
        )
    try:
        ip_lit = ipaddress.ip_address(clean)
        if _is_blocked_ssrf_ip(ip_lit):
            raise HTTPException(
                status_code=400,
                detail="Servidor SMTP apontando para endereço IP privado/loopback/metadados bloqueado por segurança (SSRF).",
            )
        return
    except ValueError:
        pass

    try:
        infos = socket.getaddrinfo(clean, int(port or 587), type=socket.SOCK_STREAM)
    except OSError:
        # Host não resolvido localmente (ex.: ambiente offline ou teste com SMTP mockado)
        return

    for info in infos:
        addr = info[4][0]
        try:
            resolved_ip = ipaddress.ip_address(addr.split("%", 1)[0])
        except ValueError:
            continue
        if _is_blocked_ssrf_ip(resolved_ip):
            raise HTTPException(
                status_code=400,
                detail="Servidor SMTP resolve para endereço privado/loopback bloqueado por segurança (SSRF).",
            )


def _extract_competencia_label(invoice: Invoice) -> str:
    if invoice.payload_dps_json:
        try:
            payload = json.loads(invoice.payload_dps_json)
            dc = str(payload.get("data_competencia") or "").strip()
            if re.match(r"^\d{4}-\d{2}-\d{2}", dc):
                return f"{dc[5:7]}/{dc[0:4]}"
            if re.match(r"^\d{4}-\d{2}$", dc):
                return f"{dc[5:7]}/{dc[0:4]}"
            if dc:
                return dc
        except Exception:
            pass
    if invoice.data_emissao:
        try:
            return invoice.data_emissao.strftime("%m/%Y")
        except Exception:
            pass
    return "-"


class EmailService:
    """Envia o XML e o DANFSe (PDF) da NFS-e para o tomador utilizando o SMTP do Prestador ou o fallback global."""

    @staticmethod
    def obter_defaults_env() -> Dict[str, Any]:
        """Lê as variáveis DEFAULT_SMTP_* / SMTP_* do ambiente sem expor a senha em texto claro."""
        load_dotenv_if_present()
        env_host = (os.getenv("DEFAULT_SMTP_HOST") or os.getenv("SMTP_HOST") or "").strip()
        env_user = (os.getenv("DEFAULT_SMTP_USER") or os.getenv("SMTP_USER") or "").strip()
        env_pass = os.getenv("DEFAULT_SMTP_PASSWORD") or os.getenv("SMTP_PASSWORD") or ""
        port_raw = (os.getenv("DEFAULT_SMTP_PORT") or os.getenv("SMTP_PORT") or "587").strip()
        try:
            env_port = int(port_raw) if port_raw else 587
        except ValueError:
            env_port = 587
        env_from = (os.getenv("DEFAULT_SMTP_FROM") or os.getenv("SMTP_FROM") or env_user).strip()
        env_tls_raw = (os.getenv("DEFAULT_SMTP_TLS") or os.getenv("SMTP_TLS") or "1").strip().lower()
        env_tls = env_tls_raw not in ("0", "false", "no")
        has_any = bool(env_host or env_user or env_from)
        return {
            "configured": bool(env_host and env_user and env_pass),
            "has_env_values": has_any,
            "smtp_host": env_host,
            "smtp_port": env_port,
            "smtp_user": env_user,
            "smtp_from": env_from,
            "smtp_tls": 1 if env_tls else 0,
            "has_password": bool(env_pass),
        }

    @staticmethod
    def obter_env_smtp_password() -> str:
        """Retorna a senha SMTP padrão configurada no ambiente (uso exclusivo interno no backend)."""
        load_dotenv_if_present()
        return os.getenv("DEFAULT_SMTP_PASSWORD") or os.getenv("SMTP_PASSWORD") or ""

    @staticmethod
    def _read_desktop_smtp_row(db: Optional[Session] = None) -> Optional[SystemSetting]:
        own_session = db is None
        session = db or SessionLocal()
        try:
            row = session.query(SystemSetting).filter(SystemSetting.key == SMTP_DEFAULT_SETTING_KEY).first()
            if row is not None and own_session:
                # Carrega atributos antes de fechar a sessão
                _ = (row.value, row.secret_value, row.updated_by, row.updated_at)
                session.expunge(row)
            return row
        except Exception:
            return None
        finally:
            if own_session:
                session.close()

    @classmethod
    def obter_defaults_desktop_db(cls, db: Optional[Session] = None) -> Dict[str, Any]:
        """Lê o SMTP padrão salvo no banco local pelo app Desktop Tauri (sem expor a senha)."""
        row = cls._read_desktop_smtp_row(db)
        data: Dict[str, Any] = {}
        if row and row.value:
            try:
                parsed = json.loads(row.value)
                if isinstance(parsed, dict):
                    data = parsed
            except Exception:
                data = {}
        host = str(data.get("smtp_host") or "").strip()
        user = str(data.get("smtp_user") or "").strip()
        from_addr = str(data.get("smtp_from") or user).strip()
        try:
            port = int(data.get("smtp_port") or 587)
        except (TypeError, ValueError):
            port = 587
        tls = 1 if data.get("smtp_tls", True) not in (0, False, "0", "false") else 0
        has_pass = bool(row and row.secret_value)
        has_any = bool(host or user or from_addr)
        return {
            "configured": bool(host and user and has_pass),
            "has_env_values": has_any,
            "smtp_host": host,
            "smtp_port": port,
            "smtp_user": user,
            "smtp_from": from_addr,
            "smtp_tls": tls,
            "has_password": has_pass,
            "source": "desktop_db" if (has_any or has_pass) else "none",
        }

    @classmethod
    def obter_defaults_sistema(cls, db: Optional[Session] = None) -> Dict[str, Any]:
        """Resolve o SMTP padrão do sistema: prioriza `.env` e usa `system_settings` no app Tauri Desktop."""
        env_cfg = cls.obter_defaults_env()
        if env_cfg["has_env_values"] or env_cfg["has_password"]:
            return {**env_cfg, "source": "env"}

        if is_desktop_smtp_ui_allowed(engine.dialect.name):
            db_cfg = cls.obter_defaults_desktop_db(db)
            if db_cfg["has_env_values"] or db_cfg["has_password"]:
                return db_cfg

        return {**env_cfg, "source": "none"}

    @classmethod
    def obter_senha_padrao(cls, db: Optional[Session] = None) -> str:
        """Retorna a senha SMTP padrão (`.env` ou `system_settings` no modo desktop; uso interno)."""
        env_pass = cls.obter_env_smtp_password()
        if env_pass:
            return env_pass
        if is_desktop_smtp_ui_allowed(engine.dialect.name):
            row = cls._read_desktop_smtp_row(db)
            if row and row.secret_value:
                return str(row.secret_value)
        return ""

    @classmethod
    def salvar_defaults_desktop_db(
        cls,
        db: Session,
        *,
        smtp_host: str,
        smtp_port: int,
        smtp_user: str,
        smtp_password: Optional[str],
        smtp_from: Optional[str],
        smtp_tls: bool,
        updated_by: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Persiste o SMTP padrão local no banco (senha cifrada via EncryptedString)."""
        host = _sanitize_smtp_header(smtp_host)
        user = _sanitize_smtp_header(smtp_user)
        from_addr = _sanitize_smtp_header(smtp_from) or user
        if not host or not user:
            raise HTTPException(status_code=400, detail="Informe o servidor SMTP (host) e o usuário SMTP.")
        if from_addr:
            _validate_single_email(from_addr, "remetente SMTP")

        row = db.query(SystemSetting).filter(SystemSetting.key == SMTP_DEFAULT_SETTING_KEY).first()
        existing_pwd = row.secret_value if row else None
        final_pwd = smtp_password if (smtp_password is not None and smtp_password != "") else existing_pwd
        if not final_pwd:
            raise HTTPException(status_code=400, detail="Informe a senha ou App Password SMTP.")

        payload_json = json.dumps(
            {
                "smtp_host": host,
                "smtp_port": int(smtp_port or 587),
                "smtp_user": user,
                "smtp_from": from_addr,
                "smtp_tls": 1 if smtp_tls else 0,
            },
            ensure_ascii=False,
        )
        if row is None:
            row = SystemSetting(
                key=SMTP_DEFAULT_SETTING_KEY,
                value=payload_json,
                secret_value=final_pwd,
                updated_by=updated_by,
            )
            db.add(row)
        else:
            row.value = payload_json
            row.secret_value = final_pwd
            row.updated_by = updated_by
        db.flush()
        return cls.obter_defaults_desktop_db(db)

    @classmethod
    def testar_config_smtp(
        cls,
        *,
        host: str,
        port: int,
        user: str,
        password: str,
        from_addr: str,
        tls: bool,
        destinatario_teste: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Valida conexão + autenticação SMTP e opcionalmente envia um e-mail de teste."""
        clean_host = _sanitize_smtp_header(host)
        clean_user = _sanitize_smtp_header(user)
        clean_from = _validate_single_email(from_addr or clean_user, "remetente SMTP")
        if not clean_host or not clean_user or not password:
            raise HTTPException(status_code=400, detail="Preencha host, usuário e senha SMTP para testar.")

        smtp_cfg = {
            "host": clean_host,
            "port": int(port or 587),
            "user": clean_user,
            "password": password,
            "from_addr": clean_from,
            "tls": bool(tls),
        }

        dest = _validate_single_email(destinatario_teste, "destinatário de teste") if destinatario_teste else ""
        if dest:
            msg = EmailMessage()
            msg["Subject"] = "NFSe Manager Pro — Teste de Configuração SMTP"
            msg["From"] = f'"NFSe Manager Pro" <{clean_from}>'
            msg["To"] = dest
            msg.set_content(
                "Parabéns! O servidor SMTP padrão do NFSe Manager Pro foi validado com sucesso neste computador."
            )
            cls._dispatch_smtp(smtp_cfg, msg)
            return {"sucesso": True, "mensagem": f"Conexão autenticada e e-mail de teste enviado para {dest}."}

        # Apenas valida conexão + STARTTLS + login sem disparar mensagem
        _validate_smtp_host_ssrf(smtp_cfg["host"], smtp_cfg["port"])
        smtp_cls = smtplib.SMTP_SSL if smtp_cfg["port"] == 465 else smtplib.SMTP
        in_auth = False
        try:
            with smtp_cls(smtp_cfg["host"], smtp_cfg["port"], timeout=15) as server:
                if smtp_cfg["port"] != 465 and smtp_cfg["tls"]:
                    server.starttls()
                in_auth = True
                server.login(smtp_cfg["user"], smtp_cfg["password"])
                in_auth = False
        except smtplib.SMTPAuthenticationError as exc:
            raise HTTPException(
                status_code=502,
                detail=(
                    f"Falha de autenticação SMTP ({clean_user}): usuário ou Senha de App rejeitados ({exc.smtp_code})."
                ),
            ) from exc
        except smtplib.SMTPServerDisconnected as exc:
            msg_err = (
                f"O servidor SMTP ({clean_host}:{smtp_cfg['port']}) encerrou a conexão durante a autenticação."
                if in_auth
                else f"Conexão encerrada inesperadamente por {clean_host}:{smtp_cfg['port']}. Verifique porta e TLS."
            )
            raise HTTPException(status_code=502, detail=msg_err) from exc
        except TimeoutError as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Tempo esgotado ao conectar em {clean_host}:{smtp_cfg['port']}. Verifique porta e firewall.",
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail=f"Falha ao conectar ao SMTP ({clean_host}:{smtp_cfg['port']}): {exc}"
            ) from exc

        return {"sucesso": True, "mensagem": f"Autenticação SMTP confirmada em {clean_host}:{smtp_cfg['port']}."}

    @staticmethod
    def obter_config_smtp(client_db: Optional[Client], db: Optional[Session] = None) -> Optional[Dict[str, Any]]:
        """Resolve as credenciais SMTP priorizando o Prestador, depois `.env` e por fim `system_settings` (Desktop)."""
        if client_db and client_db.smtp_host and client_db.smtp_user and client_db.smtp_password:
            return {
                "origem": "cliente",
                "host": client_db.smtp_host.strip(),
                "port": int(client_db.smtp_port or 587),
                "user": client_db.smtp_user.strip(),
                "password": client_db.smtp_password,
                "from_addr": (client_db.smtp_from or client_db.smtp_user).strip(),
                "tls": bool(client_db.smtp_tls if client_db.smtp_tls is not None else 1),
            }

        defaults = EmailService.obter_defaults_sistema(db)
        sys_pass = EmailService.obter_senha_padrao(db)
        if defaults["smtp_host"] and defaults["smtp_user"] and sys_pass:
            return {
                "origem": "sistema" if defaults.get("source") == "env" else "desktop_padrao",
                "host": defaults["smtp_host"],
                "port": defaults["smtp_port"],
                "user": defaults["smtp_user"],
                "password": sys_pass,
                "from_addr": defaults["smtp_from"] or defaults["smtp_user"],
                "tls": bool(defaults["smtp_tls"]),
            }

        return None

    @staticmethod
    def renderizar_template(
        template_text: Optional[str],
        client_db: Client,
        invoice: Invoice,
        *,
        escape_html: bool = False,
        single_line: bool = False,
    ) -> str:
        """Substitui placeholders {{tomador}}, {{prestador}}, {{numero}}, {{valor}}, {{competencia}} e {{chave}}."""
        raw = (template_text or "").strip()
        if not raw:
            return ""
        mapping = {
            "tomador": str(invoice.tomador_nome or "Cliente"),
            "prestador": str(client_db.razao_social or ""),
            "numero": str(invoice.numero or "-"),
            "valor": _format_brl(invoice.valor),
            "competencia": _extract_competencia_label(invoice),
            "chave": str(invoice.chave or "-"),
        }

        def _repl(match: re.Match[str]) -> str:
            key = match.group(1).strip().lower()
            val = mapping.get(key)
            if val is None:
                return match.group(0)
            return val

        rendered = re.sub(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}", _repl, raw)
        if single_line:
            rendered = re.sub(r"[\r\n]+", " ", rendered).strip()
        if escape_html:
            return html.escape(rendered).replace("\n", "<br>")
        return rendered

    @staticmethod
    def montar_html_resumo(client_db: Client, invoice: Invoice, mensagem_extra: Optional[str] = None) -> str:
        valor_bruto = _format_brl(invoice.valor)
        valor_liq = _format_brl(invoice.valor_liquido or invoice.valor)
        iss = _format_brl(invoice.valor_iss)
        ibs = _format_brl(invoice.valor_ibs)
        cbs = _format_brl(invoice.valor_cbs)

        msg_html = ""
        if mensagem_extra:
            msg_html = EmailService.renderizar_template(mensagem_extra, client_db, invoice, escape_html=True)
        elif getattr(client_db, "email_corpo_template", None):
            msg_html = EmailService.renderizar_template(
                client_db.email_corpo_template,
                client_db,
                invoice,
                escape_html=True,
            )

        bloco_msg = (
            f"<div style='margin: 14px 0; padding: 12px 14px; background: #f8fafc; border-left: 3px solid #3b82f6; border-radius: 6px; color: #334155; font-size: 13.5px; line-height: 1.55;'>{msg_html}</div>"
            if msg_html
            else ""
        )

        return f"""
        <div style="font-family: Arial, sans-serif; max-width: 640px; margin: 0 auto; border: 1px solid #e2e8f0; border-radius: 10px; overflow: hidden;">
            <div style="background: #0f172a; color: #ffffff; padding: 20px 24px;">
                <h2 style="margin: 0; font-size: 18px;">Nota Fiscal de Serviço Eletrônica (NFS-e Nacional)</h2>
                <p style="margin: 4px 0 0; font-size: 13px; color: #94a3b8;">{html.escape(client_db.razao_social or "")} — CNPJ: {html.escape(client_db.cnpj or "")}</p>
            </div>
            <div style="padding: 24px; background: #ffffff; color: #1e293b;">
                <p style="margin-top: 0;">Olá, <strong>{html.escape(invoice.tomador_nome or "Cliente")}</strong>,</p>
                <p>Seguem em anexo o arquivo <strong>XML</strong> e o <strong>DANFSe (PDF)</strong> referentes à Nota Fiscal de Serviço Eletrônica emitida.</p>
                {bloco_msg}
                <table style="width: 100%; border-collapse: collapse; margin: 16px 0; font-size: 13px;">
                    <tr style="background: #f8fafc;">
                        <td style="padding: 8px 12px; border: 1px solid #e2e8f0;"><strong>Número / DPS</strong></td>
                        <td style="padding: 8px 12px; border: 1px solid #e2e8f0;">{html.escape(str(invoice.numero or "-"))} (Série {html.escape(str(invoice.serie_dps or "900"))})</td>
                    </tr>
                    <tr>
                        <td style="padding: 8px 12px; border: 1px solid #e2e8f0;"><strong>Chave de Acesso</strong></td>
                        <td style="padding: 8px 12px; border: 1px solid #e2e8f0; font-family: monospace; word-break: break-all;">{html.escape(str(invoice.chave or "-"))}</td>
                    </tr>
                    <tr style="background: #f8fafc;">
                        <td style="padding: 8px 12px; border: 1px solid #e2e8f0;"><strong>Valor dos Serviços</strong></td>
                        <td style="padding: 8px 12px; border: 1px solid #e2e8f0;">{valor_bruto}</td>
                    </tr>
                    <tr>
                        <td style="padding: 8px 12px; border: 1px solid #e2e8f0;"><strong>Tributos (ISS / IBS / CBS)</strong></td>
                        <td style="padding: 8px 12px; border: 1px solid #e2e8f0;">ISS: {iss} | IBS: {ibs} | CBS: {cbs}</td>
                    </tr>
                    <tr style="background: #f0fdf4;">
                        <td style="padding: 8px 12px; border: 1px solid #bbf7d0;"><strong>Valor Líquido</strong></td>
                        <td style="padding: 8px 12px; border: 1px solid #bbf7d0; font-weight: bold; color: #166534;">{valor_liq}</td>
                    </tr>
                </table>
                <p style="font-size: 12px; color: #64748b; margin-bottom: 0;">Este é um e-mail automático gerado pelo NFSe Manager Pro.</p>
            </div>
        </div>
        """

    @classmethod
    def enviar_nfse_por_email(
        cls,
        client_db: Client,
        invoice: Invoice,
        destinatario: Optional[str] = None,
        assunto: Optional[str] = None,
        mensagem: Optional[str] = None,
    ) -> Dict[str, Any]:
        email_to = _validate_single_email(destinatario or invoice.tomador_email, "destinatário")
        if not email_to:
            raise HTTPException(
                status_code=400,
                detail="Nenhum e-mail de destinatário informado e a nota não possui e-mail do tomador salvo.",
            )

        smtp_cfg = cls.obter_config_smtp(client_db)
        if not smtp_cfg:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"O prestador '{client_db.razao_social}' não possui servidor SMTP configurado "
                    "e nenhum SMTP padrão do sistema (DEFAULT_SMTP_HOST) foi definido."
                ),
            )

        msg = EmailMessage()
        assunto_final = cls.renderizar_template(
            assunto or getattr(client_db, "email_assunto_template", None),
            client_db,
            invoice,
            escape_html=False,
            single_line=True,
        )
        msg["Subject"] = _sanitize_smtp_header(
            assunto_final or f"NFS-e #{invoice.numero} - {client_db.razao_social}"
        )
        nome_remetente = _sanitize_smtp_header(client_db.razao_social or "NFSe Manager").replace('"', "")
        from_addr = _validate_single_email(smtp_cfg["from_addr"], "remetente SMTP")
        msg["From"] = f'"{nome_remetente}" <{from_addr}>'
        msg["To"] = email_to
        if client_db.email:
            reply_to = _sanitize_smtp_header(client_db.email)
            if re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", reply_to):
                msg["Reply-To"] = reply_to

        corpo_html = cls.montar_html_resumo(client_db, invoice, mensagem_extra=mensagem)
        texto_extra = cls.renderizar_template(
            mensagem or getattr(client_db, "email_corpo_template", None),
            client_db,
            invoice,
            escape_html=False,
        )
        texto_base = f"Segue em anexo a NFS-e #{invoice.numero} (Chave: {invoice.chave}) emitida por {client_db.razao_social}."
        msg.set_content(f"{texto_extra}\n\n{texto_base}" if texto_extra else texto_base)
        msg.add_alternative(corpo_html, subtype="html")

        from app.api.routers.downloads import _resolve_existing_path

        anexos_incluidos = []
        xml_candidate = invoice.xml_path or invoice.xml_dps_path
        xml_resolved = _resolve_existing_path(xml_candidate) if xml_candidate else None
        if not xml_resolved and xml_candidate and Path(xml_candidate).exists():
            xml_resolved = xml_candidate
        if xml_resolved and Path(xml_resolved).exists():
            xml_bytes = Path(xml_resolved).read_bytes()
            msg.add_attachment(
                xml_bytes,
                maintype="application",
                subtype="xml",
                filename=f"NFSe_{invoice.numero or invoice.chave}.xml",
            )
            anexos_incluidos.append("xml")

        pdf_resolved = _resolve_existing_path(invoice.pdf_path) if invoice.pdf_path else None
        if not pdf_resolved and invoice.pdf_path and Path(invoice.pdf_path).exists():
            pdf_resolved = invoice.pdf_path
        if pdf_resolved and pdf_resolved.lower().endswith(".pdf") and Path(pdf_resolved).exists():
            pdf_bytes = Path(pdf_resolved).read_bytes()
            msg.add_attachment(
                pdf_bytes,
                maintype="application",
                subtype="pdf",
                filename=f"DANFSe_{invoice.numero or invoice.chave}.pdf",
            )
            anexos_incluidos.append("pdf")

        if not anexos_incluidos:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Não foi possível localizar ou baixar o XML e o DANFSe (PDF) desta nota fiscal para anexar ao e-mail. "
                    "Tente baixar os arquivos na tela de Notas Fiscais antes de reenviar."
                ),
            )

        cls._dispatch_smtp(smtp_cfg, msg)

        return {
            "sucesso": True,
            "origem_smtp": smtp_cfg["origem"],
            "remetente": msg["From"],
            "reply_to": msg.get("Reply-To"),
            "destinatario": email_to,
            "assunto": msg["Subject"],
            "anexos": anexos_incluidos,
            "invoice_id": invoice.id,
        }

    @staticmethod
    def _dispatch_smtp(smtp_cfg: Dict[str, Any], msg: EmailMessage) -> None:
        """Executa o envio SMTP com suporte a SSL (porta 465) ou STARTTLS e mensagens de diagnóstico claras."""
        host = smtp_cfg["host"]
        port = int(smtp_cfg["port"])
        user = smtp_cfg["user"]
        use_tls = bool(smtp_cfg["tls"])

        _validate_smtp_host_ssrf(host, port)
        smtp_cls = smtplib.SMTP_SSL if port == 465 else smtplib.SMTP
        in_auth = False

        try:
            with smtp_cls(host, port, timeout=15) as server:
                if port != 465 and use_tls:
                    server.starttls()
                in_auth = True
                server.login(user, smtp_cfg["password"])
                in_auth = False
                server.send_message(msg)
        except smtplib.SMTPAuthenticationError as exc:
            raise HTTPException(
                status_code=502,
                detail=(
                    f"Falha de autenticação SMTP ({user}): usuário ou Senha de App rejeitados pelo servidor ({exc.smtp_code}). "
                    "Verifique no cadastro do cliente se o Usuário SMTP corresponde à conta da senha configurada."
                ),
            ) from exc
        except smtplib.SMTPServerDisconnected as exc:
            if in_auth:
                detail = (
                    f"O servidor SMTP ({host}:{port}) encerrou a conexão durante a autenticação de '{user}'. "
                    "Isso geralmente ocorre quando usuário e Senha de App não conferem ou a combinação porta/TLS está incorreta "
                    "(ex.: Gmail usa 587 com STARTTLS ou 465 com SSL)."
                )
            else:
                detail = (
                    f"O servidor SMTP ({host}:{port}) encerrou a conexão inesperadamente antes de concluir o envio. "
                    f"Verifique se a porta ({port}) e a opção TLS/SSL estão compatíveis com o provedor."
                )
            raise HTTPException(status_code=502, detail=detail) from exc
        except TimeoutError as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Tempo esgotado ao conectar ao servidor SMTP ({host}:{port}). Verifique rede, firewall e porta.",
            ) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Falha ao enviar e-mail via SMTP ({host}:{port}): {exc}") from exc

    @classmethod
    def enviar_mensagem_suporte(
        cls,
        destinatario: str,
        remetente_email: str,
        whatsapp: Optional[str],
        mensagem: str,
        operador: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Envia mensagem de suporte/feedback via SMTP padrão do sistema."""
        smtp_cfg = cls.obter_config_smtp(None)
        if not smtp_cfg:
            raise RuntimeError("SMTP padrão do sistema não configurado (DEFAULT_SMTP_HOST/USER/PASSWORD).")

        msg = EmailMessage()
        clean_remetente = _sanitize_smtp_header(remetente_email)
        clean_dest = _validate_single_email(destinatario, "destinatário de suporte")
        from_addr = _validate_single_email(smtp_cfg["from_addr"], "remetente SMTP")
        msg["Subject"] = _sanitize_smtp_header(f"[NFSe Manager Pro] Suporte / Feedback - {clean_remetente}")
        msg["From"] = f'"NFSe Manager Pro Suporte" <{from_addr}>'
        msg["To"] = clean_dest
        if clean_remetente and re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", clean_remetente):
            msg["Reply-To"] = clean_remetente

        wpp_txt = whatsapp or "-"
        op_txt = operador or "-"
        msg.set_content(
            "Nova mensagem de suporte/feedback recebida no NFSe Manager Pro:\n\n"
            f"Operador: {op_txt}\n"
            f"E-mail: {remetente_email}\n"
            f"WhatsApp: {wpp_txt}\n\n"
            f"Mensagem:\n{mensagem}\n"
        )
        msg.add_alternative(
            f"""
            <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; border: 1px solid #e2e8f0; border-radius: 10px; overflow: hidden;">
              <div style="background: #0f172a; color: #fff; padding: 16px 20px;">
                <h2 style="margin: 0; font-size: 17px;">Suporte &amp; Feedback — NFSe Manager Pro</h2>
              </div>
              <div style="padding: 20px; background: #fff; color: #1e293b; font-size: 14px;">
                <p><strong>Operador:</strong> {html.escape(op_txt)}</p>
                <p><strong>E-mail:</strong> {html.escape(remetente_email)}</p>
                <p><strong>WhatsApp:</strong> {html.escape(wpp_txt)}</p>
                <hr style="border: none; border-top: 1px solid #e2e8f0; margin: 16px 0;" />
                <p style="margin-bottom: 6px;"><strong>Mensagem:</strong></p>
                <div style="background: #f8fafc; padding: 12px 14px; border-radius: 8px; white-space: pre-wrap;">{html.escape(mensagem)}</div>
              </div>
            </div>
            """,
            subtype="html",
        )

        cls._dispatch_smtp(smtp_cfg, msg)
        return {"destinatario": destinatario, "origem_smtp": smtp_cfg["origem"]}
