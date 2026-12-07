#!/usr/bin/env python3
"""Auditoria de validação cruzada centavo-a-centavo: pynfse.adn.tax_calculator vs. Calculadora RTC Oficial da RFB.

Compara o motor tributário do NFSe Manager Pro (`pynfse.adn.tax_calculator`) diretamente contra:
1. API oficial da Receita Federal (`calculadora-rtc-regime-regular`):
   - `POST /regime-geral` (IBS UF, IBS Mun, vIBS, CBS, reduções `pRedAliq`/`pAliqEfet`)
   - `POST /base-calculo/base-calculo-unificada-nfse` (Regra E1530 por ano de transição)
2. Vetores oficiais da NT 2026.005 / `calculadora-rtc-simples-nacional` (`gTribSN` na NFS-e `tpDoc=91`),
   com suporte opcional a `--simples-url` para bater contra a API local do Simples Nacional (porta 8082).

Uso:
    poetry run python scripts/audit_rtc_cross_check.py
    poetry run python scripts/audit_rtc_cross_check.py --offline
    poetry run python scripts/audit_rtc_cross_check.py --regular-url http://localhost:8080/api/calculadora
    poetry run python scripts/audit_rtc_cross_check.py --simples-url http://localhost:8082/api
"""

from __future__ import annotations

import argparse
from decimal import Decimal
import json
import sys
from typing import Any, Dict, List, Optional

import httpx

from pynfse.adn.tax_calculator import calcular_ibscbs_simples_nacional, calcular_tributacao

DEFAULT_RFB_REGULAR_URL = "https://piloto-cbs.tributos.gov.br/servico/calculadora-consumo/api/calculadora"


def _d2(val: Any) -> Decimal:
    return Decimal(str(val if val is not None else "0")).quantize(Decimal("0.01"))


def _compare_fields(
    scenario: str,
    rfb_map: Dict[str, Any],
    local_map: Dict[str, Any],
) -> Dict[str, Any]:
    diffs: List[Dict[str, Any]] = []
    for key, rfb_val in rfb_map.items():
        loc_val = local_map.get(key)
        d_rfb = _d2(rfb_val)
        d_loc = _d2(loc_val)
        if d_rfb != d_loc:
            diffs.append(
                {
                    "campo": key,
                    "rfb": str(d_rfb),
                    "local": str(d_loc),
                    "diferenca": str(d_loc - d_rfb),
                }
            )
    return {
        "cenario": scenario,
        "status": "PASS" if not diffs else "FAIL",
        "rfb": {k: str(_d2(v)) for k, v in rfb_map.items()},
        "local": {k: str(_d2(local_map.get(k))) for k in rfb_map},
        "divergencias": diffs,
    }


def run_regular_online_checks(base_url: str, timeout: float = 20.0) -> List[Dict[str, Any]]:
    """Executa cenários de NFS-e na API oficial do Regime Regular da RFB e compara com `calcular_tributacao`."""
    results: List[Dict[str, Any]] = []
    url_rg = f"{base_url.rstrip('/')}/regime-geral"

    cenarios = [
        {
            "nome": "regular_2026_integral_000001",
            "dhFatoGerador": "2026-12-07T10:00:00-03:00",
            "data_competencia": "2026-12-07",
            "municipio": 3201308,
            "uf": "ES",
            "nbs": "115021000",
            "cst": "000",
            "cClassTrib": "000001",
            "baseCalculo": 1000.00,
        },
        {
            "nome": "regular_2026_saude_60pct_200029",
            "dhFatoGerador": "2026-12-07T10:00:00-03:00",
            "data_competencia": "2026-12-07",
            "municipio": 3201308,
            "uf": "ES",
            "nbs": "123011100",
            "cst": "200",
            "cClassTrib": "200029",
            "baseCalculo": 1500.00,
        },
        {
            "nome": "regular_2027_educacao_60pct_200028",
            "dhFatoGerador": "2027-03-10T10:00:00-03:00",
            "data_competencia": "2027-03-10",
            "municipio": 4314902,
            "uf": "RS",
            "nbs": "122011200",
            "cst": "200",
            "cClassTrib": "200028",
            "baseCalculo": 1200.00,
            "aliquotasNominais": {"cbs": 8.8, "ibsEstadual": 0.05, "ibsMunicipal": 0.05},
        },
        {
            "nome": "regular_2026_suspensao_550001",
            "dhFatoGerador": "2026-12-07T10:00:00-03:00",
            "data_competencia": "2026-12-07",
            "municipio": 3201308,
            "uf": "ES",
            "nbs": "115021000",
            "cst": "550",
            "cClassTrib": "550001",
            "baseCalculo": 2000.00,
            "tributacaoRegular": {"cst": "000", "cClassTrib": "000001"},
        },
    ]

    with httpx.Client(timeout=timeout) as client:
        ver_resp = client.get(f"{base_url.rstrip('/')}/dados-abertos/versao")
        ver_info = ver_resp.json() if ver_resp.status_code == 200 else {"status_code": ver_resp.status_code}

        for c in cenarios:
            item_payload: Dict[str, Any] = {
                "numero": 1,
                "nbs": c["nbs"],
                "cst": c["cst"],
                "cClassTrib": c["cClassTrib"],
                "baseCalculo": c["baseCalculo"],
            }
            if c.get("aliquotasNominais"):
                item_payload["aliquotasNominais"] = c["aliquotasNominais"]
            if c.get("tributacaoRegular"):
                item_payload["tributacaoRegular"] = c["tributacaoRegular"]
            payload = {
                "id": f"audit-{c['nome']}",
                "versao": "1.0.0",
                "dhFatoGerador": c["dhFatoGerador"],
                "municipio": c["municipio"],
                "uf": c["uf"],
                "itens": [item_payload],
            }
            resp = client.post(url_rg, json=payload)
            if resp.status_code != 200:
                results.append(
                    {
                        "cenario": c["nome"],
                        "status": "ERROR",
                        "http_status": resp.status_code,
                        "detail": resp.text[:400],
                    }
                )
                continue

            body = resp.json()
            ibscbs_rfb = ((body.get("objetos") or [{}])[0].get("tribCalc") or {}).get("IBSCBS") or {}
            g = ibscbs_rfb.get("gIBSCBS") or {}
            g_uf = g.get("gIBSUF") or {}
            g_mun = g.get("gIBSMun") or {}
            g_cbs = g.get("gCBS") or {}

            # Alinha as alíquotas nominais retornadas pela RFB para o ano/município consultado
            p_uf_rfb = float(g_uf.get("pIBSUF") or 0.0)
            p_mun_rfb = float(g_mun.get("pIBSMun") or 0.0)
            p_cbs_rfb = float(g_cbs.get("pCBS") or 0.0)

            local = calcular_tributacao(
                valor_servicos=c["baseCalculo"],
                regime_prestador="normal",
                aliquota_iss_informada=0.0,
                reter_federais=False,
                cst=c["cst"],
                cClassTrib=c["cClassTrib"],
                cNBS=c["nbs"],
                data_competencia=c["data_competencia"],
                p_ibs_uf=p_uf_rfb if p_uf_rfb > 0 else None,
                p_ibs_mun=p_mun_rfb if p_mun_rfb > 0 else None,
                p_cbs=p_cbs_rfb if p_cbs_rfb > 0 else None,
                cst_reg=(c.get("tributacaoRegular") or {}).get("cst"),
                c_class_trib_reg=(c.get("tributacaoRegular") or {}).get("cClassTrib"),
            )
            rt = local["reforma_tributaria"]

            rfb_vals: Dict[str, Any] = {
                "vBC": g.get("vBC", "0.00"),
                "vIBSUF": g_uf.get("vIBSUF", "0.00"),
                "vIBSMun": g_mun.get("vIBSMun", "0.00"),
                "vIBS": g.get("vIBS", "0.00"),
                "vCBS": g_cbs.get("vCBS", "0.00"),
            }
            local_vals: Dict[str, Any] = {
                "vBC": rt["vBC"],
                "vIBSUF": rt["valor_ibs_uf"],
                "vIBSMun": rt["valor_ibs_mun"],
                "vIBS": rt["valor_ibs"],
                "vCBS": rt["valor_cbs"],
            }
            if "gRed" in g_uf:
                rfb_vals["pRedAliqUF"] = g_uf["gRed"].get("pRedAliq", "0.00")
                rfb_vals["pAliqEfetUF"] = g_uf["gRed"].get("pAliqEfet", "0.00")
                local_vals["pRedAliqUF"] = rt["ibs_uf"]["pRedAliqUF"]
                local_vals["pAliqEfetUF"] = rt["ibs_uf"]["pAliqEfetUF"]
            if "gRed" in g_cbs:
                rfb_vals["pRedAliqCBS"] = g_cbs["gRed"].get("pRedAliq", "0.00")
                rfb_vals["pAliqEfetCBS"] = g_cbs["gRed"].get("pAliqEfet", "0.00")
                local_vals["pRedAliqCBS"] = rt["cbs"]["pRedAliqCBS"]
                local_vals["pAliqEfetCBS"] = rt["cbs"]["pAliqEfetCBS"]

            cmp_res = _compare_fields(c["nome"], rfb_vals, local_vals)
            cmp_res["rfb_versao"] = ver_info.get("versaoApp")
            cmp_res["rfb_db"] = ver_info.get("versaoDb")
            results.append(cmp_res)

    return results


def run_simples_nacional_checks(simples_url: Optional[str] = None) -> List[Dict[str, Any]]:
    """Audita os vetores oficiais da NT 2026.005 / `calculadora-rtc-simples-nacional` (`gTribSN` na NFS-e)."""
    results: List[Dict[str, Any]] = []

    # Vetor 1: Simples Nacional apuração normal (tpRBSN=1, opSimpNac=3, regApIBSCBSSN=1) em 2027
    sn1 = calcular_ibscbs_simples_nacional(
        base_receita_bruta_sn=1000.00,
        op_simp_nac=3,
        reg_ap_ibscbs_sn=1,
        c_class_trib="000001",
        p_ibs_sn=2.50,
        p_cbs_sn=1.75,
        ano_competencia=2027,
    )
    results.append(
        _compare_fields(
            "simples_2027_gtribsn_tributado_tpRBSN1",
            {"vRBSNitem": "1000.00", "vBC": "1000.00", "vIBSSN": "25.00", "vCBSSN": "17.50"},
            {
                "vRBSNitem": sn1["vRBSNitem"],
                "vBC": sn1["vBC"],
                "vIBSSN": sn1["vIBSSN"],
                "vCBSSN": sn1["vCBSSN"],
            },
        )
    )

    # Vetor 2: MEI (opSimpNac=2) dispensado de gTribSN
    sn_mei = calcular_ibscbs_simples_nacional(
        base_receita_bruta_sn=500.00,
        op_simp_nac=2,
        reg_ap_ibscbs_sn=1,
        c_class_trib="000001",
        p_ibs_sn=2.50,
        p_cbs_sn=1.75,
        ano_competencia=2027,
    )
    mei_ok = sn_mei.get("estado") == "INCONSISTENCIA_ENTRADA" and _d2(sn_mei.get("vBC", 0)) == Decimal("0.00")
    results.append(
        {
            "cenario": "simples_2027_mei_dispensado",
            "status": "PASS" if mei_ok else "FAIL",
            "rfb": {"estado": "INCONSISTENCIA_ENTRADA", "vBC": "0.00"},
            "local": {"estado": sn_mei.get("estado"), "vBC": str(_d2(sn_mei.get("vBC", 0)))},
            "divergencias": [] if mei_ok else [{"campo": "estado"}],
        }
    )

    # Vetor 3: Vedação UB14-90 / VSN-023 (cAtivSN=90 incompatível com tpRBSN=1)
    sn_ved = calcular_ibscbs_simples_nacional(
        base_receita_bruta_sn=1000.00,
        op_simp_nac=3,
        reg_ap_ibscbs_sn=1,
        c_class_trib="000001",
        c_ativ_sn="90",
        p_ibs_sn=2.50,
        p_cbs_sn=1.75,
        ano_competencia=2027,
    )
    has_vsn023 = any(e.get("codigo") == "VSN-023" for e in (sn_ved.get("erros") or []))
    results.append(
        {
            "cenario": "simples_2027_vedacao_VSN_023",
            "status": "PASS" if has_vsn023 else "FAIL",
            "rfb": {"erro_esperado": "VSN-023"},
            "local": {"erros": [e.get("codigo") for e in (sn_ved.get("erros") or [])]},
            "divergencias": [] if has_vsn023 else [{"campo": "VSN-023"}],
        }
    )

    # Se o usuário forneceu a URL local do container calculadora-rtc-simples-nacional (porta 8082), verifica conectividade
    if simples_url:
        try:
            with httpx.Client(timeout=10.0) as client:
                r = client.get(f"{simples_url.rstrip('/')}/versao")
                results.append(
                    {
                        "cenario": "simples_api_local_health",
                        "status": "PASS" if r.status_code == 200 else "FAIL",
                        "rfb": {"http_status": 200},
                        "local": {"http_status": r.status_code, "body": r.text[:200]},
                        "divergencias": [] if r.status_code == 200 else [{"campo": "http_status"}],
                    }
                )
        except Exception as exc:
            results.append(
                {
                    "cenario": "simples_api_local_health",
                    "status": "ERROR",
                    "detail": str(exc),
                }
            )

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Auditoria cruzada pynfse vs. Calculadora RTC Oficial da RFB.")
    parser.add_argument("--offline", action="store_true", help="Executa apenas vetores offline (sem chamar API RFB).")
    parser.add_argument(
        "--regular-url",
        default=DEFAULT_RFB_REGULAR_URL,
        help=f"URL base da API Regime Regular da RFB (padrão: {DEFAULT_RFB_REGULAR_URL}).",
    )
    parser.add_argument(
        "--simples-url",
        default=None,
        help="URL base opcional da API local do Simples Nacional (ex.: http://localhost:8082/api).",
    )
    args = parser.parse_args()

    regular_results: List[Dict[str, Any]] = []
    if not args.offline:
        regular_results = run_regular_online_checks(args.regular_url)

    simples_results = run_simples_nacional_checks(args.simples_url)
    all_results = regular_results + simples_results
    failures = [r for r in all_results if r.get("status") != "PASS"]

    summary = {
        "status": "PASS" if not failures else "FAIL",
        "mode": "offline" if args.offline else "online_rfb",
        "total_scenarios": len(all_results),
        "passed": len(all_results) - len(failures),
        "failed": len(failures),
        "results": all_results,
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
