"""Servidor MCP (Model Context Protocol) oficial do NFSe Manager Pro.

Atua como cliente autenticado da API REST FastAPI, herdando RBAC, isolamento
multi-empresa (`user_clients`) e trilha de auditoria (`audit_logs`) com travas
explícitas para sincronizações e emissão fiscal.
"""

from mcp_server.client import NfseApiClient, NfseApiError
from mcp_server.config import (
    McpSecurityError,
    McpSettings,
    assert_emission_allowed,
    assert_sync_allowed,
    normalize_ambiente,
    sanitize_payload,
)
from mcp_server.server import create_mcp_server

__all__ = [
    "McpSecurityError",
    "McpSettings",
    "NfseApiClient",
    "NfseApiError",
    "assert_emission_allowed",
    "assert_sync_allowed",
    "create_mcp_server",
    "normalize_ambiente",
    "sanitize_payload",
]
