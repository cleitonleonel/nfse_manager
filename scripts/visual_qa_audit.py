#!/usr/bin/env python3
"""Auditoria Visual & Responsiva Automatizada (NFSe Design Studio).

Sobe uma instância temporária isolada do NFSe Manager Pro em SQLite (/tmp),
popula dados realistas de demonstração e usa Google Chrome Headless via CDP
(apenas stdlib Python) para auditar todas as 7 páginas em:
  - Desktop (1440x900)
  - Tablet  (768x1024)
  - Mobile  (390x844)
nos temas Dark e Light.

Verifica automaticamente:
  1. Zero overflow horizontal (root e .content);
  2. Zero erros de JavaScript / exceções não tratadas;
  3. Conversão efetiva de tabelas em cards no mobile (<=768px);
  4. Contagem de CTAs primários (.btn-primary) visíveis por tela;
  5. Geração de screenshots reais para inspeção visual.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

PAGES = ["dashboard", "clients", "invoices", "emission", "users", "help", "about"]
VIEWPORTS = {
    "desktop": (1440, 900),
    "tablet": (768, 1024),
    "mobile": (390, 844),
}


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def find_chrome_binary() -> str:
    for candidate in (
        "google-chrome",
        "google-chrome-stable",
        "chromium",
        "chromium-browser",
    ):
        found = shutil.which(candidate)
        if found:
            return found
    raise RuntimeError("Nenhum binário Chrome/Chromium encontrado no PATH.")


class SimpleCDPClient:
    """Cliente WebSocket RFC 6455 mínimo em stdlib para Chrome DevTools Protocol."""

    def __init__(self, ws_url: str, timeout: float = 15.0) -> None:
        if not ws_url.startswith("ws://"):
            raise ValueError(f"URL WebSocket inválida: {ws_url}")
        rest = ws_url[5:]
        host_port, _, path = rest.partition("/")
        host, _, port_str = host_port.partition(":")
        port = int(port_str or "80")
        path = "/" + path

        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        self._buf = bytearray()
        self._msg_id = 0
        self.exceptions: list[str] = []
        self.console_errors: list[str] = []

        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))

        header_data = bytearray()
        while b"\r\n\r\n" not in header_data:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("Handshake WebSocket encerrado inesperadamente.")
            header_data.extend(chunk)
        idx = header_data.index(b"\r\n\r\n") + 4
        headers = header_data[:idx].decode("latin1")
        if "101" not in headers.splitlines()[0]:
            raise ConnectionError(f"Falha no handshake CDP: {headers.splitlines()[0]}")
        expected_accept = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
        ).decode("ascii")
        if expected_accept not in headers:
            raise ConnectionError("Sec-WebSocket-Accept inválido no handshake CDP.")
        self._buf.extend(header_data[idx:])

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass

    def _read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("Conexão CDP fechada.")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _send_text(self, text: str) -> None:
        payload = text.encode("utf-8")
        mask_key = os.urandom(4)
        length = len(payload)
        header = bytearray([0x81])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask_key)
        masked = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _recv_frame(self) -> tuple[int, bytes]:
        b1, b2 = self._read_exact(2)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        length = b2 & 0x7F
        if length == 126:
            (length,) = struct.unpack("!H", self._read_exact(2))
        elif length == 127:
            (length,) = struct.unpack("!Q", self._read_exact(8))
        mask = self._read_exact(4) if masked else None
        payload = self._read_exact(length)
        if mask:
            payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        return opcode, payload

    def _recv_message(self) -> dict[str, Any]:
        chunks = bytearray()
        while True:
            opcode, payload = self._recv_frame()
            if opcode == 0x8:
                raise ConnectionError("Frame CLOSE recebido do Chrome.")
            if opcode == 0x9:
                # Ping -> Pong
                self.sock.sendall(bytes([0x8A, 0x80]) + os.urandom(4))
                continue
            if opcode == 0xA:
                continue
            chunks.extend(payload)
            if opcode in (0x1, 0x2):
                try:
                    return json.loads(chunks.decode("utf-8"))
                except json.JSONDecodeError:
                    continue

    def _handle_event(self, msg: dict[str, Any]) -> None:
        method = msg.get("method", "")
        params = msg.get("params", {})
        if method == "Runtime.exceptionThrown":
            details = params.get("exceptionDetails", {})
            desc = (
                details.get("exception", {}).get("description")
                or details.get("text")
                or "Exceção JS desconhecida"
            )
            self.exceptions.append(str(desc))
        elif method == "Runtime.consoleAPICalled" and params.get("type") == "error":
            args = params.get("args", [])
            text = " ".join(str(a.get("value") or a.get("description") or "") for a in args)
            if text.strip():
                self.console_errors.append(text.strip())

    def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._msg_id += 1
        req_id = self._msg_id
        self._send_text(json.dumps({"id": req_id, "method": method, "params": params or {}}))
        while True:
            msg = self._recv_message()
            if "id" in msg and msg["id"] == req_id:
                if "error" in msg:
                    raise RuntimeError(f"Erro CDP {method}: {msg['error']}")
                return msg.get("result", {})
            self._handle_event(msg)

    def evaluate(self, expression: str, await_promise: bool = True) -> Any:
        res = self.send(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": await_promise,
            },
        )
        if "exceptionDetails" in res:
            desc = res["exceptionDetails"].get("text", "Erro na expressão JS")
            self.exceptions.append(desc)
            return None
        return res.get("result", {}).get("value")


def seed_demo_database(db_url: str, data_dir: Path) -> tuple[str, dict[str, Any]]:
    """Cria schema + dados realistas em SQLite temporário e retorna (token, user_dict)."""
    os.environ["DATABASE_URL"] = db_url
    os.environ["NFSE_DATA_DIR"] = str(data_dir)
    os.environ["NFSE_JWT_SECRET"] = "visual_qa_ephemeral_jwt_secret_key_2026_nfse_manager_pro_998877"
    os.environ["NFSE_ENCRYPTION_KEY"] = "visual_qa_ephemeral_enc_key_2026_nfse_manager_pro_99887766"

    from app.core.security import create_access_token, hash_password
    from app.database import Base, SessionLocal, engine
    from app.models import (
        AuditLog,
        BatchImport,
        BatchImportItem,
        Client,
        Customer,
        Invoice,
        ServiceItem,
        User,
    )

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        admin = User(
            username="qa_admin",
            email="qa@nfsemanager.local",
            full_name="Administrador QA",
            password_hash=hash_password("QaDesign#2026"),
            role="admin",
            is_active=1,
        )
        oper = User(
            username="ana.fiscal",
            email="ana@escritorio.com.br",
            full_name="Ana Carolina Fiscal",
            password_hash=hash_password("QaDesign#2026"),
            role="operador",
            is_active=1,
        )
        db.add_all([admin, oper])
        db.flush()

        c1 = Client(
            cnpj="12.345.678/0001-90",
            razao_social="Alpha Tecnologia e Consultoria LTDA",
            description="Matriz — Simples Nacional Anexo III",
            serie_dps_padrao="900",
            ultimo_numero_dps=42,
            cert_valid_until=datetime.now(timezone.utc) + timedelta(days=185),
            smtp_host="smtp.office365.com",
            smtp_port=587,
            smtp_user="fiscal@alpha.com.br",
            smtp_tls=1,
        )
        c2 = Client(
            cnpj="98.765.432/0001-10",
            razao_social="Beta Imóveis e Locação S/A",
            description="Lucro Presumido — Locação e Administração",
            serie_dps_padrao="900",
            ultimo_numero_dps=15,
            cert_valid_until=datetime.now(timezone.utc) + timedelta(days=18),
        )
        db.add_all([c1, c2])
        db.flush()

        now = datetime.now(timezone.utc)
        invoices = [
            Invoice(
                client_id=c1.id,
                numero="202600041",
                chave="NFSe3550308221234567800019000000000004126041234567",
                tipo="emitidas",
                ambiente="producao",
                status="autorizada",
                valor=4850.00,
                data_emissao=now - timedelta(days=2),
                tomador_nome="Horizonte Indústria Metalúrgica LTDA",
                tomador_documento="11222333000181",
                tomador_email="financeiro@horizonte.com.br",
                created_by_user_id=admin.id,
                created_by_username=admin.username,
            ),
            Invoice(
                client_id=c1.id,
                numero="202600042",
                chave="NFSe3550308221234567800019000000000004226041234568",
                tipo="emitidas",
                ambiente="homologacao",
                status="autorizada",
                valor=1950.50,
                data_emissao=now - timedelta(days=1),
                tomador_nome="Clínica Vida Saudável ME",
                tomador_documento="22333444000172",
                tomador_email="contas@vidasaudavel.com.br",
                created_by_user_id=oper.id,
                created_by_username=oper.username,
            ),
            Invoice(
                client_id=c2.id,
                numero="202600015",
                chave="NFSe3550308229876543200011000000000001526049876543",
                tipo="emitidas",
                ambiente="producao",
                status="cancelada",
                valor=3200.00,
                data_emissao=now - timedelta(days=5),
                tomador_nome="Supermercado Bom Preço S/A",
                tomador_documento="33444555000163",
                created_by_user_id=admin.id,
                created_by_username=admin.username,
            ),
            Invoice(
                client_id=c1.id,
                numero="88412",
                chave="NFSe3550308225566677700012000000000884122604556677",
                tipo="recebidas",
                ambiente="producao",
                status="gerada",
                valor=780.00,
                data_emissao=now - timedelta(days=3),
                tomador_nome="DataCloud Infraestrutura LTDA",
                tomador_documento="44555666000154",
                created_by_user_id=admin.id,
                created_by_username=admin.username,
            ),
        ]
        db.add_all(invoices)

        customers = [
            Customer(
                client_id=c1.id,
                documento="11222333000181",
                razao_social="Horizonte Indústria Metalúrgica LTDA",
                email="financeiro@horizonte.com.br",
                grupo="Mensalistas",
                uf="SP",
                codigo_municipio="3550308",
            ),
            Customer(
                client_id=c1.id,
                documento="22333444000172",
                razao_social="Clínica Vida Saudável ME",
                email="contas@vidasaudavel.com.br",
                grupo="Saúde",
                uf="SP",
                codigo_municipio="3509502",
            ),
            Customer(
                client_id=c1.id,
                documento="33444555000163",
                razao_social="Supermercado Bom Preço S/A",
                email="fiscal@bompreco.com.br",
                grupo="Mensalistas",
                uf="PR",
                codigo_municipio="4106902",
            ),
        ]
        db.add_all(customers)

        services = [
            ServiceItem(
                client_id=c1.id,
                titulo="Consultoria Mensal de TI",
                c_trib_nac="010701",
                c_nbs="115021000",
                c_class_trib="000001",
                descricao="Suporte técnico, monitoramento de servidores e consultoria mensal.",
                valor_unitario=2500.00,
                aliquota_iss=2.0,
            ),
            ServiceItem(
                client_id=c1.id,
                titulo="Desenvolvimento Sob Demanda",
                c_trib_nac="010101",
                c_nbs="115011000",
                c_class_trib="000001",
                descricao="Desenvolvimento de módulos web e integrações API.",
                valor_unitario=4800.00,
                aliquota_iss=3.0,
            ),
        ]
        db.add_all(services)

        batch = BatchImport(
            client_id=c1.id,
            filename="mensalistas_abril_2026.xlsx",
            file_hash="qa_hash_001",
            ambiente="homologacao",
            status="READY",
            total_items=2,
            valid_items=2,
            invalid_items=0,
            created_by=admin.username,
        )
        db.add(batch)
        db.flush()

        db.add_all(
            [
                BatchImportItem(
                    batch_id=batch.id,
                    row_number=2,
                    status="VALID",
                    raw_data_json=json.dumps(
                        {
                            "tomador_nome": "Horizonte Indústria Metalúrgica LTDA",
                            "tomador_documento": "11222333000181",
                            "valor_servicos": 2500.00,
                            "competencia": now.strftime("%Y-%m-%d"),
                        }
                    ),
                    payload_json=json.dumps(
                        {
                            "tomador_nome": "Horizonte Indústria Metalúrgica LTDA",
                            "tomador_documento": "11222333000181",
                            "valor_servicos": 2500.00,
                            "competencia": now.strftime("%Y-%m-%d"),
                        }
                    ),
                ),
                BatchImportItem(
                    batch_id=batch.id,
                    row_number=3,
                    status="VALID",
                    raw_data_json=json.dumps(
                        {
                            "tomador_nome": "Clínica Vida Saudável ME",
                            "tomador_documento": "22333444000172",
                            "valor_servicos": 1950.00,
                            "competencia": now.strftime("%Y-%m-%d"),
                        }
                    ),
                    payload_json=json.dumps(
                        {
                            "tomador_nome": "Clínica Vida Saudável ME",
                            "tomador_documento": "22333444000172",
                            "valor_servicos": 1950.00,
                            "competencia": now.strftime("%Y-%m-%d"),
                        }
                    ),
                ),
            ]
        )

        db.add_all(
            [
                AuditLog(
                    actor_user_id=admin.id,
                    actor_username=admin.username,
                    actor_role=admin.role,
                    action="auth.login",
                    entity_type="user",
                    entity_id=str(admin.id),
                    ip_address="127.0.0.1",
                    summary="Sessão inicial de auditoria visual",
                    status="success",
                ),
                AuditLog(
                    actor_user_id=oper.id,
                    actor_username=oper.username,
                    actor_role=oper.role,
                    client_id=c1.id,
                    action="adn.emitir_dps",
                    entity_type="invoice",
                    entity_id="202600042",
                    ip_address="127.0.0.1",
                    summary="Emissão em homologação validada",
                    status="success",
                ),
            ]
        )
        db.commit()

        token = create_access_token(
            {"sub": str(admin.id), "username": admin.username, "role": admin.role}
        )
        user_payload = {
            "id": admin.id,
            "username": admin.username,
            "email": admin.email,
            "full_name": admin.full_name,
            "role": admin.role,
        }
        return token, user_payload
    finally:
        db.close()


def start_temp_server(port: int) -> tuple[Any, threading.Thread]:
    import uvicorn
    from app.main import app

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.time() + 15.0
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as resp:
                if resp.status == 200:
                    return server, thread
        except Exception:
            time.sleep(0.15)
    raise RuntimeError("Servidor temporário não respondeu em /api/health.")


def wait_for_cdp_target(cdp_port: int, timeout: float = 15.0) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/list", timeout=1.5) as resp:
                targets = json.loads(resp.read().decode("utf-8"))
                for t in targets:
                    if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                        return str(t["webSocketDebuggerUrl"])
        except Exception:
            time.sleep(0.15)
    raise RuntimeError("Chrome Headless CDP não disponibilizou target de página.")


AUDIT_JS = """
(() => {
    const docEl = document.documentElement;
    const content = document.getElementById('app-content');
    const rootOverflow = Math.max(0, Math.round(docEl.scrollWidth - docEl.clientWidth));
    const contentOverflow = content ? Math.max(0, Math.round(content.scrollWidth - content.clientWidth)) : 0;

    const activePage = document.querySelector('.page-content.active') || document.querySelector('.page-content');
    const isVisible = (el) => {
        if (!el) return false;
        const style = window.getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) return false;
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
    };

    const primaryBtns = activePage
        ? Array.from(activePage.querySelectorAll('.btn-primary')).filter(isVisible).map(b => (b.innerText || '').trim())
        : [];

    const tables = activePage ? Array.from(activePage.querySelectorAll('table.tbl')).filter(isVisible) : [];
    const tableChecks = tables.map((tbl) => {
        const container = tbl.closest('.tbl-container');
        const firstRow = tbl.querySelector('tbody tr');
        const rowDisplay = firstRow ? window.getComputedStyle(firstRow).display : 'none';
        const hasDataLabels = firstRow
            ? Array.from(firstRow.querySelectorAll('td:not([colspan])')).some(td => td.hasAttribute('data-label'))
            : false;
        const containerOverflow = container
            ? Math.max(0, Math.round(container.scrollWidth - container.clientWidth))
            : 0;
        return {
            id: tbl.id || tbl.querySelector('tbody')?.id || 'table',
            rowDisplay,
            hasDataLabels,
            containerOverflow,
        };
    });

    const sidebar = document.getElementById('app-sidebar');
    const sidebarRect = sidebar ? sidebar.getBoundingClientRect() : null;

    return {
        viewportSize: { w: window.innerWidth, h: window.innerHeight },
        rootOverflow,
        contentOverflow,
        primaryBtnCount: primaryBtns.length,
        primaryBtns,
        tableChecks,
        sidebarPos: sidebarRect ? {
            left: Math.round(sidebarRect.left),
            top: Math.round(sidebarRect.top),
            width: Math.round(sidebarRect.width),
            height: Math.round(sidebarRect.height),
        } : null,
    };
})()
"""


def run_audit(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="nfse_visual_qa_"))
    chrome_profile = tmp_dir / "chrome_profile"
    chrome_profile.mkdir(parents=True, exist_ok=True)
    server = None
    chrome_proc = None
    cdp = None

    try:
        db_file = tmp_dir / "visual_qa.db"
        seed_demo_database(f"sqlite:///{db_file}", tmp_dir / "data")
        app_port = find_free_port()
        server, _ = start_temp_server(app_port)
        base_url = f"http://127.0.0.1:{app_port}"

        cdp_port = find_free_port()
        chrome_bin = find_chrome_binary()
        chrome_proc = subprocess.Popen(
            [
                chrome_bin,
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--hide-scrollbars",
                f"--remote-debugging-port={cdp_port}",
                f"--user-data-dir={chrome_profile}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        ws_url = wait_for_cdp_target(cdp_port)
        cdp = SimpleCDPClient(ws_url, timeout=20.0)
        cdp.send("Page.enable")
        cdp.send("Runtime.enable")
        cdp.send(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        cdp.send("Page.navigate", {"url": base_url})

        # Aguarda boot do SPA (resiliente sob carga alta de CPU)
        ready = False
        for _ in range(30):
            ready = bool(
                cdp.evaluate(
                    "Boolean(window.App && typeof window.App.submitLogin === 'function' && document.getElementById('login-username'))",
                    await_promise=False,
                )
            )
            if ready:
                break
            time.sleep(0.25)
        if not ready:
            raise RuntimeError("SPA não inicializou a tempo no Visual QA.")

        # Autentica de verdade pelo fluxo real da UI (testa login + cookie HttpOnly + SPA)
        login_js = """
        (async () => {
            localStorage.removeItem('nfse_server_url');
            localStorage.setItem('theme', 'dark');
            const u = document.getElementById('login-username');
            const p = document.getElementById('login-password');
            if (u) u.value = 'qa_admin';
            if (p) p.value = 'QaDesign#2026';
            await window.App.submitLogin();
            return document.body.classList.contains('is-authenticated');
        })()
        """
        authenticated = cdp.evaluate(login_js, await_promise=True)
        if not authenticated:
            raise RuntimeError("Falha ao autenticar no Visual QA via App.submitLogin().")
        time.sleep(1.0)

        pages_to_test = args.pages or PAGES
        themes_to_test = args.themes or ["dark", "light"]
        viewports_to_test = args.viewports or list(VIEWPORTS.keys())

        results: list[dict[str, Any]] = []
        failures: list[str] = []

        for theme in themes_to_test:
            cdp.evaluate(
                f"document.body.classList.toggle('theme-light', {str(theme == 'light').lower()});"
                f"localStorage.setItem('theme', {json.dumps(theme)}); true;"
            )
            for vp_name in viewports_to_test:
                w, h = VIEWPORTS[vp_name]
                is_mobile = vp_name == "mobile"
                cdp.send(
                    "Emulation.setDeviceMetricsOverride",
                    {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": is_mobile},
                )
                time.sleep(0.25)

                for page in pages_to_test:
                    cdp.evaluate(f"window.App.showPage({json.dumps(page)})")
                    time.sleep(0.65)
                    if page == "invoices":
                        cdp.evaluate(
                            """
                            (() => {
                                const s = document.getElementById('filter-start');
                                const e = document.getElementById('filter-end');
                                if (s) s.value = '01/01/2025';
                                if (e) e.value = '31/12/2027';
                                if (window.App?.loadInvoices) window.App.loadInvoices(1);
                                return true;
                            })()
                            """
                        )
                        time.sleep(0.5)
                    metrics = cdp.evaluate(AUDIT_JS) or {}
                    entry = {
                        "page": page,
                        "viewport": vp_name,
                        "theme": theme,
                        **metrics,
                    }
                    results.append(entry)

                    # Screenshot seletivo (sempre em dark para todas as viewports + light em desktop/mobile)
                    should_shot = args.all_screenshots or theme == "dark" or vp_name in ("desktop", "mobile")
                    if should_shot:
                        shot = cdp.send("Page.captureScreenshot", {"format": "png"})
                        png_bytes = base64.b64decode(shot["data"])
                        (out_dir / f"{page}_{vp_name}_{theme}.png").write_bytes(png_bytes)

                    root_ov = int(metrics.get("rootOverflow", 0))
                    content_ov = int(metrics.get("contentOverflow", 0))
                    if root_ov > 2:
                        failures.append(f"[OVERFLOW-ROOT] {page} ({vp_name}/{theme}): +{root_ov}px")
                    if content_ov > 2:
                        failures.append(f"[OVERFLOW-CONTENT] {page} ({vp_name}/{theme}): +{content_ov}px")
                    if vp_name == "mobile":
                        for tc in metrics.get("tableChecks", []):
                            if tc.get("containerOverflow", 0) > 2:
                                failures.append(
                                    f"[MOBILE-TABLE-OVERFLOW] {page}/{tc['id']} ({theme}): +{tc['containerOverflow']}px"
                                )
                            if tc.get("rowDisplay") == "table-row":
                                failures.append(
                                    f"[MOBILE-TABLE-NOT-CARD] {page}/{tc['id']} ({theme}): display=table-row"
                                )

        if cdp.exceptions:
            for exc in cdp.exceptions:
                failures.append(f"[JS-EXCEPTION] {exc}")

        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "checks_total": len(results),
            "failures": failures,
            "console_errors": cdp.console_errors,
            "results": results,
        }
        report_path = out_dir / "visual_qa_report.json"
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

        print(f"=== NFSe Design Studio — Visual QA Audit ({len(results)} combinações) ===")
        for r in results:
            ov_root = r.get("rootOverflow", 0)
            ov_cnt = r.get("contentOverflow", 0)
            p_cnt = r.get("primaryBtnCount", 0)
            tbls = r.get("tableChecks", [])
            tbl_summary = ", ".join(f"{t['id']}:{t['rowDisplay']}(+{t['containerOverflow']}px)" for t in tbls)
            status = "PASS" if (ov_root <= 2 and ov_cnt <= 2) else "FAIL"
            print(
                f"  [{status}] {r['page']:<10} | {r['viewport']:<7} | {r['theme']:<5} | "
                f"ov=({ov_root},{ov_cnt})px | primary={p_cnt} | tables=[{tbl_summary}]"
            )

        print(f"\nScreenshots e relatório salvos em: {out_dir}")
        if cdp.console_errors:
            print(f"Avisos de console.error ({len(cdp.console_errors)}): {cdp.console_errors[:3]}")
        if failures:
            print(f"\nFALHAS DETECTADAS ({len(failures)}):")
            for f in failures:
                print(f"  - {f}")
            return 1
        print("\nVisual QA 100% APROVADO — zero overflows horizontais e zero exceções JS.")
        return 0
    finally:
        if cdp:
            cdp.close()
        if chrome_proc:
            chrome_proc.terminate()
            try:
                chrome_proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                chrome_proc.kill()
        if server:
            server.should_exit = True
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Auditoria Visual & Responsiva do NFSe Manager Pro.")
    parser.add_argument(
        "--out-dir",
        default="/tmp/nfse_visual_qa",
        help="Diretório para salvar screenshots e visual_qa_report.json",
    )
    parser.add_argument("--pages", nargs="*", choices=PAGES, help="Subconjunto de páginas")
    parser.add_argument("--viewports", nargs="*", choices=list(VIEWPORTS.keys()), help="Subconjunto de viewports")
    parser.add_argument("--themes", nargs="*", choices=["dark", "light"], help="Subconjunto de temas")
    parser.add_argument("--all-screenshots", action="store_true", help="Salva PNG para todas as combinações")
    args = parser.parse_args()
    return run_audit(args)


if __name__ == "__main__":
    raise SystemExit(main())
