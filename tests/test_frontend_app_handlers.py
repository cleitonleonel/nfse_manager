"""Testes automatizados de integridade do Frontend SPA (`window.App` handlers e sintaxe JS).

Impede regressões como botões/onclicks chamando `App.metodoInexistente()` (ex.: `App.navigate` em vez de
`App.showPage`) ou erros de sintaxe ES6 em qualquer módulo `.js` antes de commit/release.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = ROOT_DIR / "frontend"
MAIN_JS = FRONTEND_DIR / "js" / "main.js"


def _extract_window_app_keys(main_js_text: str) -> set[str]:
    """Extrai todos os nomes de propriedades/métodos definidos no literal `window.App = { ... };`."""
    lines = main_js_text.splitlines()
    start_idx = next((i for i, ln in enumerate(lines) if re.match(r"^window\.App\s*=\s*\{", ln)), None)
    assert start_idx is not None, "Definição `window.App = {` não encontrada em frontend/js/main.js"
    end_idx = next((i for i in range(start_idx + 1, len(lines)) if re.match(r"^\};", lines[i])), None)
    assert end_idx is not None, "Fechamento `};` de `window.App` não encontrado em frontend/js/main.js"

    keys: set[str] = set()
    for raw_line in lines[start_idx + 1 : end_idx]:
        # Ignora linhas de corpo interno (indentação > 4 espaços) e comentários
        if not raw_line.startswith("    ") or raw_line.startswith("     "):
            continue
        code = re.sub(r"//.*$", "", raw_line).strip()
        if not code or code.startswith("/*") or code.startswith("*") or code.startswith("}"):
            continue

        # 1. Método shorthand: `async foo(...)` ou `foo(...)`
        m_method = re.match(r"^(?:async\s+)?(?:get\s+|set\s+)?([A-Za-z_$][A-Za-z0-9_$]*)\s*\(", code)
        if m_method:
            keys.add(m_method.group(1))
            continue

        # 2. Chave: valor (ex.: `chartPeriod: '12m',` ou `foo: bar,`)
        m_kv = re.match(r"^([A-Za-z_$][A-Za-z0-9_$]*)\s*:", code)
        if m_kv:
            keys.add(m_kv.group(1))
            continue

        # 3. Lista de shorthand exports na mesma linha: `foo, bar, baz,`
        for part in code.split(","):
            token = part.strip()
            if re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", token):
                keys.add(token)

    keys -= {"async", "function", "return", "const", "let", "var", "if", "else", "true", "false", "null"}
    return keys


def test_all_frontend_app_handlers_exist_on_window_app():
    """Garante que toda chamada `App.<metodo>()` em HTML e JS existe em `window.App` (main.js)."""
    main_text = MAIN_JS.read_text(encoding="utf-8")
    defined_keys = _extract_window_app_keys(main_text)
    assert "showPage" in defined_keys
    assert "init" in defined_keys

    call_pattern = re.compile(r"(?<![A-Za-z0-9_$.])(?:window\.)?App(?:\?\.)?\.([A-Za-z_$][A-Za-z0-9_$]*)(?:\?\.)?\s*\(")
    missing: list[str] = []

    files_to_scan: list[Path] = [FRONTEND_DIR / "index.html"]
    files_to_scan.extend(sorted((FRONTEND_DIR / "views").glob("*.html")))
    files_to_scan.extend(sorted((FRONTEND_DIR / "js").rglob("*.js")))

    for path in files_to_scan:
        rel = path.relative_to(ROOT_DIR).as_posix()
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("//") or stripped.startswith("*"):
                continue
            for match in call_pattern.finditer(line):
                method_name = match.group(1)
                if method_name not in defined_keys:
                    missing.append(f"{rel}:{lineno} -> App.{method_name}() não encontrado em window.App")

    assert not missing, "Handlers frontend quebrados detectados:\n" + "\n".join(missing)


def test_all_show_page_targets_have_views():
    """Garante que toda chamada `App.showPage('<pagina>')` aponta para uma view existente."""
    valid_views = {p.stem for p in (FRONTEND_DIR / "views").glob("*.html")}
    show_page_pattern = re.compile(r"(?:window\.)?App(?:\?\.)?\.showPage\(\s*['\"]([a-z0-9_-]+)['\"]\s*\)")
    invalid: list[str] = []

    files_to_scan: list[Path] = [FRONTEND_DIR / "index.html"]
    files_to_scan.extend(sorted((FRONTEND_DIR / "views").glob("*.html")))
    files_to_scan.extend(sorted((FRONTEND_DIR / "js").rglob("*.js")))

    for path in files_to_scan:
        rel = path.relative_to(ROOT_DIR).as_posix()
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            for match in show_page_pattern.finditer(line):
                page = match.group(1)
                if page not in valid_views:
                    invalid.append(f"{rel}:{lineno} -> showPage('{page}') sem frontend/views/{page}.html")

    assert not invalid, "Views inexistentes referenciadas em App.showPage():\n" + "\n".join(invalid)


def test_all_frontend_js_modules_pass_node_syntax_check():
    """Valida sintaxe ES6+ com `node --check` em todos os arquivos JS do frontend."""
    node_bin = shutil.which("node")
    if not node_bin:
        return
    js_files = sorted((FRONTEND_DIR / "js").rglob("*.js"))
    assert js_files, "Nenhum arquivo JS encontrado em frontend/js/"
    errors: list[str] = []
    for fp in js_files:
        proc = subprocess.run([node_bin, "--check", str(fp)], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            errors.append(f"{fp.relative_to(ROOT_DIR)}: {proc.stderr.strip()}")
    assert not errors, "Erros de sintaxe JS detectados:\n" + "\n".join(errors)
