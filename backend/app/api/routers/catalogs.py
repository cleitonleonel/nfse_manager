"""Router de Catálogos Tributários e de Serviços da NFS-e Nacional (ADN / Sefin Nacional v1.01).

Delega as consultas à camada `AdnService` (que consome o pacote `pynfse.adn`).
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.routers.auth import get_current_user, require_admin_user
from app.database import get_db
from app.models import SystemSetting, User
from app.services.adn_service import AdnService
from app.services.audit_service import AuditService, get_client_ip
from app.services.layout_2027_service import normalize_layout_policy

router = APIRouter(prefix="/api/catalogs", tags=["catalogs"], dependencies=[Depends(get_current_user)])

CATALOG_POLICY_KEY_PROD = "catalog_ibscbs_version_producao"
CATALOG_POLICY_KEY_HOMOLOG = "catalog_ibscbs_version_homologacao"
LAYOUT_POLICY_KEY_PROD = "nfse_layout_version_producao"
LAYOUT_POLICY_KEY_HOMOLOG = "nfse_layout_version_homologacao"
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class CatalogEnvPolicyUpdate(BaseModel):
    producao: Optional[str] = None
    homologacao: Optional[str] = None
    layout_producao: Optional[str] = None
    layout_homologacao: Optional[str] = None


def _normalize_policy_value(val: Optional[str]) -> str:
    raw = (val or "auto").strip().lower()
    if raw in ("", "auto", "latest", "ultima"):
        return "auto"
    if not _ISO_DATE_RE.match(raw):
        raise HTTPException(
            status_code=400,
            detail=f"Versão/vigência inválida: '{val}'. Use 'auto' ou data 'AAAA-MM-DD'.",
        )
    return raw


def _list_available_vigencias() -> List[Dict[str, str]]:
    """Coleta datas de vigência disponíveis nos catálogos IBS/CBS carregados."""
    dates: set[str] = set()
    for item in AdnService.listar_cclasstrib(apenas_nfse=True) or []:
        for k in ("inicio_vigencia", "data_inicio_vigencia", "dIniVig"):
            v = str(item.get(k) or "").strip()[:10]
            if _ISO_DATE_RE.match(v):
                dates.add(v)
    for item in AdnService.listar_indop() or []:
        for k in ("inicio_vigencia", "data_inicio_vigencia", "dIniVig"):
            v = str(item.get(k) or "").strip()[:10]
            if _ISO_DATE_RE.match(v):
                dates.add(v)
    # Garante visibilidade dos marcos oficiais da base V0074 (vigência dupla 06/12 e 07/12/2026)
    dates.update({"2026-12-06", "2026-12-07"})
    ordered = sorted(dates, reverse=True)
    options: List[Dict[str, str]] = [
        {"value": "auto", "label": "Automática — vigente na competência da nota (recomendado)"}
    ]
    for idx, d in enumerate(ordered):
        suffix = " (última)" if idx == 0 else ""
        options.append({"value": d, "label": f"Tabela vigente em {d}{suffix}"})
    return options


def _get_env_catalog_policy(db: Session) -> Dict[str, str]:
    rows = (
        db.query(SystemSetting)
        .filter(
            SystemSetting.key.in_(
                [
                    CATALOG_POLICY_KEY_PROD,
                    CATALOG_POLICY_KEY_HOMOLOG,
                    LAYOUT_POLICY_KEY_PROD,
                    LAYOUT_POLICY_KEY_HOMOLOG,
                ]
            )
        )
        .all()
    )
    kv = {r.key: (r.value or "auto").strip() for r in rows}
    return {
        "producao": kv.get(CATALOG_POLICY_KEY_PROD) or "auto",
        "homologacao": kv.get(CATALOG_POLICY_KEY_HOMOLOG) or "auto",
        "layout_producao": kv.get(LAYOUT_POLICY_KEY_PROD) or "1.01",
        "layout_homologacao": kv.get(LAYOUT_POLICY_KEY_HOMOLOG) or "auto",
    }


def _resolve_effective_competencia(
    db: Session,
    data_competencia: Optional[str],
    ambiente: Optional[str],
) -> Optional[str]:
    amb = (ambiente or "").strip().lower()
    if amb in ("producao", "homologacao"):
        policy = _get_env_catalog_policy(db)
        pinned = policy.get(amb, "auto")
        if pinned and pinned != "auto":
            return pinned
    return data_competencia


@router.get("/cst")
def get_cst_table(
    apenas_nfse: bool = Query(False, description="Filtrar apenas CSTs com classificações aplicáveis à NFS-e"),
):
    """Lista os 18 Códigos de Situação Tributária (CST) do IBS/CBS e suas classificações."""
    return AdnService.listar_cst(apenas_nfse=apenas_nfse)


@router.get("/cclasstrib")
def get_cclasstrib_table(
    cst: Optional[str] = Query(None, description="Filtrar pelo código CST (3 dígitos, ex: 000, 200)"),
    apenas_nfse: bool = Query(False, description="Retornar apenas códigos com IndNfse=True ou presentes no Anexo VIII"),
    apenas_anexo_viii: bool = Query(False, description="Retornar apenas os códigos presentes no Anexo VIII da NFS-e"),
    q: Optional[str] = Query(None, description="Busca textual por código ou descrição"),
    data_competencia: Optional[str] = Query(None, description="Filtrar por vigência na data AAAA-MM-DD"),
    ambiente: Optional[str] = Query(None, description="producao | homologacao (aplica vigência fixada do ambiente)"),
    db: Session = Depends(get_db),
):
    """Lista e filtra a tabela oficial de códigos cClassTrib da Reforma Tributária."""
    eff_comp = _resolve_effective_competencia(db, data_competencia, ambiente)
    return AdnService.listar_cclasstrib(
        cst=cst,
        apenas_nfse=apenas_nfse,
        apenas_anexo_viii=apenas_anexo_viii,
        q=q,
        data_competencia=eff_comp,
    )


@router.get("/cclasstrib/{codigo}")
def get_cclasstrib_detail(
    codigo: str,
    data_competencia: Optional[str] = Query(None, description="Validar vigência na data AAAA-MM-DD"),
):
    """Retorna os metadados detalhados de um código cClassTrib de 6 dígitos."""
    item = AdnService.obter_cclasstrib(codigo, data_competencia=data_competencia)
    if not item:
        raise HTTPException(status_code=404, detail=f"cClassTrib '{codigo}' não encontrado.")
    return item


@router.get("/servicos")
def get_servicos_ctribnac(
    item_lc116: Optional[str] = Query(None, description="Filtrar pelo item da LC 116 (ex: 01.01, 17.14)"),
    q: Optional[str] = Query(None, description="Termo de busca por código ou descrição do serviço"),
    limite: int = Query(400, ge=1, le=1000),
):
    """Lista ou pesquisa os 338 códigos de tributação nacional (cTribNac - 6 dígitos) da LC 116/2003."""
    return AdnService.listar_servicos(item_lc116=item_lc116, q=q, limite=limite)


@router.get("/servicos/{c_trib_nac}")
def get_servico_ctribnac_detail(c_trib_nac: str):
    """Obtém detalhes de um código cTribNac (6 dígitos), regras de incidência do ISSQN e correlações do Anexo VIII."""
    srv = AdnService.obter_servico(c_trib_nac)
    if not srv:
        raise HTTPException(status_code=404, detail=f"Serviço cTribNac '{c_trib_nac}' não encontrado.")
    return srv


@router.get("/lc116")
def get_subitens_lc116():
    """Lista todos os subitens da LC 116/2003 com seus respectivos desdobramentos cTribNac."""
    return AdnService.listar_lc116()


@router.get("/correlacoes")
def get_correlacoes_anexo_viii(
    q: Optional[str] = Query(None, description="Busca textual por NBS, descrição, LC 116 ou cClassTrib"),
    item_lc116: Optional[str] = Query(None, description="Filtrar pelo subitem da LC 116 (ex: 01.01)"),
    c_trib_nac: Optional[str] = Query(None, description="Filtrar pelo código cTribNac (6 dígitos, ex: 010101)"),
    c_nbs: Optional[str] = Query(None, description="Filtrar pelo código NBS (ex: 115022000)"),
    c_class_trib: Optional[str] = Query(None, description="Filtrar pelo código cClassTrib (ex: 000001, 200029)"),
    indop: Optional[str] = Query(None, description="Filtrar pelo código cIndOp (ex: 100301)"),
    data_competencia: Optional[str] = Query(None, description="Filtrar por vigência na data AAAA-MM-DD"),
    ambiente: Optional[str] = Query(None, description="producao | homologacao"),
    limite: int = Query(100, ge=1, le=2000),
    db: Session = Depends(get_db),
):
    """Busca na matriz oficial do Anexo VIII / Calculadora RFB (correlações LC 116, NBS, INDOP e cClassTrib)."""
    eff_comp = _resolve_effective_competencia(db, data_competencia, ambiente)
    return AdnService.buscar_correlacoes(
        q=q,
        item_lc116=item_lc116,
        c_trib_nac=c_trib_nac,
        c_nbs=c_nbs,
        c_class_trib=c_class_trib,
        indop=indop,
        data_competencia=eff_comp,
        limite=limite,
    )


@router.get("/indop")
def get_indop_table(
    data_competencia: Optional[str] = Query(None, description="Filtrar por vigência na data AAAA-MM-DD"),
    ambiente: Optional[str] = Query(None, description="producao | homologacao"),
    db: Session = Depends(get_db),
):
    """Lista a tabela de Códigos Indicadores de Operação (cIndOp) e regras de local de incidência IBS/CBS."""
    eff_comp = _resolve_effective_competencia(db, data_competencia, ambiente)
    return AdnService.listar_indop(data_competencia=eff_comp)


@router.get("/atividades-simples")
def get_atividades_simples_nacional(
    apenas_nfse: bool = Query(False, description="Retornar apenas atividades habilitadas para NFS-e (tpDoc=91)"),
    data_competencia: Optional[str] = Query(None, description="Filtrar por vigência na data AAAA-MM-DD"),
):
    """Lista as atividades oficiais do Simples Nacional (cAtivSN — NT 2026.005 / base RFB V0073)."""
    return AdnService.listar_atividades_simples(
        apenas_nfse=apenas_nfse,
        data_competencia=data_competencia,
    )


@router.get("/simples-nacional")
def get_catalogo_simples_nacional():
    """Retorna o catálogo oficial completo do Simples Nacional (atividades, regimes, tpRBSN e transição)."""
    return AdnService.obter_catalogo_simples_nacional()


@router.get("/nbs")
def get_nbs_table(
    q: Optional[str] = Query(None, description="Busca textual por código NBS ou descrição"),
    item_lc116: Optional[str] = Query(None, description="Filtrar pelo subitem da LC 116 (ex: 01.01)"),
    apenas_anexo_viii: bool = Query(False, description="Retornar apenas NBS listadas no Anexo VIII"),
    limite: int = Query(1000, ge=1, le=2000),
):
    """Lista e pesquisa a tabela oficial completa de códigos NBS (920+ itens)."""
    return AdnService.listar_nbs(
        q=q,
        item_lc116=item_lc116,
        apenas_anexo_viii=apenas_anexo_viii,
        limite=limite,
    )


@router.get("/nbs/{c_nbs}/combinacoes")
def get_nbs_combinacoes(
    c_nbs: str,
    c_trib_nac: Optional[str] = Query(None, description="Filtrar adicionalmente pelo cTribNac (6 dígitos)"),
    data_competencia: Optional[str] = Query(None, description="Filtrar combinações vigentes na data AAAA-MM-DD"),
):
    """Retorna as opções compatíveis de cClassTrib e cIndOp para a NBS informada (Anexo VIII × Calculadora RFB)."""
    return AdnService.listar_combinacoes_por_nbs(
        c_nbs=c_nbs,
        c_trib_nac=c_trib_nac,
        data_competencia=data_competencia,
    )


@router.get("/favoritos")
def get_favoritos():
    """Retorna os presets favoritos de serviços para preenchimento rápido de DPS."""
    return AdnService.listar_favoritos()


@router.get("/status")
def get_catalogs_status(
    check_remote: bool = Query(
        False,
        description="Consultar também a API da Receita Federal e gov.br/nfse para verificar atualizações",
    ),
):
    """Retorna metadados, versão oficial vigente (RFB / Anexos VII e VIII), diretório ativo e totais dos catálogos."""
    return AdnService.obter_status_catalogos(check_remote=check_remote)


@router.get("/env-policy")
def get_catalog_env_policy(db: Session = Depends(get_db)):
    """Retorna a vigência da tabela IBS/CBS e a versão do leiaute DPS/NFS-e (v1.01/v1.02) por ambiente."""
    policy = _get_env_catalog_policy(db)
    status = AdnService.obter_status_catalogos(check_remote=False)
    return {
        "producao": policy["producao"],
        "homologacao": policy["homologacao"],
        "layout_producao": policy["layout_producao"],
        "layout_homologacao": policy["layout_homologacao"],
        "versao_db": status.get("versao_db") if isinstance(status, dict) else None,
        "opcoes": _list_available_vigencias(),
        "opcoes_layout": [
            {"value": "auto", "label": "Automático (v1.01 em 2026 / v1.02 NT 009 em 2027+)"},
            {"value": "1.01", "label": "Fixar v1.01 (XSD vigente 2026)"},
            {"value": "1.02", "label": "Fixar v1.02 (NT 009 v1.02 — Reforma Tributária 2027)"},
        ],
    }


@router.put("/env-policy")
def update_catalog_env_policy(
    req: CatalogEnvPolicyUpdate,
    request: Request,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin_user),
):
    """Define a vigência IBS/CBS e versão do leiaute (v1.01/v1.02) separadamente para Produção e Homologação."""
    updates: Dict[str, str] = {}
    if req.producao is not None:
        updates[CATALOG_POLICY_KEY_PROD] = _normalize_policy_value(req.producao)
    if req.homologacao is not None:
        updates[CATALOG_POLICY_KEY_HOMOLOG] = _normalize_policy_value(req.homologacao)
    try:
        if req.layout_producao is not None:
            updates[LAYOUT_POLICY_KEY_PROD] = normalize_layout_policy(req.layout_producao)
        if req.layout_homologacao is not None:
            updates[LAYOUT_POLICY_KEY_HOMOLOG] = normalize_layout_policy(req.layout_homologacao)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    for key, value in updates.items():
        row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
        if row:
            row.value = value
        else:
            db.add(SystemSetting(key=key, value=value))
    db.commit()

    policy = _get_env_catalog_policy(db)
    AuditService.record(
        db,
        action="system.catalogs_env_policy",
        entity_type="catalog",
        current_user=_admin,
        summary=(
            f"Política IBS/CBS & Leiaute atualizada "
            f"(Prod={policy['producao']}/v{policy['layout_producao']}, "
            f"Homolog={policy['homologacao']}/v{policy['layout_homologacao']})."
        ),
        details=policy,
        status="success",
        ip_address=get_client_ip(request),
        commit=True,
    )
    return {
        "producao": policy["producao"],
        "homologacao": policy["homologacao"],
        "layout_producao": policy["layout_producao"],
        "layout_homologacao": policy["layout_homologacao"],
        "opcoes": _list_available_vigencias(),
    }


@router.post("/sync")
def sync_catalogs_from_official_sources(
    request: Request,
    force: bool = Query(False, description="Forçar gravação mesmo se a versão oficial já estiver atual"),
    validar_calculadora: bool = Query(
        False,
        description="Consultar combinações aceitas na calculadora piloto RFB por NBS (mais lento)",
    ),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin_user),
):
    """Sincroniza os catálogos fiscais no cache compartilhado a partir das fontes oficiais RFB e gov.br/nfse (somente admin)."""
    res = AdnService.sincronizar_catalogos_oficiais(
        force=force,
        validar_calculadora=validar_calculadora,
    )
    AuditService.record(
        db,
        action="system.catalogs_sync",
        entity_type="catalog",
        current_user=_admin,
        summary="Sincronização dos catálogos fiscais oficiais (RFB / gov.br/nfse) executada.",
        details={
            "force": force,
            "validar_calculadora": validar_calculadora,
            "atualizado": res.get("atualizado") if isinstance(res, dict) else None,
            "versao_db": ((res.get("metadados") or {}).get("versao_db") if isinstance(res, dict) else None),
        },
        status="success",
        ip_address=get_client_ip(request),
        commit=True,
    )
    return res
