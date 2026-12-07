"""Testes unitários e de integração do Servidor MCP do NFSe Manager Pro."""

from __future__ import annotations

import asyncio
import datetime
import json
import uuid

import httpx
import pytest

from app.core.security import hash_password
from app.database import SessionLocal
from app.main import app
from app.models import Client, Invoice, User, UserClient, init_db
from mcp_server.__main__ import validate_http_bind
from mcp_server.client import NfseApiClient, NfseApiError
from mcp_server.config import (
    McpSecurityError,
    McpSettings,
    assert_emission_allowed,
    assert_sync_allowed,
    normalize_ambiente,
    sanitize_payload,
)
from mcp_server.server import create_mcp_server


def _run(coro):
    return asyncio.run(coro)


def _call_tool_json(mcp, name: str, arguments: dict | None = None):
    """Invoca uma tool registrada no FastMCP e retorna o conteúdo decodificado."""
    result = _run(mcp.call_tool(name, arguments or {}))
    if isinstance(result, tuple) and len(result) == 2:
        # FastMCP >= 1.x pode retornar (content_blocks, structured_payload)
        _, structured = result
        if isinstance(structured, dict) and "result" in structured and len(structured) == 1:
            return structured["result"]
        return structured
    if isinstance(result, list) and result:
        decoded = []
        for block in result:
            text = getattr(block, "text", None)
            if isinstance(text, str):
                try:
                    decoded.append(json.loads(text))
                except Exception:
                    decoded.append(text)
            else:
                decoded.append(block)
        return decoded[0] if len(decoded) == 1 else decoded
    return result


# =============================================================================
# 1. Testes de Política de Segurança, Ambientes e Sanitização
# =============================================================================


def test_normalize_ambiente_variants_and_invalid():
    assert normalize_ambiente("homologacao") == "homologacao"
    assert normalize_ambiente("Homologação") == "homologacao"
    assert normalize_ambiente("2") == "homologacao"
    assert normalize_ambiente("producao") == "producao"
    assert normalize_ambiente("PRODUÇÃO") == "producao"
    assert normalize_ambiente("1") == "producao"
    with pytest.raises(McpSecurityError):
        normalize_ambiente("staging")


def test_emission_policy_blocks_by_default_and_separates_homolog_from_prod():
    default_cfg = McpSettings()
    assert default_cfg.allow_sync is True
    assert default_cfg.allow_emission is False
    assert default_cfg.allow_production_emission is False

    # Bloqueado por padrão mesmo com confirmação=True
    with pytest.raises(McpSecurityError, match="bloqueada por padrão"):
        assert_emission_allowed(default_cfg, "emit_dps", ambiente="homologacao", confirmar=True)

    # Homologação habilitada, mas sem confirmação explícita -> bloqueado
    homolog_cfg = McpSettings(allow_emission=True, allow_production_emission=False)
    with pytest.raises(McpSecurityError, match="Confirmação explícita obrigatória"):
        assert_emission_allowed(homolog_cfg, "emit_dps", ambiente="homologacao", confirmar=False)

    # Homologação habilitada + confirmação explícita -> liberado
    assert assert_emission_allowed(homolog_cfg, "emit_dps", ambiente="homologacao", confirmar=True) == "homologacao"

    # Produção continua bloqueada sem NFSE_MCP_ALLOW_PRODUCTION_EMISSION=1
    with pytest.raises(McpSecurityError, match="PRODUÇÃO está bloqueada"):
        assert_emission_allowed(homolog_cfg, "emit_dps", ambiente="producao", confirmar=True)

    # Produção habilitada sem allow_emission -> ainda bloqueada
    prod_only_cfg = McpSettings(allow_emission=False, allow_production_emission=True)
    with pytest.raises(McpSecurityError, match="bloqueada por padrão"):
        assert_emission_allowed(prod_only_cfg, "emit_dps", ambiente="producao", confirmar=True)

    # Produção liberada somente com ambas as flags + confirmação explícita
    full_cfg = McpSettings(allow_emission=True, allow_production_emission=True)
    assert assert_emission_allowed(full_cfg, "emit_dps", ambiente="producao", confirmar=True) == "producao"


def test_sync_policy_and_sanitize_payload():
    no_sync = McpSettings(allow_sync=False)
    with pytest.raises(McpSecurityError, match="NFSE_MCP_ALLOW_SYNC=1"):
        assert_sync_allowed(no_sync, "sync_client_invoices")

    # Segredos não podem aparecer em repr(McpSettings)
    secret_cfg = McpSettings(username="op", password="super_secret_password", token="super_secret_jwt")
    cfg_repr = repr(secret_cfg)
    assert "super_secret_password" not in cfg_repr
    assert "super_secret_jwt" not in cfg_repr

    # Bind não-loopback bloqueado por padrão no transporte streamable-http
    validate_http_bind("127.0.0.1")
    validate_http_bind("localhost")
    validate_http_bind("::1")
    with pytest.raises(McpSecurityError, match="bloqueado por segurança"):
        validate_http_bind("0.0.0.0")
    validate_http_bind("0.0.0.0", allow_unsafe_remote_bind=True)

    raw = {
        "id": 1,
        "razao_social": "Empresa Teste",
        "password": "secret",
        "cert_password": "pfx_secret",
        "smtp_password": "smtp_secret",
        "nested": [{"access_token": "jwt", "ok": True, "certificado_pfx_b64": "AAAA"}],
    }
    cleaned = sanitize_payload(raw)
    assert cleaned == {
        "id": 1,
        "razao_social": "Empresa Teste",
        "nested": [{"ok": True}],
    }


# =============================================================================
# 2. Fixture de Integração Real com FastAPI (ASGITransport — SQLite e PG 16)
# =============================================================================


@pytest.fixture()
def mcp_env():
    init_db()
    db = SessionLocal()
    tag = uuid.uuid4().hex[:8]
    created_invoice_ids: list[int] = []
    created_client_ids: list[int] = []
    created_user_ids: list[int] = []

    try:
        admin_username = f"mcp_adm_{tag}"
        op_username = f"mcp_op_{tag}"
        pwd = f"SenhaMcp#{tag}"

        admin_user = User(
            username=admin_username,
            email=f"{admin_username}@teste.com.br",
            full_name="Admin MCP",
            password_hash=hash_password(pwd),
            role="admin",
            is_active=1,
        )
        op_user = User(
            username=op_username,
            email=f"{op_username}@teste.com.br",
            full_name="Operador MCP",
            password_hash=hash_password(pwd),
            role="operador",
            is_active=1,
        )
        db.add_all([admin_user, op_user])
        db.commit()
        db.refresh(admin_user)
        db.refresh(op_user)
        created_user_ids.extend([admin_user.id, op_user.id])

        cli_a = Client(
            cnpj=f"11{abs(hash(f'a_{tag}')) % 10**12:012d}",
            username="",
            razao_social=f"Empresa MCP A {tag}",
            codigo_municipio="3201308",
            uf="ES",
            regime_tributario="normal",
        )
        cli_b = Client(
            cnpj=f"22{abs(hash(f'b_{tag}')) % 10**12:012d}",
            username="",
            razao_social=f"Empresa MCP B {tag}",
            codigo_municipio="3201308",
            uf="ES",
            regime_tributario="simples",
        )
        db.add_all([cli_a, cli_b])
        db.commit()
        db.refresh(cli_a)
        db.refresh(cli_b)
        created_client_ids.extend([cli_a.id, cli_b.id])

        # Operador tem acesso APENAS à Empresa A
        db.add(UserClient(user_id=op_user.id, client_id=cli_a.id))
        db.commit()

        now = datetime.datetime.now(datetime.UTC).replace(tzinfo=None)
        inv_a = Invoice(
            client_id=cli_a.id,
            numero="1001",
            chave=f"CHAVEMCPA{tag}".ljust(50, "0")[:50],
            status="autorizada",
            tipo="emitidas",
            valor=1500.0,
            data_emissao=now,
            ambiente="homologacao",
        )
        inv_b = Invoice(
            client_id=cli_b.id,
            numero="2002",
            chave=f"CHAVEMCPB{tag}".ljust(50, "0")[:50],
            status="fila_contingencia",
            tipo="emitidas",
            valor=2500.0,
            data_emissao=now,
            ambiente="producao",
        )
        db.add_all([inv_a, inv_b])
        db.commit()
        db.refresh(inv_a)
        db.refresh(inv_b)
        created_invoice_ids.extend([inv_a.id, inv_b.id])

        yield {
            "admin_username": admin_username,
            "op_username": op_username,
            "password": pwd,
            "cli_a_id": cli_a.id,
            "cli_b_id": cli_b.id,
            "inv_a_id": inv_a.id,
            "inv_b_id": inv_b.id,
        }
    finally:
        if created_invoice_ids:
            db.query(Invoice).filter(Invoice.id.in_(created_invoice_ids)).delete(synchronize_session=False)
        if created_user_ids:
            db.query(UserClient).filter(UserClient.user_id.in_(created_user_ids)).delete(synchronize_session=False)
        if created_client_ids:
            db.query(Client).filter(Client.id.in_(created_client_ids)).delete(synchronize_session=False)
        if created_user_ids:
            db.query(User).filter(User.id.in_(created_user_ids)).delete(synchronize_session=False)
        db.commit()
        db.close()


def _make_mcp(username: str, password: str, **settings_kwargs):
    settings = McpSettings(
        api_url="http://testserver",
        username=username,
        password=password,
        **settings_kwargs,
    )
    client = NfseApiClient(settings, transport=httpx.ASGITransport(app=app))
    return create_mcp_server(settings=settings, client=client), client


def test_mcp_registers_tools_and_resources(mcp_env):
    mcp, _ = _make_mcp(mcp_env["admin_username"], mcp_env["password"])
    tools = _run(mcp.list_tools())
    tool_names = {t.name for t in tools}
    expected_subset = {
        "get_system_status",
        "get_audit_logs",
        "list_clients",
        "list_invoices",
        "get_dashboard_stats",
        "get_competencia_report",
        "search_services_ctribnac",
        "search_nbs",
        "search_cclasstrib",
        "get_simples_nacional_catalog",
        "calculate_taxes",
        "calculate_simples_nacional",
        "validate_ibscbs",
        "sync_client_invoices",
        "sync_adn_cofre",
        "preview_dps",
        "emit_dps",
        "cancel_nfse",
        "substitute_nfse",
        "retry_emission_queue",
    }
    assert expected_subset.issubset(tool_names)

    resources = _run(mcp.list_resources())
    resource_uris = {str(r.uri) for r in resources}
    assert "nfse://policy" in resource_uris
    assert "nfse://catalogs/status" in resource_uris


@pytest.mark.real_auth
def test_mcp_queries_catalogs_tax_and_preview_dry_run(mcp_env):
    mcp, client = _make_mcp(mcp_env["admin_username"], mcp_env["password"])

    # Status geral + política pública sem vazar credenciais
    status = _call_tool_json(mcp, "get_system_status")
    assert status["health"]["status"] == "ok"
    assert status["mcp_policy"]["allow_emission_homologacao"] is False
    assert status["mcp_policy"]["allow_emission_producao"] is False
    assert "password" not in json.dumps(status).lower()

    # Força token expirado para validar auto-refresh em HTTP 401
    client._cached_token = "invalid.jwt.token"
    clients_list = _call_tool_json(mcp, "list_clients")
    client_ids = {c["id"] for c in clients_list}
    assert mcp_env["cli_a_id"] in client_ids
    assert mcp_env["cli_b_id"] in client_ids

    # Notas + KPIs + ranking + competência
    invs = _call_tool_json(mcp, "list_invoices", {"client_id": mcp_env["cli_a_id"], "limite": 10})
    assert invs["total"] >= 1
    assert invs["retornadas"] >= 1

    stats = _call_tool_json(mcp, "get_dashboard_stats", {"client_id": mcp_env["cli_a_id"]})
    assert stats["valor_emitidas"] >= 1500.0

    ranking = _call_tool_json(mcp, "get_clients_ranking", {"period": "30d"})
    assert "top_emitidas" in ranking and "top_recebidas" in ranking

    comp = datetime.datetime.now(datetime.UTC).strftime("%Y-%m")
    rel = _call_tool_json(mcp, "get_competencia_report", {"competencia": comp, "client_id": mcp_env["cli_a_id"]})
    assert rel["resumo"]["competencia"] == comp

    # Catálogos RFB e Simples Nacional
    atividades_sn = _call_tool_json(mcp, "get_simples_nacional_catalog", {"apenas_nfse": True})
    assert isinstance(atividades_sn, list) and len(atividades_sn) > 0

    cclass = _call_tool_json(mcp, "search_cclasstrib", {"codigo": "000001"})
    assert cclass["codigo"] == "000001"

    # Cálculos tributários (normal + Simples Nacional + validação IBS/CBS)
    calc = _call_tool_json(
        mcp,
        "calculate_taxes",
        {"valor_servicos": 1000.0, "regime_prestador": "normal", "aliquota_iss": 5.0, "ano_competencia": 2026},
    )
    assert calc["iss"]["valor"] == pytest.approx(50.0, abs=0.01)

    calc_sn = _call_tool_json(
        mcp,
        "calculate_simples_nacional",
        {
            "base_receita_bruta_sn": 10000.0,
            "cClassTrib": "000001",
            "op_simp_nac": 3,
            "reg_ap_ibscbs_sn": 1,
            "c_ativ_sn": "09",
            "fator_r": True,
            "p_ibs_sn": "2.3456789",
            "p_cbs_sn": "1.2345678",
            "ano_competencia": 2027,
        },
    )
    assert calc_sn["estado"] == "CALCULADO"
    assert calc_sn["vIBSSN"] == pytest.approx(235.0, abs=0.01)

    val = _call_tool_json(mcp, "validate_ibscbs", {"cClassTrib": "000001", "cst": "000", "cIndOp": "100301"})
    assert val["valido"] is True

    # Preview DPS (dry-run) funciona mesmo com emissão bloqueada!
    preview = _call_tool_json(
        mcp,
        "preview_dps",
        {
            "client_id": mcp_env["cli_a_id"],
            "tomador": {"documento": "12345678000195", "nome": "Tomador MCP Ltda", "codigo_municipio": "3201308"},
            "servico": {
                "c_trib_nac": "010101",
                "c_nbs": "115021000",
                "descricao": "Desenvolvimento de software",
                "valor": 1000.0,
                "aliquota_iss": 2.0,
            },
            "ambiente": "homologacao",
        },
    )
    assert "xml_dps" in preview
    assert preview["validacao_xsd"]["valido"] is True


@pytest.mark.real_auth
def test_mcp_rbac_isolation_and_anti_idor(mcp_env):
    mcp_op, _ = _make_mcp(mcp_env["op_username"], mcp_env["password"])

    # Operador vê apenas Empresa A (não vê Empresa B)
    clients_op = _call_tool_json(mcp_op, "list_clients")
    ids_op = {c["id"] for c in clients_op}
    assert mcp_env["cli_a_id"] in ids_op
    assert mcp_env["cli_b_id"] not in ids_op

    # Operador não pode acessar auditoria (403)
    with pytest.raises(Exception, match="403"):
        _call_tool_json(mcp_op, "get_audit_logs")

    # Operador não pode consultar notas da Empresa B (403)
    with pytest.raises(Exception, match="403"):
        _call_tool_json(mcp_op, "list_invoices", {"client_id": mcp_env["cli_b_id"]})


@pytest.mark.real_auth
def test_mcp_blocks_fiscal_writes_and_prod_queue_bypass(mcp_env):
    # 1. Padrão bloqueia emit_dps, cancel_nfse e substitute_nfse
    mcp_default, _ = _make_mcp(mcp_env["admin_username"], mcp_env["password"])
    with pytest.raises(Exception, match="bloqueada por padrão"):
        _call_tool_json(
            mcp_default,
            "emit_dps",
            {"client_id": mcp_env["cli_a_id"], "ambiente": "homologacao", "confirmar_emissao": True},
        )
    with pytest.raises(Exception, match="bloqueada por padrão"):
        _call_tool_json(
            mcp_default,
            "cancel_nfse",
            {
                "client_id": mcp_env["cli_a_id"],
                "chave_nfse": "1" * 50,
                "ambiente": "homologacao",
                "confirmar_cancelamento": True,
            },
        )
    with pytest.raises(Exception, match="bloqueada por padrão"):
        _call_tool_json(
            mcp_default,
            "substitute_nfse",
            {
                "client_id": mcp_env["cli_a_id"],
                "chave_nfse_substituida": "1" * 50,
                "servico": {"descricao": "Teste", "valor": 100.0},
                "ambiente": "homologacao",
                "confirmar_substituicao": True,
            },
        )

    # 2. Homologação liberada, produção bloqueada -> bloqueia bypass na fila, no cancelamento e na substituição
    mcp_homolog, _ = _make_mcp(
        mcp_env["admin_username"],
        mcp_env["password"],
        allow_emission=True,
        allow_production_emission=False,
    )
    with pytest.raises(Exception, match="PRODUÇÃO está bloqueada"):
        _call_tool_json(
            mcp_homolog,
            "retry_emission_queue",
            {
                "client_id": mcp_env["cli_b_id"],
                "invoice_ids": [mcp_env["inv_b_id"]],
                "ambiente": "homologacao",
                "confirmar_reenvio": True,
            },
        )
    with pytest.raises(Exception, match="PRODUÇÃO está bloqueada"):
        _call_tool_json(
            mcp_homolog,
            "cancel_nfse",
            {
                "client_id": mcp_env["cli_b_id"],
                "invoice_id": mcp_env["inv_b_id"],
                "chave_nfse": "1" * 50,
                "ambiente": "homologacao",
                "transmitir": False,
                "confirmar_cancelamento": True,
            },
        )
    with pytest.raises(Exception, match="PRODUÇÃO está bloqueada"):
        _call_tool_json(
            mcp_homolog,
            "substitute_nfse",
            {
                "client_id": mcp_env["cli_b_id"],
                "invoice_id_substituida": mcp_env["inv_b_id"],
                "chave_nfse_substituida": "1" * 50,
                "servico": {"descricao": "Teste", "valor": 100.0},
                "ambiente": "homologacao",
                "transmitir": False,
                "confirmar_substituicao": True,
            },
        )

    # 3. Sync bloqueada quando NFSE_MCP_ALLOW_SYNC=0
    mcp_no_sync, _ = _make_mcp(mcp_env["admin_username"], mcp_env["password"], allow_sync=False)
    with pytest.raises(Exception, match="NFSE_MCP_ALLOW_SYNC=1"):
        _call_tool_json(
            mcp_no_sync,
            "sync_client_invoices",
            {"client_id": mcp_env["cli_a_id"], "data_inicio": "01/11/2026", "data_fim": "30/11/2026"},
        )


@pytest.mark.real_auth
def test_mcp_client_requires_credentials_when_unconfigured():
    settings = McpSettings(api_url="http://testserver")
    client = NfseApiClient(settings, transport=httpx.ASGITransport(app=app))
    with pytest.raises(NfseApiError, match="Credenciais MCP não configuradas"):
        _run(client.get("/api/clients"))


@pytest.mark.real_auth
def test_mcp_v07_tools_regime_limit_draft_queue_and_security(mcp_env):
    mcp_admin, _ = _make_mcp(mcp_env["admin_username"], mcp_env["password"])

    # 1. Termômetro MEI / Simples Nacional
    regime = _call_tool_json(mcp_admin, "get_regime_limit", {"client_id": mcp_env["cli_a_id"]})
    assert isinstance(regime, dict)
    assert "items" in regime

    # 2. Salvar rascunho em produção, listar fila e conferir stats
    draft = _call_tool_json(
        mcp_admin,
        "save_emission_draft",
        {
            "client_id": mcp_env["cli_a_id"],
            "ambiente": "producao",
            "tomador": {},
            "servico": {"cTribNac": "010701", "descricao": "Consultoria MCP", "valor": 120.0},
        },
    )
    assert draft["status"] == "draft"
    assert draft["ambiente"] == "producao"
    draft_id = draft["id"]

    queue_list = _call_tool_json(
        mcp_admin,
        "list_emission_drafts_and_queue",
        {"client_id": mcp_env["cli_a_id"], "status": "draft"},
    )
    assert any(item["id"] == draft_id for item in queue_list.get("items", []))

    stats = _call_tool_json(mcp_admin, "get_emission_queue_stats", {"client_id": mcp_env["cli_a_id"]})
    assert stats.get("draft", 0) >= 1

    # 3. Pacote do Contador por e-mail exige confirmar_envio=True
    with pytest.raises(Exception, match="Confirmação explícita obrigatória"):
        _call_tool_json(
            mcp_admin,
            "email_accountant_package",
            {
                "competencia": "2026-12",
                "destinatario": "contador@escritorio.com.br",
                "client_id": mcp_env["cli_a_id"],
                "confirmar_envio": False,
            },
        )

    # 4. retry_emission_queue_item bloqueado por padrão (allow_emission=False)
    with pytest.raises(Exception, match="bloqueada por padrão"):
        _call_tool_json(
            mcp_admin,
            "retry_emission_queue_item",
            {"queue_id": draft_id, "confirmar_emissao": True},
        )

    # 5. retry_emission_queue_item em rascunho de produção bloqueado quando só homologação está liberada
    mcp_homolog, _ = _make_mcp(
        mcp_env["admin_username"],
        mcp_env["password"],
        allow_emission=True,
        allow_production_emission=False,
    )
    with pytest.raises(Exception, match="PRODUÇÃO está bloqueada"):
        _call_tool_json(
            mcp_homolog,
            "retry_emission_queue_item",
            {"queue_id": draft_id, "confirmar_emissao": True},
        )
