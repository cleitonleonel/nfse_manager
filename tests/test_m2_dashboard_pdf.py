import json
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.api.routers.auth import get_current_user
from app.database import Base, SessionLocal, engine
from app.main import app
from app.models import Client, Invoice, User


@pytest.fixture()
def api_client():
    Base.metadata.create_all(bind=engine)
    app.dependency_overrides[get_current_user] = lambda: User(
        id=998,
        username="pytest_m2",
        role="admin",
        is_active=True,
    )
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


def _seed_m2_client_and_invoices():
    db = SessionLocal()
    try:
        cnpj = "77111222000155"
        existing = db.query(Client).filter(Client.cnpj == cnpj).first()
        if existing:
            db.query(Invoice).filter(Invoice.client_id == existing.id).delete()
            db.delete(existing)
            db.commit()

        c = Client(
            razao_social="EMPRESA M2 ANALYTICS LTDA",
            cnpj=cnpj,
            username=cnpj,
            password="123",
            codigo_municipio="3201308",
            uf="ES",
            regime_tributario="normal",
        )
        db.add(c)
        db.commit()
        db.refresh(c)

        now = datetime.now()
        this_month = now.replace(day=10, hour=10, minute=0, second=0, microsecond=0)
        if this_month > now:
            this_month = now - timedelta(days=1)

        prev_year = this_month.replace(year=this_month.year - 1)
        prev_month = (this_month.replace(day=1) - timedelta(days=5))

        invoices = [
            # Nota emitida este mês, competência também deste mês: R$ 1.500,00
            Invoice(
                client_id=c.id,
                numero="1001",
                chave="M2CHAVE0000000000000000000000000000000000000000001",
                data_emissao=this_month,
                payload_dps_json=json.dumps({"data_competencia": this_month.strftime("%Y-%m-%d")}),
                valor=1500.0,
                valor_liquido=1450.0,
                valor_iss=75.0,
                valor_ibs=1.5,
                valor_cbs=13.5,
                tipo="emitidas",
                status="autorizada",
                tomador_nome="Tomador Alpha",
                tomador_documento="11222333000181",
                ambiente="producao",
            ),
            # Nota emitida este mês, mas competência do mês anterior: R$ 500,00
            Invoice(
                client_id=c.id,
                numero="1002",
                chave="M2CHAVE0000000000000000000000000000000000000000002",
                data_emissao=this_month,
                payload_dps_json=json.dumps({"data_competencia": prev_month.strftime("%Y-%m-%d")}),
                valor=500.0,
                valor_liquido=500.0,
                valor_iss=25.0,
                tipo="emitidas",
                status="autorizada",
                tomador_nome="Tomador Beta",
                tomador_documento="22333444000172",
                ambiente="producao",
            ),
            # Nota emitida no ano anterior (para comparativo YoY): R$ 1.000,00
            Invoice(
                client_id=c.id,
                numero="0901",
                chave="M2CHAVE0000000000000000000000000000000000000000003",
                data_emissao=prev_year,
                payload_dps_json=json.dumps({"data_competencia": prev_year.strftime("%Y-%m-%d")}),
                valor=1000.0,
                valor_liquido=1000.0,
                valor_iss=50.0,
                tipo="emitidas",
                status="autorizada",
                tomador_nome="Tomador YoY",
                tomador_documento="33444555000163",
                ambiente="producao",
            ),
            # Nota cancelada neste mês (não deve somar na receita da competência)
            Invoice(
                client_id=c.id,
                numero="1003",
                chave="M2CHAVE0000000000000000000000000000000000000000004",
                data_emissao=this_month,
                payload_dps_json=json.dumps({"data_competencia": this_month.strftime("%Y-%m-%d")}),
                valor=9999.0,
                tipo="emitidas",
                status="cancelada",
                tomador_nome="Tomador Cancelado",
                tomador_documento="44555666000154",
                ambiente="producao",
            ),
        ]
        db.add_all(invoices)
        db.commit()
        return c.id, this_month.strftime("%Y-%m")
    finally:
        db.close()


def test_analytics_date_mode_and_yoy(api_client: TestClient):
    client_id, comp_str = _seed_m2_client_and_invoices()

    # Stats com period=12m e date_mode=emissao: 1500 + 500 = 2000 (YoY = 1000 => +100%)
    r_stats = api_client.get(
        f"/api/analytics/stats?client_id={client_id}&period=12m&date_mode=emissao"
    )
    assert r_stats.status_code == 200
    st = r_stats.json()
    assert st["date_mode"] == "emissao"
    assert st["period"] == "12m"
    assert st["valor_emitidas"] == pytest.approx(2000.0)
    assert st["valor_emitidas_yoy"] == pytest.approx(1000.0)
    assert st["variacao_yoy_pct"] == pytest.approx(100.0)

    # Chart com compare_yoy=true e date_mode=competencia
    r_chart = api_client.get(
        f"/api/analytics/chart?client_id={client_id}&period=12m&date_mode=competencia&compare_yoy=true"
    )
    assert r_chart.status_code == 200
    ch = r_chart.json()
    assert ch["date_mode"] == "competencia"
    assert ch["compare_yoy"] is True
    assert ch["total_atual"] == pytest.approx(2000.0)
    assert ch["total_yoy"] == pytest.approx(1000.0)
    assert ch["variacao_yoy_pct"] == pytest.approx(100.0)
    assert any(p["valor_yoy"] == pytest.approx(1000.0) for p in ch["points"])

    # Chart 7d em modo emissao vs competencia (a nota de R$500 tem competencia no mês anterior)
    r_chart_em = api_client.get(
        f"/api/analytics/chart?client_id={client_id}&period=7d&date_mode=emissao"
    )
    r_chart_cp = api_client.get(
        f"/api/analytics/chart?client_id={client_id}&period=7d&date_mode=competencia"
    )
    assert r_chart_em.status_code == 200
    assert r_chart_cp.status_code == 200
    assert r_chart_em.json()["total_atual"] >= r_chart_cp.json()["total_atual"]

    # Ranking com date_mode=competencia
    r_rank = api_client.get("/api/analytics/ranking?period=12m&date_mode=competencia")
    assert r_rank.status_code == 200
    assert "top_emitidas" in r_rank.json()

    # Relatório mensal de competência em PDF
    r_pdf = api_client.get(
        f"/api/reports/competencia?competencia={comp_str}&client_id={client_id}&format=pdf"
    )
    assert r_pdf.status_code == 200
    assert "application/pdf" in r_pdf.headers.get("content-type", "")
    assert r_pdf.content.startswith(b"%PDF-")
    assert len(r_pdf.content) > 500

    # Formato inválido deve retornar 400
    r_bad = api_client.get(
        f"/api/reports/competencia?competencia={comp_str}&client_id={client_id}&format=docx"
    )
    assert r_bad.status_code == 400
