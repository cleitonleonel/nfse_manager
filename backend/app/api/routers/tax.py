"""Router Tributário - Cálculo e validação de ISSQN, Retenções Federais e IBS/CBS (NT 1.101 / v1.01).

Delega ao `AdnService` (que utiliza o motor tributário de `pynfse.adn`).
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.routers.auth import get_current_user
from app.api.routers.catalogs import _get_env_catalog_policy
from app.database import get_db
from app.schemas import (
    LocacaoImovelTaxRequest,
    SimplesNacionalTaxRequest,
    TaxCalculationRequest,
    TaxValidationRequest,
)
from app.services.adn_service import AdnService
from app.services.layout_2027_service import avaliar_conformidade_2027

router = APIRouter(prefix="/api/tax", tags=["tax", "ibscbs"], dependencies=[Depends(get_current_user)])


class Compliance2027Request(BaseModel):
    data_competencia: Optional[str] = None
    ambiente: str = "homologacao"
    layout_policy: Optional[str] = None
    regime_tributario: str = "normal"
    c_trib_nac: Optional[str] = None
    c_nbs: Optional[str] = None
    cst_ibscbs: Optional[str] = None
    c_class_trib: Optional[str] = None
    c_ind_op: Optional[str] = None
    apurar_ibscbs_simples: bool = False
    tem_imovel: bool = False
    eh_plataforma_digital: bool = False
    eh_bem_imaterial: bool = False
    tomador_situacao_cadastral: Optional[str] = None


@router.post("/calculate")
def calculate_taxes(req: TaxCalculationRequest):
    """Calcula ISSQN, Retenções Federais (PIS, COFINS, IRRF, CSLL, INSS) e IBS/CBS conforme regras da NT 1.101."""
    return AdnService.calcular_tributos(req)


@router.post("/calculate-simples")
def calculate_simples_nacional_taxes(req: SimplesNacionalTaxRequest):
    """Calcula o grupo gTribSN (IBS/CBS por dentro do Simples Nacional na NFS-e — NT 2026.005 / NT 009)."""
    return AdnService.calcular_simples_nacional(req)


@router.post("/calculate-locacao")
def calculate_locacao_imovel_taxes(req: LocacaoImovelTaxRequest):
    """Calcula IBS/CBS (cClassTrib 200027, redução 70%, redutor social LC 214/2025) e vencimento mensal para locação de imóveis."""
    return AdnService.calcular_locacao_imovel(req)


@router.post("/validate-ibscbs")
def validate_ibscbs_rules(req: TaxValidationRequest):
    """Valida as regras de negócio de IBS/CBS (CST x cClassTrib x cNBS, cIndOp, gTribRegular, gDif, etc.)."""
    return AdnService.validar_ibscbs(req)


@router.post("/check-compliance-2027")
def check_compliance_2027(req: Compliance2027Request, db: Session = Depends(get_db)):
    """Executa checklist normativo pré-transmissão para Dual-Layout v1.01/v1.02 (NT 009) e marcos Jan/Mar 2027."""
    policy = _get_env_catalog_policy(db)
    amb = (req.ambiente or "homologacao").strip().lower()
    default_layout = policy["layout_producao"] if amb == "producao" else policy["layout_homologacao"]
    return avaliar_conformidade_2027(
        data_competencia=req.data_competencia,
        ambiente=amb,
        layout_policy=req.layout_policy or default_layout,
        regime_tributario=req.regime_tributario,
        c_trib_nac=req.c_trib_nac,
        c_nbs=req.c_nbs,
        cst_ibscbs=req.cst_ibscbs,
        c_class_trib=req.c_class_trib,
        c_ind_op=req.c_ind_op,
        apurar_ibscbs_simples=req.apurar_ibscbs_simples,
        tem_imovel=req.tem_imovel,
        eh_plataforma_digital=req.eh_plataforma_digital,
        eh_bem_imaterial=req.eh_bem_imaterial,
        tomador_situacao_cadastral=req.tomador_situacao_cadastral,
    )
