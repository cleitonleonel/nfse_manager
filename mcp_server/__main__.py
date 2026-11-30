"""Ponto de entrada CLI do Servidor MCP do NFSe Manager Pro (`python -m mcp_server`)."""

from __future__ import annotations

import argparse
import logging
import sys

from mcp_server.config import McpSecurityError, McpSettings
from mcp_server.server import create_mcp_server

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nfse-mcp",
        description="Servidor MCP oficial do NFSe Manager Pro (stdio e streamable-http).",
    )
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http"),
        default="stdio",
        help="Transporte MCP: 'stdio' (padrão, uso local em IDEs/desktop) ou 'streamable-http' (remoto).",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host de bind para o transporte streamable-http (padrão: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8001,
        help="Porta TCP para o transporte streamable-http (padrão: 8001).",
    )
    parser.add_argument(
        "--api-url",
        default=None,
        help="URL base da API REST do NFSe Manager (sobrescreve NFSE_API_URL).",
    )
    parser.add_argument(
        "--allow-unsafe-remote-bind",
        action="store_true",
        help="Permite bind não-loopback no modo streamable-http (use apenas atrás de proxy reverso com TLS e autenticação).",
    )
    return parser


def validate_http_bind(host: str, *, allow_unsafe_remote_bind: bool = False) -> None:
    """Impede exposição acidental do endpoint HTTP sem autenticação em interfaces não-loopback."""
    normalized = (host or "").strip().lower()
    if normalized not in LOOPBACK_HOSTS and not allow_unsafe_remote_bind:
        raise McpSecurityError(
            f"Bind em '{host}' bloqueado por segurança no modo streamable-http. "
            "Use --host 127.0.0.1 (loopback) ou informe --allow-unsafe-remote-bind atrás de um proxy reverso autenticado com TLS."
        )


def main(argv: list[str] | None = None) -> int:
    # Em modo stdio, toda saída de log deve ir exclusivamente para stderr.
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    log = logging.getLogger("nfse_mcp")

    args = build_parser().parse_args(argv)
    if args.transport == "streamable-http":
        validate_http_bind(args.host, allow_unsafe_remote_bind=args.allow_unsafe_remote_bind)
        if args.host.strip().lower() not in LOOPBACK_HOSTS:
            log.warning(
                "ATENÇÃO: streamable-http escutando em '%s:%s'. Garanta TLS e autenticação no proxy reverso!",
                args.host,
                args.port,
            )

    settings = McpSettings.from_env(api_url_override=args.api_url)
    mcp = create_mcp_server(settings=settings, host=args.host, port=args.port)

    log.info(
        "Iniciando NFSe Manager MCP (transport=%s, api_url=%s, allow_sync=%s, allow_emission=%s, allow_prod=%s)",
        args.transport,
        settings.api_url,
        settings.allow_sync,
        settings.allow_emission,
        bool(settings.allow_emission and settings.allow_production_emission),
    )
    mcp.run(transport=args.transport)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
