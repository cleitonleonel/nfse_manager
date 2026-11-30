"""Configurações, política de travas de segurança e sanitização do Servidor MCP."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from typing import Any, Literal, Optional

_TRUE_VALUES = {"1", "true", "yes", "on", "sim"}
_FALSE_VALUES = {"0", "false", "no", "off", "nao", "não"}

SENSITIVE_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "cert_password",
        "smtp_password",
        "senha",
        "senha_certificado",
        "certificado_pfx_b64",
        "cert_pem",
        "key_pem",
        "pfx_data",
        "access_token",
        "refresh_token",
        "authorization",
        "api_key",
        "telegram_bot_token",
        "nfse_encryption_key",
        "jwt_secret_key",
    }
)


class McpSecurityError(PermissionError):
    """Erro levantado quando uma trava de segurança do MCP bloqueia uma operação."""


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    norm = raw.strip().lower()
    if norm in _TRUE_VALUES:
        return True
    if norm in _FALSE_VALUES:
        return False
    return default


def _parse_float_env(name: str, default: float) -> float:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        val = float(raw)
        return val if val > 0 else default
    except ValueError:
        return default


def normalize_ambiente(ambiente: Optional[str]) -> Literal["homologacao", "producao"]:
    """Normaliza o identificador de ambiente fiscal para `homologacao` ou `producao`."""
    raw = (ambiente or "homologacao").strip().lower()
    if raw in {"homologacao", "homologação", "homolog", "h", "2"}:
        return "homologacao"
    if raw in {"producao", "produção", "prod", "p", "1"}:
        return "producao"
    raise McpSecurityError(
        f"Ambiente fiscal inválido: {ambiente!r}. Use 'homologacao' ou 'producao'."
    )


@dataclass(frozen=True)
class McpSettings:
    """Parâmetros de conexão e política de segurança do servidor MCP."""

    api_url: str = "http://127.0.0.1:8000"
    token: Optional[str] = field(default=None, repr=False)
    username: Optional[str] = None
    password: Optional[str] = field(default=None, repr=False)
    timeout: float = 60.0
    verify_ssl: bool = True
    allow_sync: bool = True
    allow_emission: bool = False
    allow_production_emission: bool = False

    @classmethod
    def from_env(cls, api_url_override: Optional[str] = None) -> "McpSettings":
        api_url = (api_url_override or os.getenv("NFSE_API_URL") or "http://127.0.0.1:8000").strip().rstrip("/")
        token = (os.getenv("NFSE_MCP_TOKEN") or "").strip() or None
        username = (os.getenv("NFSE_MCP_USERNAME") or "").strip() or None
        password = (os.getenv("NFSE_MCP_PASSWORD") or "").strip() or None
        return cls(
            api_url=api_url or "http://127.0.0.1:8000",
            token=token,
            username=username,
            password=password,
            timeout=_parse_float_env("NFSE_MCP_TIMEOUT", 60.0),
            verify_ssl=_parse_bool_env("NFSE_MCP_VERIFY_SSL", True),
            allow_sync=_parse_bool_env("NFSE_MCP_ALLOW_SYNC", True),
            allow_emission=_parse_bool_env("NFSE_MCP_ALLOW_EMISSION", False),
            allow_production_emission=_parse_bool_env("NFSE_MCP_ALLOW_PRODUCTION_EMISSION", False),
        )

    def public_policy(self) -> dict[str, Any]:
        """Retorna resumo público da política ativa sem expor credenciais ou tokens."""
        auth_mode = "token" if self.token else ("credentials" if (self.username and self.password) else "unconfigured")
        return {
            "api_url": self.api_url,
            "auth_mode": auth_mode,
            "verify_ssl": self.verify_ssl,
            "allow_sync": self.allow_sync,
            "allow_emission_homologacao": self.allow_emission,
            "allow_emission_producao": bool(self.allow_emission and self.allow_production_emission),
        }


def assert_sync_allowed(settings: McpSettings, action_name: str) -> None:
    """Valida se operações de sincronização/consulta externa estão habilitadas."""
    if not settings.allow_sync:
        raise McpSecurityError(
            f"Operação '{action_name}' bloqueada pela política do MCP. "
            "Defina NFSE_MCP_ALLOW_SYNC=1 para habilitar sincronizações."
        )


def assert_emission_allowed(
    settings: McpSettings,
    action_name: str,
    *,
    ambiente: Optional[str] = "homologacao",
    confirmar: bool = False,
    confirm_param_name: str = "confirmar_emissao",
) -> Literal["homologacao", "producao"]:
    """Valida travas em camadas para ações fiscais (emissão, cancelamento, substituição e reenvio)."""
    amb = normalize_ambiente(ambiente)

    if not settings.allow_emission:
        raise McpSecurityError(
            f"Operação fiscal '{action_name}' está bloqueada por padrão no MCP. "
            "Para habilitar em homologação, configure NFSE_MCP_ALLOW_EMISSION=1. "
            "Use `preview_dps` para validar o XML e os tributos sem transmitir."
        )

    if amb == "producao" and not settings.allow_production_emission:
        raise McpSecurityError(
            f"Operação fiscal '{action_name}' em ambiente de PRODUÇÃO está bloqueada. "
            "Além de NFSE_MCP_ALLOW_EMISSION=1, é obrigatório definir NFSE_MCP_ALLOW_PRODUCTION_EMISSION=1."
        )

    if not confirmar:
        raise McpSecurityError(
            f"Confirmação explícita obrigatória para '{action_name}' (ambiente={amb}). "
            f"Informe {confirm_param_name}=True somente após revisão explícita com o usuário."
        )

    return amb


def sanitize_payload(data: Any) -> Any:
    """Remove preventivamente chaves sensíveis de qualquer estrutura retornada pelo MCP."""
    if isinstance(data, dict):
        cleaned: dict[str, Any] = {}
        for key, value in data.items():
            if str(key).strip().lower() in SENSITIVE_KEYS:
                continue
            cleaned[key] = sanitize_payload(value)
        return cleaned
    if isinstance(data, list):
        return [sanitize_payload(item) for item in data]
    return data
