"""Testes da Fase 3: Dual-Layout v1.01/v1.02 (NT 009) e Cronograma 2027 (Jan/Mar 2027)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app
from app.models import init_db
from app.services.layout_2027_service import resolve_layout_version


def test_resolve_layout_version_auto_e_fixo():
    assert resolve_layout_version("1.01", "2027-03-15") == "1.01"
    assert resolve_layout_version("1.02", "2026-12-26") == "1.02"
    assert resolve_layout_version("auto", "2026-12-31") == "1.01"
    assert resolve_layout_version("auto", "2027-01-01") == "1.02"


def test_compliance_2027_marcos_janeiro_marco_e_situacao_cadastral():
    init_db()
    with TestClient(app) as client:
        # 1. Subitem 1.05 (Software/SaaS) em 01/03/2027 sem IBS/CBS -> bloqueio no marco de Março/2027
        r1 = client.post(
            "/api/tax/check-compliance-2027",
            json={
                "data_competencia": "2027-03-05",
                "ambiente": "homologacao",
                "regime_tributario": "normal",
                "c_trib_nac": "010501",
            },
        )
        assert r1.status_code == 200, r1.text
        d1 = r1.json()
        assert d1["conforme"] is False
        assert d1["enquadramento_marco_2027"] == "marco_marco_2027"
        assert d1["layout_efetivo"] == "1.02"
        assert len(d1["bloqueios"]) >= 1

        # 2. Mesmo subitem 1.05 em 05/03/2027 com IBS/CBS + NBS + tomador ATIVO -> conforme
        r2 = client.post(
            "/api/tax/check-compliance-2027",
            json={
                "data_competencia": "2027-03-05",
                "ambiente": "homologacao",
                "regime_tributario": "normal",
                "c_trib_nac": "010501",
                "c_nbs": "115021000",
                "cst_ibscbs": "000",
                "c_class_trib": "000001",
                "c_ind_op": "100301",
                "tomador_situacao_cadastral": "ATIVA",
            },
        )
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["conforme"] is True
        assert d2["bloqueios"] == []

        # 3. Tomador BAIXADO na RFB -> bloqueio cadastral preventivo 2027
        r3 = client.post(
            "/api/tax/check-compliance-2027",
            json={
                "data_competencia": "2027-01-15",
                "ambiente": "producao",
                "regime_tributario": "simples",
                "tomador_situacao_cadastral": "BAIXADA",
            },
        )
        assert r3.status_code == 200
        assert r3.json()["conforme"] is False
        assert any("BAIXADA" in b for b in r3.json()["bloqueios"])

        # 4. Política Dual-Layout em /api/catalogs/env-policy
        r_pol = client.put(
            "/api/catalogs/env-policy",
            json={"layout_producao": "1.01", "layout_homologacao": "1.02"},
        )
        assert r_pol.status_code == 200, r_pol.text
        assert r_pol.json()["layout_producao"] == "1.01"
        assert r_pol.json()["layout_homologacao"] == "1.02"
