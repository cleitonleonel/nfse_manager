"""Gera o Manual do Usuário oficial do NFSe Manager Pro em PDF (`docs/assets/Manual-NFSe-Manager-Pro.pdf`)."""

from __future__ import annotations

from pathlib import Path
from fpdf import FPDF

ROOT = Path(__file__).resolve().parents[1]
OUT_PDF = ROOT / "docs" / "assets" / "Manual-NFSe-Manager-Pro.pdf"


def _safe(text: str) -> str:
    return (
        str(text or "")
        .replace("\u2014", "-")
        .replace("\u2013", "-")
        .replace("\u2022", "*")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2018", "'")
        .replace("\u2019", "'")
        .encode("latin-1", "replace")
        .decode("latin-1")
    )


class ManualPDF(FPDF):
    def header(self) -> None:
        if self.page_no() == 1:
            return
        self.set_font("Helvetica", "B", 9)
        self.set_text_color(100, 116, 139)
        self.cell(0, 8, _safe("NFSe Manager Pro v0.8.0 - Manual Oficial do Usuario"), align="L")
        self.cell(0, 8, _safe(f"Pagina {self.page_no()}"), align="R", new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(226, 232, 240)
        self.line(15, 19, 195, 19)
        self.ln(3)

    def section(self, num: str, title: str, bullets: list[str]) -> None:
        self.set_font("Helvetica", "B", 13)
        self.set_text_color(30, 64, 175)
        self.cell(0, 9, _safe(f"{num}. {title}"), new_x="LMARGIN", new_y="NEXT")
        self.set_font("Helvetica", "", 10)
        self.set_text_color(30, 41, 59)
        for b in bullets:
            self.multi_cell(0, 5.8, _safe(f"  * {b}"), new_x="LMARGIN", new_y="NEXT")
        self.ln(3)


def build_manual() -> Path:
    OUT_PDF.parent.mkdir(parents=True, exist_ok=True)
    pdf = ManualPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.set_margins(15, 15, 15)

    # Capa
    pdf.add_page()
    pdf.set_fill_color(15, 23, 42)
    pdf.rect(0, 0, 210, 78, style="F")
    pdf.set_y(20)
    pdf.set_font("Helvetica", "B", 24)
    pdf.set_text_color(255, 255, 255)
    pdf.cell(0, 12, _safe("NFSe Manager Pro"), align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 12)
    pdf.set_text_color(148, 163, 184)
    pdf.cell(0, 8, _safe("Manual Oficial do Usuario & Guia Reforma Tributaria (v0.8.0)"), align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(
        0,
        7,
        _safe("NFS-e Nacional (ADN v1.01/v1.02 + Portal MEI) | IBS/CBS | Tesouraria | MCP IA"),
        align="C",
        new_x="LMARGIN",
        new_y="NEXT",
    )

    pdf.set_y(88)
    pdf.section(
        "1",
        "Visao Geral & Modos de Uso",
        [
            "Multiplataforma: roda em Docker (Web + PostgreSQL 16) e como Aplicativo Desktop nativo Linux/Windows (Tauri).",
            "Multi-empresa e Multi-operador (RBAC): o Administrador define quais empresas cada operador pode acessar e audita sessoes ativas em Equipe > Acessos & Estacoes.",
            "Dashboard Executivo: alterna entre Emissao vs. Competencia, exibe Termometro de Limite MEI/Simples, Modo Privacidade (ocultar valores) e Serie Historica Multi-Ano (5 a 10 anos).",
        ],
    )
    pdf.section(
        "2",
        "Emissao para MEI sem Certificado Digital A1 (Portal Nacional)",
        [
            "No cadastro da empresa (Clientes), selecione Regime = MEI e informe o CNPJ + Senha do Portal Nacional (www.nfse.gov.br).",
            "Na tela Emissor ADN, preencha o tomador (com busca automatica via OpenCNPJ + BrasilAPI), servico e valor.",
            "O sistema transmite diretamente ao Portal Nacional, baixa automaticamente XML + DANFSe PDF, suporta reenvio da fila de contingencia e cancelamento real em producao.",
        ],
    )
    pdf.section(
        "3",
        "Emissao via ADN com Certificado A1 (.pfx) & Lote",
        [
            "Empresas do Simples Nacional, Lucro Presumido e Lucro Real utilizam Certificado Digital A1 criptografado em repouso (Fernet AES-128).",
            "Suporte a emissao individual, Emissao em Lote por Planilha (XLSX/CSV) e Lote Rapido por Cadastros Recorrentes com modelos salvos e reserva atomica de DPS.",
            "Sincronizacao do Cofre ADN (NSU) traz notas emitidas e recebidas automaticamente, com Pacote do Contador em 1 clique (ZIP completo + envio SMTP).",
        ],
    )
    pdf.section(
        "4",
        "Reforma Tributaria (LC 214/2025), Dual-Layout v1.01/v1.02 & Marco Marco/2027",
        [
            "Base oficial RFB V0074 integrada com seletor independente de vigencia da tabela IBS/CBS e versao de leiaute (v1.01 vs v1.02 NT 009 vs Auto 2027) em Sistema.",
            "Motor deterministico validado 100% contra a Calculadora Oficial RTC da Receita Federal (Regime Regular 2026/2027, reducoes 60%/70%, Locacao de Imoveis e Simples Nacional gTribSN).",
            "Auditoria pre-transmissao 2027 (Ato Conjunto RFB/CGIBS n. 7/2026): detecta automaticamente atividades do marco de 01/03/2027 (subitens LC 116 1.03, 1.05, 1.09, 16.01, plataformas digitais e bens imateriais) e alerta sobre tomadores com CNPJ Baixado/Inapto na RFB.",
        ],
    )
    pdf.section(
        "5",
        "Apuracao Assistida IBS/CBS & Simulador Split Payment (2026-2033+)",
        [
            "Na tela Notas Fiscais, expanda 'Apuracao Assistida IBS/CBS & Simulador Split Payment'.",
            "Cruza debitos de notas emitidas com creditos elegiveis das notas recebidas (auditando CST e destaque efetivo) para calcular o saldo estimado a recolher ou credor.",
            "Projeta o impacto de caixa do Split Payment Simplificado vs. Inteligente (com abatimento de creditos) em todos os marcos oficiais de 2026 ate 2033+.",
        ],
    )
    pdf.section(
        "6",
        "Tesouraria & Recebiveis (Pre-Conciliacao Split Payment)",
        [
            "Controle titulos a receber vinculados as NFS-e ou parcelamentos de ate 60 meses com entrada inicial, baixas totais ou parciais e adiantamentos de tomadores.",
            "Ao cancelar uma NFS-e com pagamento ja recebido, o titulo vai automaticamente para 'Pendencia de Cancelamento', permitindo converter o valor em adiantamento para proximas notas.",
            "Importe extratos bancarios OFX ou CSV para conciliacao automatica de creditos e baixa de titulos em 1 clique.",
        ],
    )
    pdf.section(
        "7",
        "IA Agentica via Servidor MCP & Seguranca LGPD",
        [
            "O servidor MCP nativo (mcp_server/server.py) expoe mais de 38 ferramentas deterministicas para agentes de IA (consulta de limites, calculos, apuracao IBS/CBS, tesouraria, checklist 2027 e fila de emissao).",
            "Trilha de Auditoria completa com exportacao anonimizada LGPD (CSV/JSON), bloqueio anti-IDOR em todas as rotas e controle de sessoes/estacoes conectadas com desconexao imediata.",
        ],
    )

    pdf.output(str(OUT_PDF))
    return OUT_PDF


if __name__ == "__main__":
    out = build_manual()
    print(f"Manual PDF gerado: {out} ({out.stat().st_size} bytes)")
