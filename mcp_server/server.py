"""Definição das tools e resources do Servidor MCP do NFSe Manager Pro."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from mcp.server.fastmcp import FastMCP

from mcp_server.client import NfseApiClient
from mcp_server.config import (
    McpSecurityError,
    McpSettings,
    assert_emission_allowed,
    assert_sync_allowed,
    normalize_ambiente,
)

MCP_INSTRUCTIONS = (
    "Servidor MCP oficial do NFSe Manager Pro (NFS-e Nacional ADN v1.01 / LC 214/2025). "
    "Use as tools de leitura, catálogos RFB e cálculo tributário livremente. "
    "Antes de qualquer emissão fiscal, execute `preview_dps` para validar XML XSD e tributos "
    "e obtenha confirmação explícita do usuário antes de enviar `confirmar_emissao=True`."
)


def _strip_none(data: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in data.items() if v is not None}


def create_mcp_server(
    settings: Optional[McpSettings] = None,
    *,
    client: Optional[NfseApiClient] = None,
    host: str = "127.0.0.1",
    port: int = 8001,
) -> FastMCP:
    """Cria e configura a instância `FastMCP` com todas as tools e resources do produto."""
    cfg = settings or McpSettings.from_env()
    api = client or NfseApiClient(cfg)

    mcp = FastMCP(
        name="nfse-manager",
        instructions=MCP_INSTRUCTIONS,
        host=host,
        port=port,
    )

    # =========================================================================
    # Resources somente leitura
    # =========================================================================

    @mcp.resource("nfse://policy")
    def resource_policy() -> str:
        """Retorna a política ativa de travas de segurança do servidor MCP."""
        return json.dumps(cfg.public_policy(), ensure_ascii=False, indent=2)

    @mcp.resource("nfse://catalogs/status")
    async def resource_catalogs_status() -> str:
        """Retorna os metadados atuais dos catálogos tributários oficiais carregados no servidor."""
        data = await api.get("/api/catalogs/status", params={"check_remote": "false"})
        return json.dumps(data, ensure_ascii=False, indent=2)

    # =========================================================================
    # 1. Sistema, Saúde e Auditoria
    # =========================================================================

    @mcp.tool()
    async def get_system_status() -> Dict[str, Any]:
        """Consulta saúde da API (`/api/health`), ambiente operacional, worker agendado e política ativa do MCP."""
        health = await api.get("/api/health", require_auth=False)
        result: Dict[str, Any] = {
            "health": health,
            "mcp_policy": cfg.public_policy(),
        }
        try:
            result["environment"] = await api.get("/api/system/environment")
            result["worker"] = await api.get("/api/adn/worker/status")
        except Exception as exc:
            result["environment_error"] = str(exc)
        return result

    @mcp.tool()
    async def get_audit_logs(
        q: Optional[str] = None,
        action: Optional[str] = None,
        entity_type: Optional[str] = None,
        actor: Optional[str] = None,
        client_id: Optional[int] = None,
        status: Optional[str] = None,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        page: int = 1,
        page_size: int = 25,
    ) -> Dict[str, Any]:
        """Consulta a trilha de auditoria (`/api/audit-logs`, restrito a administradores)."""
        safe_page = max(1, int(page))
        safe_size = max(1, min(100, int(page_size)))
        return await api.get(
            "/api/audit-logs",
            params={
                "q": q,
                "action": action,
                "entity_type": entity_type,
                "actor": actor,
                "client_id": client_id,
                "status": status,
                "date_from": date_from,
                "date_to": date_to,
                "page": safe_page,
                "page_size": safe_size,
            },
        )

    # =========================================================================
    # 2. Empresas, Certificados A1 e Cadastros Recorrentes
    # =========================================================================

    @mcp.tool()
    async def list_clients() -> List[Dict[str, Any]]:
        """Lista as empresas (prestadores/tomadores) acessíveis ao usuário autenticado."""
        return await api.get("/api/clients")

    @mcp.tool()
    async def get_certificate_alerts(dias_aviso: int = 30) -> Dict[str, Any]:
        """Retorna certificados digitais A1 vencidos, expirando dentro de `dias_aviso` e válidos."""
        dias = max(1, min(365, int(dias_aviso)))
        return await api.get("/api/clients/certificados/alertas", params={"dias_aviso": dias})

    @mcp.tool()
    async def list_customers(
        client_id: Optional[int] = None,
        q: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Lista tomadores recorrentes cadastrados (opcionalmente filtrando por `client_id` ou busca `q`)."""
        return await api.get("/api/customers", params={"client_id": client_id, "q": q})

    @mcp.tool()
    async def list_service_items(
        client_id: Optional[int] = None,
        q: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Lista serviços recorrentes cadastrados (opcionalmente filtrando por `client_id` ou busca `q`)."""
        return await api.get("/api/service-items", params={"client_id": client_id, "q": q})

    @mcp.tool()
    async def lookup_cnpj(cnpj: str) -> Dict[str, Any]:
        """Consulta dados cadastrais, regime tributário (Simples/MEI) e código IBGE de 7 dígitos por CNPJ."""
        safe_cnpj = quote((cnpj or "").strip(), safe="")
        return await api.get(f"/api/lookup/cnpj/{safe_cnpj}")

    @mcp.tool()
    async def lookup_cep(cep: str) -> Dict[str, Any]:
        """Consulta logradouro, bairro, UF e código IBGE de 7 dígitos por CEP."""
        safe_cep = quote((cep or "").strip(), safe="")
        return await api.get(f"/api/lookup/cep/{safe_cep}")

    # =========================================================================
    # 3. Notas Fiscais, Analytics e Relatórios Contábeis
    # =========================================================================

    @mcp.tool()
    async def list_invoices(
        client_id: Optional[int] = None,
        tipo: Optional[str] = None,
        data_inicio: Optional[str] = None,
        data_fim: Optional[str] = None,
        limite: int = 50,
    ) -> Dict[str, Any]:
        """Lista NFS-e acessíveis ao usuário (`tipo`: 'emitidas'|'recebidas', datas em `DD/MM/AAAA`)."""
        rows = await api.get(
            "/api/invoices",
            params={
                "client_id": client_id,
                "tipo": tipo,
                "data_inicio": data_inicio,
                "data_fim": data_fim,
            },
        )
        safe_limit = max(1, min(200, int(limite)))
        items = rows if isinstance(rows, list) else []
        return {
            "total": len(items),
            "retornadas": min(len(items), safe_limit),
            "truncado": len(items) > safe_limit,
            "notas": items[:safe_limit],
        }

    @mcp.tool()
    async def get_dashboard_stats(client_id: Optional[int] = None) -> Dict[str, Any]:
        """Retorna KPIs consolidados do dashboard (totais, valores de emitidas/recebidas e alertas de certificado)."""
        return await api.get("/api/analytics/stats", params={"client_id": client_id})

    @mcp.tool()
    async def get_dashboard_chart(
        period: str = "30d",
        client_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Retorna série temporal de notas emitidas, recebidas e faturamento (`period`: 7d, 15d, 30d, 90d, 1y)."""
        return await api.get("/api/analytics/chart", params={"period": period, "client_id": client_id})

    @mcp.tool()
    async def get_clients_ranking(period: str = "30d") -> Dict[str, Any]:
        """Retorna o ranking financeiro (`top_emitidas` e `top_recebidas`) no período (`7d`, `15d`, `30d`, `90d`, `1y`)."""
        return await api.get("/api/analytics/ranking", params={"period": period})

    @mcp.tool()
    async def get_competencia_report(
        competencia: Optional[str] = None,
        client_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Gera relatório contábil consolidado por competência mensal (`YYYY-MM`, ex.: `2026-11`) em JSON."""
        return await api.get(
            "/api/reports/competencia",
            params={"competencia": competencia, "client_id": client_id, "format": "json"},
        )

    @mcp.tool()
    async def export_period_report_json(
        period: str = "30d",
        client_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Exporta resumo financeiro e listagem de notas de um período (`7d`, `30d`, `90d`, `1y`) em JSON."""
        return await api.get(
            "/api/reports/export",
            params={"format": "json", "period": period, "client_id": client_id},
        )

    # =========================================================================
    # 4. Catálogos Oficiais RFB / NFS-e Nacional e Parâmetros Municipais
    # =========================================================================

    @mcp.tool()
    async def get_catalogs_status(check_remote: bool = False) -> Dict[str, Any]:
        """Consulta versão, diretório ativo e totais dos catálogos oficiais RFB/Portal Nacional."""
        return await api.get("/api/catalogs/status", params={"check_remote": str(bool(check_remote)).lower()})

    @mcp.tool()
    async def search_services_ctribnac(
        q: Optional[str] = None,
        item_lc116: Optional[str] = None,
        c_trib_nac: Optional[str] = None,
        limite: int = 50,
    ) -> Any:
        """Busca códigos `cTribNac` (6 dígitos / LC 116) ou retorna os detalhes de um `c_trib_nac` específico."""
        if c_trib_nac and c_trib_nac.strip():
            safe_code = quote(c_trib_nac.strip(), safe="")
            return await api.get(f"/api/catalogs/servicos/{safe_code}")
        safe_limit = max(1, min(500, int(limite)))
        return await api.get(
            "/api/catalogs/servicos",
            params={"q": q, "item_lc116": item_lc116, "limite": safe_limit},
        )

    @mcp.tool()
    async def search_nbs(
        q: Optional[str] = None,
        item_lc116: Optional[str] = None,
        c_nbs: Optional[str] = None,
        c_trib_nac: Optional[str] = None,
        data_competencia: Optional[str] = None,
        apenas_anexo_viii: bool = False,
        limite: int = 50,
    ) -> Any:
        """Pesquisa códigos NBS ou retorna as combinações compatíveis (cClassTrib/cIndOp) de um `c_nbs` na vigência."""
        if c_nbs and c_nbs.strip():
            safe_nbs = quote(c_nbs.strip(), safe="")
            return await api.get(
                f"/api/catalogs/nbs/{safe_nbs}/combinacoes",
                params={"c_trib_nac": c_trib_nac, "data_competencia": data_competencia},
            )
        safe_limit = max(1, min(500, int(limite)))
        return await api.get(
            "/api/catalogs/nbs",
            params={
                "q": q,
                "item_lc116": item_lc116,
                "apenas_anexo_viii": str(bool(apenas_anexo_viii)).lower(),
                "limite": safe_limit,
            },
        )

    @mcp.tool()
    async def search_cclasstrib(
        codigo: Optional[str] = None,
        cst: Optional[str] = None,
        q: Optional[str] = None,
        apenas_nfse: bool = True,
        apenas_anexo_viii: bool = False,
        data_competencia: Optional[str] = None,
    ) -> Any:
        """Consulta tabela oficial `cClassTrib` da Reforma Tributária (com filtro opcional de vigência `AAAA-MM-DD`)."""
        if codigo and codigo.strip():
            safe_code = quote(codigo.strip(), safe="")
            return await api.get(
                f"/api/catalogs/cclasstrib/{safe_code}",
                params={"data_competencia": data_competencia},
            )
        return await api.get(
            "/api/catalogs/cclasstrib",
            params={
                "cst": cst,
                "q": q,
                "apenas_nfse": str(bool(apenas_nfse)).lower(),
                "apenas_anexo_viii": str(bool(apenas_anexo_viii)).lower(),
                "data_competencia": data_competencia,
            },
        )

    @mcp.tool()
    async def list_cst_and_indop(
        apenas_nfse: bool = True,
        data_competencia: Optional[str] = None,
        incluir_correlacoes_q: Optional[str] = None,
        c_trib_nac: Optional[str] = None,
        c_nbs: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Consulta tabelas oficiais de CST, cIndOp (com vigência opcional) e correlações do Anexo VIII."""
        cst_list = await api.get("/api/catalogs/cst", params={"apenas_nfse": str(bool(apenas_nfse)).lower()})
        indop_list = await api.get("/api/catalogs/indop", params={"data_competencia": data_competencia})
        payload: Dict[str, Any] = {"cst": cst_list, "indop": indop_list}
        if incluir_correlacoes_q or c_trib_nac or c_nbs:
            payload["correlacoes"] = await api.get(
                "/api/catalogs/correlacoes",
                params={
                    "q": incluir_correlacoes_q,
                    "c_trib_nac": c_trib_nac,
                    "c_nbs": c_nbs,
                    "limite": 100,
                },
            )
        return payload

    @mcp.tool()
    async def get_simples_nacional_catalog(
        apenas_nfse: bool = True,
        data_competencia: Optional[str] = None,
        completo: bool = False,
    ) -> Any:
        """Consulta atividades oficiais do Simples Nacional (`cAtivSN`) ou o catálogo completo (NT 2026.005 / RFB)."""
        if completo:
            return await api.get("/api/catalogs/simples-nacional")
        return await api.get(
            "/api/catalogs/atividades-simples",
            params={
                "apenas_nfse": str(bool(apenas_nfse)).lower(),
                "data_competencia": data_competencia,
            },
        )

    @mcp.tool()
    async def get_municipal_params(cod_ibge: str, ambiente: str = "homologacao") -> Any:
        """Consulta parâmetros municipais (convênio e alíquotas) no ADN para um código IBGE de 7 dígitos."""
        amb = normalize_ambiente(ambiente)
        safe_ibge = quote((cod_ibge or "").strip(), safe="")
        return await api.get(f"/api/adn/parametros-municipais/{safe_ibge}", params={"ambiente": amb})

    # =========================================================================
    # 5. Motor Tributário (ISSQN + Retenções Federais + IBS/CBS + Simples)
    # =========================================================================

    @mcp.tool()
    async def calculate_taxes(
        valor_servicos: float,
        regime_prestador: str = "normal",
        cClassTrib: str = "000001",
        cst: Optional[str] = None,
        cIndOp: str = "100301",
        cTribNac: Optional[str] = None,
        cNBS: Optional[str] = None,
        data_competencia: Optional[str] = None,
        ano_competencia: Optional[int] = None,
        aliquota_iss: Optional[float] = None,
        iss_retido: bool = False,
        reter_federais: bool = False,
        desconto_incondicionado: float = 0.0,
        deducao_reducao_iss: float = 0.0,
        apurar_ibscbs_simples: bool = False,
        op_simp_nac: Optional[int] = None,
        reg_ap_ibscbs_sn: Optional[int] = None,
        c_ativ_sn: Optional[str] = None,
        fator_r: Optional[bool] = None,
        p_ibs_sn: Optional[str] = None,
        p_cbs_sn: Optional[str] = None,
        extra_params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Calcula ISSQN, Retenções Federais e IBS/CBS (LC 214/2025 / NT 1.101) via motor oficial do backend."""
        body: Dict[str, Any] = _strip_none(
            {
                "valor_servicos": valor_servicos,
                "regime_prestador": regime_prestador,
                "cClassTrib": cClassTrib,
                "cst": cst,
                "cIndOp": cIndOp,
                "cTribNac": cTribNac,
                "cNBS": cNBS,
                "data_competencia": data_competencia,
                "ano_competencia": ano_competencia,
                "aliquota_iss": aliquota_iss,
                "iss_retido": iss_retido,
                "reter_federais": reter_federais,
                "desconto_incondicionado": desconto_incondicionado,
                "deducao_reducao_iss": deducao_reducao_iss,
                "apurar_ibscbs_simples": apurar_ibscbs_simples,
                "op_simp_nac": op_simp_nac,
                "reg_ap_ibscbs_sn": reg_ap_ibscbs_sn,
                "c_ativ_sn": c_ativ_sn,
                "fator_r": fator_r,
                "p_ibs_sn": p_ibs_sn,
                "p_cbs_sn": p_cbs_sn,
            }
        )
        if extra_params:
            body.update(_strip_none(extra_params))
        return await api.post("/api/tax/calculate", json_body=body)

    @mcp.tool()
    async def calculate_simples_nacional(
        base_receita_bruta_sn: float,
        cClassTrib: str = "000001",
        op_simp_nac: int = 3,
        reg_ap_ibscbs_sn: int = 1,
        p_ibs_sn: Optional[str] = None,
        p_cbs_sn: Optional[str] = None,
        c_ativ_sn: Optional[str] = None,
        fator_r: Optional[bool] = None,
        data_competencia: Optional[str] = None,
        ano_competencia: Optional[int] = None,
        impedimento_sublimite: bool = False,
        extra_params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Calcula o grupo `gTribSN` (IBS/CBS por dentro do Simples Nacional — NT 2026.005 / NT 009)."""
        body: Dict[str, Any] = _strip_none(
            {
                "base_receita_bruta_sn": base_receita_bruta_sn,
                "cClassTrib": cClassTrib,
                "op_simp_nac": op_simp_nac,
                "reg_ap_ibscbs_sn": reg_ap_ibscbs_sn,
                "p_ibs_sn": p_ibs_sn,
                "p_cbs_sn": p_cbs_sn,
                "c_ativ_sn": c_ativ_sn,
                "fator_r": fator_r,
                "data_competencia": data_competencia,
                "ano_competencia": ano_competencia,
                "impedimento_sublimite": impedimento_sublimite,
            }
        )
        if extra_params:
            body.update(_strip_none(extra_params))
        return await api.post("/api/tax/calculate-simples", json_body=body)

    @mcp.tool()
    async def validate_ibscbs(
        cClassTrib: str,
        cst: Optional[str] = None,
        cIndOp: str = "100301",
        cTribNac: Optional[str] = None,
        cNBS: Optional[str] = None,
        data_competencia: Optional[str] = None,
        regime_prestador: Optional[str] = None,
        apurar_ibscbs_simples: bool = False,
        extra_params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Valida regras de negócio IBS/CBS (CST x cClassTrib x cNBS, cIndOp, vigência e alertas do Anexo VIII)."""
        body: Dict[str, Any] = _strip_none(
            {
                "cClassTrib": cClassTrib,
                "cst": cst,
                "cIndOp": cIndOp,
                "cTribNac": cTribNac,
                "cNBS": cNBS,
                "data_competencia": data_competencia,
                "regime_prestador": regime_prestador,
                "apurar_ibscbs_simples": apurar_ibscbs_simples,
            }
        )
        if extra_params:
            body.update(_strip_none(extra_params))
        return await api.post("/api/tax/validate-ibscbs", json_body=body)

    # =========================================================================
    # 6. Sincronizações, Fila de Contingência e Tarefas Assíncronas
    # =========================================================================

    @mcp.tool()
    async def sync_client_invoices(
        data_inicio: str,
        data_fim: str,
        tipo: str = "emitidas",
        client_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Dispara sincronização de notas no Portal/ADN em background (`DD/MM/AAAA`) e retorna `task_id`."""
        assert_sync_allowed(cfg, "sync_client_invoices")
        return await api.post(
            "/api/sync",
            json_body={
                "client_id": client_id,
                "data_inicio": data_inicio,
                "data_fim": data_fim,
                "tipo": tipo,
            },
        )

    @mcp.tool()
    async def sync_adn_cofre(
        client_id: int,
        ultimo_nsu: Optional[int] = None,
        max_paginas: int = 5,
    ) -> Dict[str, Any]:
        """Sincroniza o Cofre de Notas (DistDFe/NSU) direto do Ambiente Nacional via Certificado A1 da empresa."""
        assert_sync_allowed(cfg, "sync_adn_cofre")
        safe_pages = max(1, min(50, int(max_paginas)))
        return await api.post(
            "/api/adn/cofre/sincronizar",
            json_body=_strip_none(
                {
                    "client_id": client_id,
                    "ultimo_nsu": ultimo_nsu,
                    "max_paginas": safe_pages,
                }
            ),
        )

    @mcp.tool()
    async def get_task_status(task_id: str) -> Dict[str, Any]:
        """Consulta o progresso e resultado de uma tarefa assíncrona (`task_id` de sync ou download)."""
        safe_id = quote((task_id or "").strip(), safe="")
        return await api.get(f"/api/tasks/{safe_id}")

    @mcp.tool()
    async def sync_official_catalogs(
        force: bool = False,
        validar_calculadora: bool = False,
    ) -> Dict[str, Any]:
        """Sincroniza os catálogos oficiais RFB/Portal Nacional no servidor (somente admin)."""
        assert_sync_allowed(cfg, "sync_official_catalogs")
        return await api.post(
            "/api/catalogs/sync",
            params={
                "force": str(bool(force)).lower(),
                "validar_calculadora": str(bool(validar_calculadora)).lower(),
            },
        )

    @mcp.tool()
    async def list_emission_queue(client_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """Lista as DPS pendentes na fila de contingência ou aguardando transmissão."""
        return await api.get("/api/adn/fila", params={"client_id": client_id})

    @mcp.tool()
    async def query_queue_invoice(invoice_id: int) -> Dict[str, Any]:
        """Consulta o status de uma DPS pendente da fila diretamente no ADN/Sefin Nacional."""
        assert_sync_allowed(cfg, "query_queue_invoice")
        return await api.post(f"/api/adn/fila/{int(invoice_id)}/consultar")

    @mcp.tool()
    async def retry_emission_queue(
        client_id: Optional[int] = None,
        invoice_ids: Optional[List[int]] = None,
        ambiente: str = "homologacao",
        confirmar_reenvio: bool = False,
    ) -> Dict[str, Any]:
        """Retransmite DPS pendentes da fila de contingência ao ADN (exige travas de emissão + confirmação)."""
        amb_solicitado = assert_emission_allowed(
            cfg,
            "retry_emission_queue",
            ambiente=ambiente,
            confirmar=confirmar_reenvio,
            confirm_param_name="confirmar_reenvio",
        )

        # Defesa contra bypass de produção e TOCTOU: inspeciona fila e ambiente_padrao dos clientes antes de retransmitir.
        fila = await api.get("/api/adn/fila", params={"client_id": client_id})
        alvos = fila if isinstance(fila, list) else []
        if invoice_ids is not None:
            id_set = {int(i) for i in invoice_ids}
            alvos = [item for item in alvos if int(item.get("id", -1)) in id_set]

        if not alvos:
            return {"total_processadas": 0, "autorizadas": 0, "falhas": 0, "itens": []}

        clients_env_map: Dict[int, str] = {}
        if amb_solicitado != "producao":
            clients_list = await api.get("/api/clients")
            if isinstance(clients_list, list):
                for cli in clients_list:
                    cid = cli.get("id")
                    if cid is not None:
                        clients_env_map[int(cid)] = str(cli.get("ambiente_padrao") or "")

        tem_producao_ou_indefinido = False
        for item in alvos:
            amb_item = item.get("ambiente")
            cid_item = item.get("client_id")
            amb_cli = clients_env_map.get(int(cid_item), "") if cid_item is not None else ""
            if not amb_item or normalize_ambiente(amb_item) == "producao":
                tem_producao_ou_indefinido = True
                break
            if amb_cli and normalize_ambiente(amb_cli) == "producao":
                tem_producao_ou_indefinido = True
                break

        if tem_producao_ou_indefinido and amb_solicitado != "producao":
            assert_emission_allowed(
                cfg,
                "retry_emission_queue",
                ambiente="producao",
                confirmar=confirmar_reenvio,
                confirm_param_name="confirmar_reenvio",
            )

        effective_ids = [int(item["id"]) for item in alvos if item.get("id") is not None]
        return await api.post(
            "/api/adn/fila/reenviar",
            json_body=_strip_none({"client_id": client_id, "invoice_ids": effective_ids}),
        )

    # =========================================================================
    # 7. Emissão, Cancelamento e Substituição ADN v1.01
    # =========================================================================

    @mcp.tool()
    async def preview_dps(
        client_id: int,
        servico: Optional[Dict[str, Any]] = None,
        tomador: Optional[Dict[str, Any]] = None,
        customer_id: Optional[int] = None,
        service_item_id: Optional[int] = None,
        tributacao: Optional[Dict[str, Any]] = None,
        ambiente: str = "homologacao",
        serie_dps: str = "900",
        numero_dps: Optional[int] = None,
        data_competencia: Optional[str] = None,
        incluir_ibscbs: bool = True,
    ) -> Dict[str, Any]:
        """Dry-run seguro: gera XML DPS v1.01, calcula tributos e valida contra DPS_v1.01.xsd sem transmitir."""
        amb = normalize_ambiente(ambiente)
        body = _strip_none(
            {
                "client_id": client_id,
                "customer_id": customer_id,
                "service_item_id": service_item_id,
                "ambiente": amb,
                "tomador": tomador or {},
                "servico": servico or {},
                "tributacao": tributacao,
                "serie_dps": serie_dps,
                "numero_dps": numero_dps,
                "data_competencia": data_competencia,
                "incluir_ibscbs": incluir_ibscbs,
                "transmitir": False,
            }
        )
        return await api.post("/api/adn/dps/preview", json_body=body)

    @mcp.tool()
    async def emit_dps(
        client_id: int,
        servico: Optional[Dict[str, Any]] = None,
        tomador: Optional[Dict[str, Any]] = None,
        customer_id: Optional[int] = None,
        service_item_id: Optional[int] = None,
        tributacao: Optional[Dict[str, Any]] = None,
        ambiente: str = "homologacao",
        serie_dps: str = "900",
        numero_dps: Optional[int] = None,
        data_competencia: Optional[str] = None,
        incluir_ibscbs: bool = True,
        transmitir: bool = True,
        enviar_email: bool = False,
        email_destinatario: Optional[str] = None,
        confirmar_emissao: bool = False,
    ) -> Dict[str, Any]:
        """Emite DPS v1.01 usando o Certificado A1 cadastrado na empresa. Bloqueada por padrão; exige travas de ambiente e `confirmar_emissao=True`."""
        amb = assert_emission_allowed(
            cfg,
            "emit_dps",
            ambiente=ambiente,
            confirmar=confirmar_emissao,
            confirm_param_name="confirmar_emissao",
        )
        body = _strip_none(
            {
                "client_id": client_id,
                "customer_id": customer_id,
                "service_item_id": service_item_id,
                "ambiente": amb,
                "tomador": tomador or {},
                "servico": servico or {},
                "tributacao": tributacao,
                "serie_dps": serie_dps,
                "numero_dps": numero_dps,
                "data_competencia": data_competencia,
                "incluir_ibscbs": incluir_ibscbs,
                "transmitir": transmitir,
                "enviar_email": enviar_email,
                "email_destinatario": email_destinatario,
            }
        )
        return await api.post("/api/adn/dps/emitir", json_body=body)

    async def _assert_invoice_target_matches_policy(
        action_name: str,
        *,
        client_id: Optional[int],
        invoice_id: Optional[int],
        chave_nfse: Optional[str],
        confirmar: bool,
        confirm_param_name: str,
    ) -> None:
        """Impede bypass de produção via `invoice_id`/`chave_nfse` (fail-closed quando ambiente da nota é produção ou indefinido)."""
        if cfg.allow_production_emission:
            return
        rows = await api.get("/api/invoices", params={"client_id": client_id})
        invoices = rows if isinstance(rows, list) else []
        chave_digits = "".join(ch for ch in (chave_nfse or "") if ch.isdigit())
        alvo = None
        for item in invoices:
            if invoice_id is not None and item.get("id") == invoice_id:
                alvo = item
                break
            item_chave = "".join(ch for ch in str(item.get("chave") or "") if ch.isdigit())
            if chave_digits and item_chave and item_chave == chave_digits:
                alvo = item
                break
        if alvo is not None:
            amb_nota = alvo.get("ambiente")
            if not amb_nota or normalize_ambiente(amb_nota) == "producao":
                assert_emission_allowed(
                    cfg,
                    action_name,
                    ambiente="producao",
                    confirmar=confirmar,
                    confirm_param_name=confirm_param_name,
                )

    @mcp.tool()
    async def cancel_nfse(
        chave_nfse: str,
        client_id: Optional[int] = None,
        invoice_id: Optional[int] = None,
        ambiente: str = "homologacao",
        motivo_codigo: int = 1,
        motivo_descricao: str = "Cancelamento efetuado devido a erro cadastral na emissão do documento.",
        transmitir: bool = True,
        confirmar_cancelamento: bool = False,
    ) -> Dict[str, Any]:
        """Transmite evento de cancelamento e101101 de NFS-e ao ADN. Exige travas de emissão e `confirmar_cancelamento=True`."""
        if client_id is None and invoice_id is None:
            raise McpSecurityError("Informe `client_id` ou `invoice_id` cadastrado para cancelar a NFS-e.")
        amb = assert_emission_allowed(
            cfg,
            "cancel_nfse",
            ambiente=ambiente,
            confirmar=confirmar_cancelamento,
            confirm_param_name="confirmar_cancelamento",
        )
        await _assert_invoice_target_matches_policy(
            "cancel_nfse",
            client_id=client_id,
            invoice_id=invoice_id,
            chave_nfse=chave_nfse,
            confirmar=confirmar_cancelamento,
            confirm_param_name="confirmar_cancelamento",
        )
        body = _strip_none(
            {
                "client_id": client_id,
                "invoice_id": invoice_id,
                "ambiente": amb,
                "chave_nfse": chave_nfse,
                "motivo_codigo": motivo_codigo,
                "motivo_descricao": motivo_descricao,
                "transmitir": transmitir,
            }
        )
        return await api.post("/api/adn/nfse/cancelar", json_body=body)

    @mcp.tool()
    async def substitute_nfse(
        chave_nfse_substituida: str,
        servico: Dict[str, Any],
        client_id: Optional[int] = None,
        invoice_id_substituida: Optional[int] = None,
        tomador: Optional[Dict[str, Any]] = None,
        tributacao: Optional[Dict[str, Any]] = None,
        ambiente: str = "homologacao",
        motivo_codigo: str = "99",
        motivo_descricao: str = "Substituição de NFS-e para retificação de dados operacionais.",
        serie_dps: str = "900",
        numero_dps: Optional[int] = None,
        data_competencia: Optional[str] = None,
        incluir_ibscbs: bool = True,
        transmitir: bool = True,
        confirmar_substituicao: bool = False,
    ) -> Dict[str, Any]:
        """Executa substituição de NFS-e via ADN v1.01. Exige travas de emissão e `confirmar_substituicao=True`."""
        if client_id is None and invoice_id_substituida is None:
            raise McpSecurityError("Informe `client_id` ou `invoice_id_substituida` cadastrado para substituir a NFS-e.")
        amb = assert_emission_allowed(
            cfg,
            "substitute_nfse",
            ambiente=ambiente,
            confirmar=confirmar_substituicao,
            confirm_param_name="confirmar_substituicao",
        )
        await _assert_invoice_target_matches_policy(
            "substitute_nfse",
            client_id=client_id,
            invoice_id=invoice_id_substituida,
            chave_nfse=chave_nfse_substituida,
            confirmar=confirmar_substituicao,
            confirm_param_name="confirmar_substituicao",
        )
        body = _strip_none(
            {
                "client_id": client_id,
                "invoice_id_substituida": invoice_id_substituida,
                "ambiente": amb,
                "chave_nfse_substituida": chave_nfse_substituida,
                "motivo_codigo": motivo_codigo,
                "motivo_descricao": motivo_descricao,
                "tomador": tomador or {},
                "servico": servico,
                "tributacao": tributacao,
                "serie_dps": serie_dps,
                "numero_dps": numero_dps,
                "data_competencia": data_competencia,
                "incluir_ibscbs": incluir_ibscbs,
                "transmitir": transmitir,
            }
        )
        return await api.post("/api/adn/nfse/substituir", json_body=body)

    @mcp.tool()
    async def list_recurring_batches(client_id: Optional[int] = None) -> Any:
        """Lista os modelos salvos de lotes recorrentes mensais acessíveis ao usuário."""
        return await api.get("/api/recurring-batches", params={"client_id": client_id})

    @mcp.tool()
    async def emit_recurring_batch(
        template_id: int,
        data_competencia: Optional[str] = None,
        ambiente: Optional[str] = None,
        transmitir: Optional[bool] = None,
        enviar_email: Optional[bool] = None,
        valor_override: Optional[float] = None,
        confirmar_emissao: bool = False,
    ) -> Dict[str, Any]:
        """Emite um lote recorrente salvo em 1 clique. Exige travas de emissão (`NFSE_MCP_ALLOW_EMISSION=1`) e `confirmar_emissao=True`."""
        tid = int(template_id)
        # Pré-checagem fail-closed ANTES de qualquer chamada HTTP ao backend
        assert_emission_allowed(
            cfg,
            "emit_recurring_batch",
            ambiente=ambiente or "homologacao",
            confirmar=confirmar_emissao,
            confirm_param_name="confirmar_emissao",
        )
        tpl = await api.get(f"/api/recurring-batches/{tid}")
        target_amb = ambiente or (tpl.get("ambiente") if isinstance(tpl, dict) else None) or "producao"
        amb = assert_emission_allowed(
            cfg,
            "emit_recurring_batch",
            ambiente=target_amb,
            confirmar=confirmar_emissao,
            confirm_param_name="confirmar_emissao",
        )
        body = _strip_none(
            {
                "data_competencia": data_competencia,
                "ambiente": amb,
                "transmitir": transmitir,
                "enviar_email": enviar_email,
                "valor_override": valor_override,
            }
        )
        return await api.post(f"/api/recurring-batches/{tid}/emit", json_body=body)

    # -------------------------------------------------------------------------
    # 7. Termômetro MEI/Simples, Pacote do Contador e Fila de Rascunhos (v0.7+)
    # -------------------------------------------------------------------------

    @mcp.tool()
    async def get_regime_limit(
        client_id: Optional[int] = None,
        ano: Optional[int] = None,
        date_mode: str = "emissao",
    ) -> Dict[str, Any]:
        """Consulta o Termômetro de faturamento anual vs. teto legal do MEI (R$ 81k) e sublimite do Simples Nacional."""
        return await api.get(
            "/api/analytics/regime-limit",
            params={"client_id": client_id, "ano": ano, "date_mode": date_mode},
        )

    @mcp.tool()
    async def email_accountant_package(
        competencia: str,
        destinatario: str,
        client_id: Optional[int] = None,
        mensagem_opcional: Optional[str] = None,
        confirmar_envio: bool = False,
    ) -> Dict[str, Any]:
        """Gera o Pacote Mensal do Contador (.zip com XMLs, PDFs e conferência) e envia por e-mail. Exige `confirmar_envio=True`."""
        assert_sync_allowed(cfg, "email_accountant_package")
        if not confirmar_envio:
            raise McpSecurityError(
                "Confirmação explícita obrigatória para 'email_accountant_package'. "
                "Informe confirmar_envio=True após validar o destinatário e a competência."
            )
        body = _strip_none(
            {
                "competencia": competencia,
                "destinatario": destinatario,
                "client_id": client_id,
                "mensagem_opcional": mensagem_opcional,
            }
        )
        return await api.post("/api/reports/accountant-package/email", json_body=body)

    @mcp.tool()
    async def list_emission_drafts_and_queue(
        client_id: Optional[int] = None,
        status: Optional[str] = None,
        channel: Optional[str] = None,
        limit: int = 50,
    ) -> Dict[str, Any]:
        """Lista rascunhos e itens na fila de reenvio automático (`status`: active|draft|pending_retry|failed_permanent|sent; `channel`: adn|portal_mei)."""
        return await api.get(
            "/api/emission-queue",
            params={
                "client_id": client_id,
                "status": status,
                "channel": channel,
                "limit": max(1, min(limit, 200)),
            },
        )

    @mcp.tool()
    async def get_emission_queue_stats(client_id: Optional[int] = None) -> Dict[str, Any]:
        """Retorna contadores por status (rascunhos, aguardando reenvio, falhas permanentes e enviadas) da fila de emissão."""
        return await api.get("/api/emission-queue/stats", params={"client_id": client_id})

    @mcp.tool()
    async def save_emission_draft(
        client_id: int,
        servico: Dict[str, Any],
        tomador: Optional[Dict[str, Any]] = None,
        ambiente: str = "homologacao",
        data_competencia: Optional[str] = None,
        serie_dps: str = "900",
        tributacao: Optional[Dict[str, Any]] = None,
        customer_id: Optional[int] = None,
        service_item_id: Optional[int] = None,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Salva um rascunho de emissão individual na fila sem reservar numeração DPS nem transmitir."""
        assert_sync_allowed(cfg, "save_emission_draft")
        amb = normalize_ambiente(ambiente)
        body = _strip_none(
            {
                "client_id": int(client_id),
                "ambiente": amb,
                "tomador": tomador or {},
                "servico": servico,
                "tributacao": tributacao,
                "data_competencia": data_competencia,
                "serie_dps": serie_dps,
                "customer_id": customer_id,
                "service_item_id": service_item_id,
                "idempotency_key": idempotency_key,
                "transmitir": False,
            }
        )
        return await api.post("/api/emission-queue/drafts", json_body=body)

    @mcp.tool()
    async def retry_emission_queue_item(
        queue_id: int,
        confirmar_emissao: bool = False,
    ) -> Dict[str, Any]:
        """Dispara a transmissão/reconciliação imediata de um rascunho ou item da fila. Exige travas de emissão e `confirmar_emissao=True`."""
        qid = int(queue_id)
        # Pré-checagem fail-closed antes de qualquer chamada HTTP ao backend
        assert_emission_allowed(
            cfg,
            "retry_emission_queue_item",
            ambiente="homologacao",
            confirmar=confirmar_emissao,
            confirm_param_name="confirmar_emissao",
        )
        item = await api.get(f"/api/emission-queue/{qid}")
        target_amb = (item.get("ambiente") if isinstance(item, dict) else None) or "producao"
        assert_emission_allowed(
            cfg,
            "retry_emission_queue_item",
            ambiente=target_amb,
            confirmar=confirmar_emissao,
            confirm_param_name="confirmar_emissao",
        )
        return await api.post(f"/api/emission-queue/{qid}/retry", json_body={})

    @mcp.tool()
    async def get_apuracao_split_payment(
        competencia: Optional[str] = None,
        client_id: Optional[int] = None,
        aliquota_cbs: float = 8.80,
        aliquota_ibs: float = 17.70,
        faturamento_simulado: Optional[float] = None,
        compras_simuladas: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Calcula Apuração Assistida IBS/CBS (Débitos × Créditos) e projeta impacto de fluxo de caixa do Split Payment (2026–2033+)."""
        return await api.get(
            "/api/reports/apuracao-split",
            params=_strip_none(
                {
                    "competencia": competencia,
                    "client_id": client_id,
                    "aliquota_cbs": aliquota_cbs,
                    "aliquota_ibs": aliquota_ibs,
                    "faturamento_simulado": faturamento_simulado,
                    "compras_simuladas": compras_simuladas,
                }
            ),
        )

    @mcp.tool()
    async def get_treasury_summary(client_id: Optional[int] = None) -> Dict[str, Any]:
        """Retorna KPIs consolidados de Tesouraria & Recebíveis (A Receber, Vencido, Recebido no Mês, Adiantamentos e Pendências)."""
        return await api.get("/api/treasury/summary", params=_strip_none({"client_id": client_id}))

    @mcp.tool()
    async def list_receivable_titles(
        client_id: Optional[int] = None,
        status: Optional[str] = None,
        q: Optional[str] = None,
        limit: int = 50,
    ) -> Dict[str, Any]:
        """Lista títulos a receber da Tesouraria (abertos, parciais, vencidos, liquidados ou pendências de cancelamento)."""
        return await api.get(
            "/api/treasury/titles",
            params=_strip_none({"client_id": client_id, "status": status, "q": q, "limit": limit}),
        )

    @mcp.tool()
    async def check_compliance_2027(
        data_competencia: Optional[str] = None,
        ambiente: str = "homologacao",
        regime_tributario: str = "normal",
        c_trib_nac: Optional[str] = None,
        c_nbs: Optional[str] = None,
        cst_ibscbs: Optional[str] = None,
        c_class_trib: Optional[str] = None,
        c_ind_op: Optional[str] = None,
        tomador_situacao_cadastral: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Executa auditoria pré-transmissão Dual-Layout v1.01/v1.02 (NT 009) e marcos Jan/Mar 2027 (Ato Conjunto RFB/CGIBS nº 7/2026)."""
        return await api.post(
            "/api/tax/check-compliance-2027",
            json_body=_strip_none(
                {
                    "data_competencia": data_competencia,
                    "ambiente": ambiente,
                    "regime_tributario": regime_tributario,
                    "c_trib_nac": c_trib_nac,
                    "c_nbs": c_nbs,
                    "cst_ibscbs": cst_ibscbs,
                    "c_class_trib": c_class_trib,
                    "c_ind_op": c_ind_op,
                    "tomador_situacao_cadastral": tomador_situacao_cadastral,
                }
            ),
        )

    return mcp
