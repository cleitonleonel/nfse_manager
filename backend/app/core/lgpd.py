"""Utilitário centralizado de anonimização e mascaramento LGPD para logs, auditoria e pacotes de diagnóstico."""

from __future__ import annotations

import re
from typing import Any

_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-]+)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
_CNPJ_FMT_RE = re.compile(r"\b(\d{2})\.(\d{3})\.(\d{3})/(\d{4})-(\d{2})\b")
_CPF_FMT_RE = re.compile(r"\b(\d{3})\.(\d{3})\.(\d{3})-(\d{2})\b")
_CNPJ_RAW_RE = re.compile(r"(?<!\d)(\d{2})\d{10}(\d{2})(?!\d)")
_CPF_RAW_RE = re.compile(r"(?<!\d)\d{3}(\d{6})\d{2}(?!\d)")
_PHONE_FMT_RE = re.compile(r"\(?\b\d{2}\)?\s*9?\d{4}[-.\s]?\d{4}\b")
_IPV4_RE = re.compile(r"\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-+/=]{12,}")
_RAW_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_DB_URL_CREDS_RE = re.compile(r"((?:postgresql|postgres|mysql|redis)(?:\+[a-z0-9]+)?://[^:\s/@]+:)([^@\s/]+)(@)")
_FERNET_TOKEN_RE = re.compile(r"\b(?:enc:)?gAAAAA[A-Za-z0-9_\-=]{20,}\b")
_PEM_BLOCK_RE = re.compile(r"-----BEGIN [A-Z0-9 ]+-----[\s\S]*?-----END [A-Z0-9 ]+-----")
_SECRET_ASSIGN_RE = re.compile(
    r"(?i)\b(JWT_SECRET_KEY|NFSE_ENCRYPTION_KEY|NFSE_LEGACY_ENCRYPTION_KEY|POSTGRES_PASSWORD|"
    r"DEFAULT_SMTP_PASSWORD|SUPPORT_TELEGRAM_BOT_TOKEN|API_KEY|SECRET_KEY)\s*=\s*[\"']?[^\s,;\"']+[\"']?"
)

_SECRET_KEYS = {
    "password",
    "senha",
    "pass",
    "secret",
    "token",
    "access_token",
    "authorization",
    "cookie",
    "pfx",
    "cert_password",
    "smtp_password",
    "private_key",
    "chave_privada",
    "api_key",
    "apikey",
    "jwt",
    "cert_b64",
    "xml_assinado",
    "xml_dps",
    "xml_evento",
    "certificado_pfx_b64",
}
_DOC_KEYS = {"documento", "cnpj", "cpf", "tomador_documento", "documento_autor", "prestador_cnpj"}
_EMAIL_KEYS = {"email", "destinatario", "email_destinatario", "smtp_user", "smtp_from"}
_PHONE_KEYS = {"telefone", "celular", "phone"}
_IP_KEYS = {"ip", "ip_address", "client_ip", "remote_addr"}
_NAME_KEYS = {
    "razao_social",
    "tomador_nome",
    "client_name",
    "full_name",
    "actor_username",
    "username",
    "nome",
}


def mask_cpf(val: str) -> str:
    digits = re.sub(r"\D", "", str(val or ""))
    if len(digits) == 11:
        return f"***.{digits[3:6]}.{digits[6:9]}-**"
    return "***.***.***-**"


def mask_cnpj(val: str) -> str:
    clean = re.sub(r"[^0-9A-Za-z]", "", str(val or "")).upper()
    if len(clean) == 14:
        return f"{clean[:2]}.***.***/****-{clean[-2:]}"
    return "**.***.***/****-**"


def mask_document(val: str) -> str:
    clean = re.sub(r"[^0-9A-Za-z]", "", str(val or "")).upper()
    if len(clean) == 11 and clean.isdigit():
        return mask_cpf(clean)
    if len(clean) == 14:
        return mask_cnpj(clean)
    return "***"


def mask_email(val: str) -> str:
    raw = str(val or "").strip()
    if "@" not in raw:
        return "***"
    local, domain = raw.split("@", 1)
    local_masked = (local[0] + "***") if local else "***"
    parts = domain.split(".")
    if len(parts) >= 2:
        dom_masked = (parts[0][0] + "***") if parts[0] else "***"
        return f"{local_masked}@{dom_masked}.{'.'.join(parts[1:])}"
    return f"{local_masked}@***"


def mask_phone(val: str) -> str:
    digits = re.sub(r"\D", "", str(val or ""))
    if len(digits) >= 4:
        return f"(**) *****-{digits[-4:]}"
    return "(**) *****-****"


def mask_ip(val: str) -> str:
    raw = str(val or "").strip()
    if not raw:
        return ""
    m = _IPV4_RE.fullmatch(raw)
    if m:
        return f"{m.group(1)}.{m.group(2)}.*.*"
    if ":" in raw:
        prefix = ":".join(raw.split(":")[:2])
        return f"{prefix}::*"
    return "*.*"


def mask_name(val: str) -> str:
    raw = str(val or "").strip()
    if not raw:
        return ""
    words = raw.split()
    masked = [w[:2] + "***" if len(w) > 2 else w[0] + "*" for w in words]
    return " ".join(masked)


def anonymize_text_lgpd(text: str) -> str:
    """Remove segredos e mascara dados pessoais (LGPD: CPF, CNPJ, e-mail, telefone e IP) em texto livre."""
    if not text:
        return ""
    out = str(text)
    out = _PEM_BLOCK_RE.sub("[PEM_REDACTED]", out)
    out = _BEARER_RE.sub("Bearer [REDACTED]", out)
    out = _RAW_JWT_RE.sub("[JWT_REDACTED]", out)
    out = _DB_URL_CREDS_RE.sub(r"\1[REDACTED]\3", out)
    out = _FERNET_TOKEN_RE.sub("[ENC_REDACTED]", out)
    out = _SECRET_ASSIGN_RE.sub(r"\1=[REDACTED]", out)
    out = _EMAIL_RE.sub(lambda m: mask_email(m.group(0)), out)
    out = _CNPJ_FMT_RE.sub(lambda m: f"{m.group(1)}.***.***/****-{m.group(5)}", out)
    out = _CPF_FMT_RE.sub(lambda m: f"***.{m.group(2)}.{m.group(3)}-**", out)
    out = _CNPJ_RAW_RE.sub(lambda m: f"{m.group(1)}**********{m.group(2)}", out)
    out = _CPF_RAW_RE.sub(lambda m: f"***{m.group(1)}**", out)
    out = _PHONE_FMT_RE.sub(lambda m: mask_phone(m.group(0)), out)
    out = _IPV4_RE.sub(lambda m: f"{m.group(1)}.{m.group(2)}.*.*", out)
    return out


def anonymize_payload_lgpd(obj: Any, *, _depth: int = 0) -> Any:
    """Anonimiza recursivamente dicionários, listas e strings respeitando regras LGPD e sigilo de segredos."""
    if _depth > 8:
        return "[TRUNCATED]"
    if obj is None or isinstance(obj, (bool, int, float)):
        return obj
    if isinstance(obj, str):
        return anonymize_text_lgpd(obj)
    if isinstance(obj, list):
        return [anonymize_payload_lgpd(item, _depth=_depth + 1) for item in obj]
    if isinstance(obj, dict):
        result = {}
        for k, v in obj.items():
            key_low = str(k).strip().lower()
            if any(sec in key_low for sec in _SECRET_KEYS):
                result[k] = "[REDACTED]"
            elif key_low in _DOC_KEYS and isinstance(v, str) and v.strip():
                result[k] = mask_document(v)
            elif key_low in _EMAIL_KEYS and isinstance(v, str) and v.strip():
                result[k] = mask_email(v)
            elif key_low in _PHONE_KEYS and isinstance(v, str) and v.strip():
                result[k] = mask_phone(v)
            elif key_low in _IP_KEYS and isinstance(v, str) and v.strip():
                result[k] = mask_ip(v)
            elif key_low in _NAME_KEYS and isinstance(v, str) and v.strip():
                result[k] = mask_name(v)
            else:
                result[k] = anonymize_payload_lgpd(v, _depth=_depth + 1)
        return result
    return anonymize_text_lgpd(str(obj))
