#!/usr/bin/env python3
"""Radar Normativo de Notas Técnicas (NTs) da NFS-e Nacional e Reforma Tributária (IBS/CBS).

Busca automaticamente novidades oficiais no portal da NFS-e Nacional (`gov.br/nfse`),
na API da Calculadora RTC da Receita Federal (`piloto-cbs.tributos.gov.br`) e nos
repositórios oficiais da RFB no GitHub, cruza os sinais normativos com os arquivos
do `emissor_nfse` (`pynfse`) e do `nfse_manager`, detecta o que é novo desde a última
execução e gera um **Prompt Pronto para IA** com plano de ação e arquivos impactados.

Uso:
    poetry run python scripts/nt_radar.py
    poetry run python scripts/nt_radar.py --limit 10 --prompt-out /tmp/nt_prompt.md
    poetry run python scripts/nt_radar.py --url https://www.gov.br/nfse/pt-br/noticias/...
    poetry run python scripts/nt_radar.py --json
"""

from __future__ import annotations

import argparse
import datetime
import json
from pathlib import Path
import re
import sys
from typing import Any, Dict, List
from urllib.parse import urljoin

from bs4 import BeautifulSoup
import httpx

from pynfse.adn.catalog_service import obter_metadados_catalogos

GOV_NFSE_NEWS_URL = "https://www.gov.br/nfse/pt-br/noticias"
RFB_RTC_VERSION_URL = "https://piloto-cbs.tributos.gov.br/servico/calculadora-consumo/api/calculadora/dados-abertos/versao"
RFB_REPOS = [
    "ReceitaFederal/calculadora-rtc-regime-regular",
    "ReceitaFederal/calculadora-rtc-simples-nacional",
]
DEFAULT_STATE_PATH = Path(".cache/nt_radar_state.json")
DEFAULT_PROMPT_PATH = Path("/tmp/nt_radar_prompt.md")

# Mapa de sinais normativos -> impacto real no ecossistema (emissor_nfse + nfse_manager)
IMPACT_RULES: List[Dict[str, Any]] = [
    {
        "id": "layout_xsd_v102",
        "titulo": "Mudança de Layout / XSD (v1.02 / NT 009)",
        "patterns": [r"\b1\.02\b", r"\bnt\s*0*09\b", r"\bnota t[eé]cnica\s*0*09\b", r"\bxsd\b", r"\bleiaute\b"],
        "arquivos": [
            "emissor_nfse/pynfse/adn/schemas_xsd/",
            "emissor_nfse/pynfse/adn/dps_builder.py",
            "emissor_nfse/pynfse/adn/xsd_validator.py",
            "emissor_nfse/pynfse/adn/adn_client.py",
        ],
        "sugestao": "Baixar novos XSDs oficiais, atualizar `dps_builder.py` mantendo convivência v1.01/v1.02 e validar contra `XsdValidator`.",
    },
    {
        "id": "ajuste_bc_e_versao_calc",
        "titulo": "Ajuste de Base de Cálculo (vAjusteBC) / Versão Calculadora (verCalcIBSCBS)",
        "patterns": [r"vajustebc", r"vercalcibscbs", r"base de c[aá]lculo", r"gibscbsajuste", r"dedu[cç][aã]o"],
        "arquivos": [
            "emissor_nfse/pynfse/adn/tax_calculator.py",
            "emissor_nfse/pynfse/adn/dps_builder.py",
            "nfse_manager/scripts/audit_rtc_cross_check.py",
        ],
        "sugestao": "Revisar fórmulas E1530 / `vAjusteBC`, adicionar `verCalcIBSCBS` e rodar `scripts/audit_rtc_cross_check.py`.",
    },
    {
        "id": "cnpj_chave_alfanumericos",
        "titulo": "CNPJ Alfanumérico e Chave de Acesso com Letras",
        "patterns": [r"alfanum[eé]ric", r"chave de acesso", r"s[eé]rie da dps", r"14 posi[cç][oõ]es"],
        "arquivos": [
            "emissor_nfse/pynfse/utils.py",
            "emissor_nfse/pynfse/adn/adn_client.py",
            "nfse_manager/backend/app/services/adn_service.py",
            "nfse_manager/frontend/js/pages/emission.js",
        ],
        "sugestao": "Garantir uso de `clean_alnum` e regex `[0-9A-Za-z]{50}` / `[0-9A-Za-z]{14}` em toda a cadeia.",
    },
    {
        "id": "simples_nacional_gtribsn",
        "titulo": "Simples Nacional / MEI / gTribSN (Release 4)",
        "patterns": [r"simples nacional", r"gtribsn", r"rbsn", r"mei", r"release\s*4", r"sublimite"],
        "arquivos": [
            "emissor_nfse/pynfse/adn/tax_calculator.py",
            "emissor_nfse/pynfse/portal_emitter.py",
            "nfse_manager/backend/app/services/adn_service.py",
            "nfse_manager/frontend/js/pages/emission.js",
        ],
        "sugestao": "Revisar `calcular_ibscbs_simples_nacional`, serialização `gTribSN` e fluxos do Portal Nacional MEI.",
    },
    {
        "id": "catalogos_ibs_cbs",
        "titulo": "Catálogos Oficiais (cClassTrib / cIndOp / NBS / Anexo VIII)",
        "patterns": [r"cclasstrib", r"cindop", r"\bnbs\b", r"anexo\s*viii", r"tabela", r"vig[eê]ncia", r"cst"],
        "arquivos": [
            "emissor_nfse/pynfse/adn/catalog_updater.py",
            "emissor_nfse/pynfse/adn/catalog_service.py",
            "emissor_nfse/pynfse/adn/catalogs/",
            "nfse_manager/backend/app/api/routers/catalogs.py",
        ],
        "sugestao": "Atualizar catálogos oficiais via `atualizar_catalogos_oficiais()`, commitar no `emissor_nfse` e sincronizar `poetry.lock`.",
    },
    {
        "id": "eventos_e_cancelamento",
        "titulo": "Eventos Fiscais (Cancelamento / Substituição / Rejeições)",
        "patterns": [r"evento", r"cancelamento", r"substitui[cç][aã]o", r"e101101", r"e105102", r"rejei[cç][aã]o"],
        "arquivos": [
            "emissor_nfse/pynfse/adn/evento_builder.py",
            "emissor_nfse/pynfse/portal_emitter.py",
            "nfse_manager/backend/app/services/adn_service.py",
        ],
        "sugestao": "Validar regras de eventos no ADN e no fluxo web (`ModalCancelamento` / `CancelarNFSe`).",
    },
    {
        "id": "prazos_cronograma",
        "titulo": "Prazos, Cronograma e Obrigatoriedade",
        "patterns": [r"cronograma", r"obrigatoriedade", r"produ[cç][aã]o", r"homologa[cç][aã]o", r"ato conjunto", r"prazo"],
        "arquivos": [
            "nfse_manager/docs/reforma-tributaria-adn.md",
            "nfse_manager/.agents/skills/nfse-normas-e-reforma/SKILL.md",
        ],
        "sugestao": "Atualizar datas de vigência nas regras normativas e na documentação do projeto.",
    },
]


def _load_state(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {"seen_urls": [], "last_rfb_db": None, "last_run_at": None}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"seen_urls": [], "last_rfb_db": None, "last_run_at": None}


def _save_state(path: Path, state: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")


def analyze_text_impacts(text: str) -> List[Dict[str, Any]]:
    """Detecta sinais normativos no texto e mapeia os arquivos impactados."""
    low = (text or "").lower()
    hits: List[Dict[str, Any]] = []
    for rule in IMPACT_RULES:
        matched = [p for p in rule["patterns"] if re.search(p, low)]
        if matched:
            hits.append(
                {
                    "id": rule["id"],
                    "titulo": rule["titulo"],
                    "arquivos": rule["arquivos"],
                    "sugestao": rule["sugestao"],
                }
            )
    return hits


def fetch_gov_nfse_news(client: httpx.Client, limit: int = 10) -> List[Dict[str, Any]]:
    """Coleta as notícias/NTs mais recentes do portal oficial `gov.br/nfse/pt-br/noticias`."""
    resp = client.get(GOV_NFSE_NEWS_URL, follow_redirects=True)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    items: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for a in soup.select('a[href*="/nfse/pt-br/noticias/"]'):
        title = " ".join(a.get_text(" ", strip=True).split())
        href = urljoin(GOV_NFSE_NEWS_URL, str(a.get("href") or ""))
        if not title or len(title) < 15 or href in seen or href.rstrip("/") == GOV_NFSE_NEWS_URL:
            continue
        seen.add(href)
        items.append({"titulo": title, "url": href})
        if len(items) >= limit:
            break
    return items


def fetch_article_excerpt(client: httpx.Client, url: str, max_chars: int = 3000) -> str:
    """Extrai o texto principal de uma página de notícia/NT no `gov.br/nfse`."""
    try:
        resp = client.get(url, follow_redirects=True)
        if resp.status_code != 200:
            return ""
        soup = BeautifulSoup(resp.text, "html.parser")
        main = soup.select_one("#content-core, article, main") or soup.body
        if not main:
            return ""
        text = "\n".join(
            line.strip()
            for line in main.get_text("\n", strip=True).splitlines()
            if len(line.strip()) > 20
        )
        return text[:max_chars]
    except Exception:
        return ""


def fetch_rfb_rtc_status(client: httpx.Client) -> Dict[str, Any]:
    """Consulta a versão online da Calculadora RTC oficial da RFB e compara com os catálogos locais."""
    local_meta = obter_metadados_catalogos()
    local_versao = str(local_meta.get("versao") or local_meta.get("versao_db") or "desconhecida")
    remote: Dict[str, Any] = {}
    try:
        r = client.get(RFB_RTC_VERSION_URL)
        if r.status_code == 200:
            remote = r.json()
    except Exception as exc:
        remote = {"erro": str(exc)}

    remote_db = str(remote.get("versaoDb") or "")
    drift = bool(remote_db and remote_db.upper() not in local_versao.upper())
    return {
        "local_catalogs": {
            "versao": local_versao,
            "atualizado_em": local_meta.get("atualizado_em") or local_meta.get("data_geracao"),
        },
        "rfb_online": remote,
        "catalog_drift_detected": drift,
    }


def fetch_rfb_github_latest(client: httpx.Client) -> List[Dict[str, Any]]:
    """Consulta o último commit na branch padrão dos repositórios oficiais da calculadora RTC da RFB."""
    out: List[Dict[str, Any]] = []
    for repo in RFB_REPOS:
        try:
            r = client.get(f"https://api.github.com/repos/{repo}/commits", params={"per_page": 1})
            if r.status_code == 200 and isinstance(r.json(), list) and r.json():
                c = r.json()[0]
                commit = c.get("commit") or {}
                out.append(
                    {
                        "repo": repo,
                        "sha": str(c.get("sha") or "")[:7],
                        "data": (commit.get("author") or {}).get("date"),
                        "mensagem": str(commit.get("message") or "").splitlines()[0],
                    }
                )
        except Exception as exc:
            out.append({"repo": repo, "erro": str(exc)})
    return out


def build_ai_prompt(report: Dict[str, Any]) -> str:
    """Gera um prompt Markdown estruturado e pronto para colar no agente de IA."""
    lines: List[str] = [
        "# Prompt Pronto para IA — Análise e Adequação Normativa NFS-e",
        "",
        f"> Gerado automaticamente por `scripts/nt_radar.py` em {report['generated_at']}.",
        "",
        "Ative a skill `.agents/skills/nfse-contabilidade-equipe/SKILL.md` e analise as novidades oficiais abaixo "
        "para propor (e implementar, após minha aprovação) as atualizações necessárias no `emissor_nfse` (`pynfse`) "
        "e no `nfse_manager`.",
        "",
        "## 1. Status da Base Oficial RFB (Calculadora RTC)",
        f"- **Catálogo local (`pynfse`):** `{report['rfb_status']['local_catalogs']['versao']}`",
        f"- **RFB online (`piloto-cbs.tributos.gov.br`):** `{report['rfb_status']['rfb_online'].get('versaoApp', '?')}` "
        f"/ DB `{report['rfb_status']['rfb_online'].get('versaoDb', '?')}` "
        f"({report['rfb_status']['rfb_online'].get('dataVersaoDb', '?')})",
        f"- **Drift de catálogo detectado:** `{'SIM — atualizar catálogos!' if report['rfb_status']['catalog_drift_detected'] else 'NÃO (sincronizado)'}`",
        "",
        "## 2. Notas Técnicas e Notícias Oficiais Analisadas",
    ]
    for item in report["news"]:
        badge = " **[NOVA]**" if item.get("is_new") else ""
        lines.append(f"- {item['titulo']}{badge} — {item['url']}")
        if item.get("excerpt"):
            snippet = item["excerpt"].replace("\n", " ")[:450]
            lines.append(f"  - *Resumo:* {snippet}...")

    lines.extend(["", "## 3. Últimos Commits nos Repositórios Oficiais da RFB"])
    for gh in report["rfb_github"]:
        if "erro" in gh:
            lines.append(f"- `{gh['repo']}`: erro ao consultar ({gh['erro']})")
        else:
            lines.append(f"- `{gh['repo']}` @ `{gh['sha']}` ({gh['data']}): {gh['mensagem']}")

    lines.extend(["", "## 4. Mapa de Impacto Detectado no Nosso Código"])
    if not report["impacts"]:
        lines.append("- Nenhum impacto estrutural novo detectado nos textos analisados.")
    else:
        for imp in report["impacts"]:
            lines.append(f"### {imp['titulo']}")
            lines.append(f"- **Sugestão:** {imp['sugestao']}")
            lines.append("- **Arquivos prováveis:** " + ", ".join(f"`{a}`" for a in imp["arquivos"]))

    lines.extend(
        [
            "",
            "## 5. Checklist Obrigatório para a IA",
            "1. Identificar exatamente o que já está coberto no `emissor_nfse` e `nfse_manager` vs. o que precisa ser alterado.",
            "2. Separar o que é urgente/quebra em produção do que entra em convivência.",
            "3. Após implementar, validar com:",
            "   - `poetry run python .agents/skills/nfse-matematica-tributaria/scripts/audit_tax_math.py`",
            "   - `poetry run python scripts/audit_rtc_cross_check.py`",
            "   - `pytest` em SQLite limpo + PostgreSQL 16 + `ruff` + `mkdocs build --strict`.",
        ]
    )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Radar Normativo de NTs da NFS-e Nacional e Reforma Tributária.")
    parser.add_argument("--limit", type=int, default=6, help="Quantidade de notícias recentes do gov.br/nfse (padrão: 6).")
    parser.add_argument("--url", action="append", default=[], help="URL específica de notícia/NT para analisar em profundidade.")
    parser.add_argument("--file", default=None, help="Arquivo local (.txt/.md) de uma NT para analisar.")
    parser.add_argument("--state-file", default=str(DEFAULT_STATE_PATH), help="Arquivo de estado para detectar novidades.")
    parser.add_argument("--prompt-out", default=str(DEFAULT_PROMPT_PATH), help="Caminho do Prompt Pronto para IA (.md).")
    parser.add_argument("--no-save-state", action="store_true", help="Não atualiza o arquivo de estado.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Imprime saída completa em JSON.")
    args = parser.parse_args()

    state_path = Path(args.state_file)
    state = _load_state(state_path)
    seen_urls = set(state.get("seen_urls") or [])

    news_items: List[Dict[str, Any]] = []
    corpus_parts: List[str] = []

    with httpx.Client(timeout=20.0, headers={"User-Agent": "NFSeManager-NT-Radar/1.0"}) as client:
        rfb_status = fetch_rfb_rtc_status(client)
        rfb_github = fetch_rfb_github_latest(client)

        if args.url:
            for u in args.url:
                excerpt = fetch_article_excerpt(client, u)
                news_items.append({"titulo": u.rstrip("/").split("/")[-1], "url": u, "is_new": u not in seen_urls, "excerpt": excerpt})
                corpus_parts.append(excerpt)
        else:
            fetched = fetch_gov_nfse_news(client, limit=max(1, args.limit))
            for idx, it in enumerate(fetched):
                is_new = it["url"] not in seen_urls
                # Extrai corpo completo das 3 mais recentes ou de qualquer notícia nova relevante de NT
                excerpt = ""
                if idx < 3 or (is_new and re.search(r"nota t[eé]cnica|nt\s*0*\d+|ibs|cbs|reforma|release", it["titulo"], re.I)):
                    excerpt = fetch_article_excerpt(client, it["url"], max_chars=2500)
                news_items.append({**it, "is_new": is_new, "excerpt": excerpt})
                corpus_parts.append(f"{it['titulo']}\n{excerpt}")

    if args.file:
        p = Path(args.file)
        if p.is_file():
            txt = p.read_text(encoding="utf-8", errors="ignore")
            corpus_parts.append(txt)
            news_items.insert(0, {"titulo": f"Arquivo local: {p.name}", "url": str(p), "is_new": True, "excerpt": txt[:2000]})

    impacts = analyze_text_impacts("\n\n".join(corpus_parts))

    report: Dict[str, Any] = {
        "generated_at": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        "rfb_status": rfb_status,
        "rfb_github": rfb_github,
        "news": news_items,
        "new_items_count": sum(1 for n in news_items if n.get("is_new")),
        "impacts": impacts,
    }

    prompt_md = build_ai_prompt(report)
    prompt_path = Path(args.prompt_out)
    prompt_path.parent.mkdir(parents=True, exist_ok=True)
    prompt_path.write_text(prompt_md, encoding="utf-8")
    report["prompt_file"] = str(prompt_path)

    if not args.no_save_state:
        updated_seen = list(seen_urls.union({n["url"] for n in news_items if n.get("url")}))
        _save_state(
            state_path,
            {
                "seen_urls": updated_seen[-200:],
                "last_rfb_db": rfb_status["rfb_online"].get("versaoDb"),
                "last_run_at": report["generated_at"],
            },
        )

    if args.as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print("=== RADAR NORMATIVO NFS-e NACIONAL & REFORMA TRIBUTÁRIA ===")
        rfb_on = rfb_status["rfb_online"]
        print(
            f"RFB Calculadora RTC: {rfb_on.get('versaoApp', '?')} | DB {rfb_on.get('versaoDb', '?')} "
            f"(Local: {rfb_status['local_catalogs']['versao']}) | Drift: "
            f"{'SIM' if rfb_status['catalog_drift_detected'] else 'NÃO'}"
        )
        print(f"Notícias/NTs analisadas: {len(news_items)} ({report['new_items_count']} nova(s))")
        for n in news_items:
            tag = "[NOVA]" if n.get("is_new") else "[OK]  "
            print(f"  {tag} {n['titulo']}")
        print(f"\nImpactos mapeados no código ({len(impacts)}):")
        for imp in impacts:
            print(f"  - {imp['titulo']}")
            print(f"    Sugestão: {imp['sugestao']}")
            print(f"    Arquivos: {', '.join(imp['arquivos'])}")
        print(f"\nPrompt pronto para IA salvo em: {prompt_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
