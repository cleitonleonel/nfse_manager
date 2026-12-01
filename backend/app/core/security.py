"""Módulo de segurança central: criptografia em repouso (Fernet), cifragem de .pfx,
hash PBKDF2 de senhas, tokens JWT com revogação, rate-limiting e parsing XML seguro (anti-XXE).
"""

from __future__ import annotations

import base64
from collections import deque
from contextlib import contextmanager
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import secrets
import tempfile
import threading
import time
from typing import Any, Deque, Dict, Iterator, Optional, Tuple, Union

from cryptography.fernet import Fernet, InvalidToken
from lxml import etree as lxml_etree

from app.core.config import (
    get_data_dir,
    get_deployment_mode,
    is_pfx_encryption_enabled,
    load_dotenv_if_present,
)

load_dotenv_if_present()

logger = logging.getLogger(__name__)

PREFIXO_ENCRIPTADO = "enc:"
PFX_ENC_MAGIC = b"NFSE_PFX_ENC_V1:"
PBKDF2_ITERATIONS = 260000

_MIN_SECRET_LENGTH = 16
_WEAK_SECRET_FRAGMENTS = (
    "change_in_production",
    "default-insecure",
    "nfse-manager-default",
    "changeme",
    "troque-esta-chave",
    "coloque_aqui",
    "replace-me",
    "example-secret",
)
_SECRET_FILE_LOCK = threading.Lock()
_SECRET_FILE_CACHE: Dict[str, Dict[str, str]] = {}
_WARNED_DERIVED_JWT = False


class SecretConfigurationError(RuntimeError):
    """Indica chave criptográfica ou JWT ausente/fraca em modo servidor."""


def _is_weak_secret(raw: str) -> bool:
    cleaned = (raw or "").strip()
    if len(cleaned) < _MIN_SECRET_LENGTH:
        return True
    low = cleaned.lower()
    return any(frag in low for frag in _WEAK_SECRET_FRAGMENTS)


def _is_strict_secret_mode() -> bool:
    strict_env = (os.getenv("NFSE_STRICT_SECRETS") or "").strip().lower()
    if strict_env in {"1", "true", "yes", "on"}:
        return True
    if strict_env in {"0", "false", "no", "off"}:
        return False
    db_url = (os.getenv("DATABASE_URL") or "").strip().lower()
    inferred_dialect = "postgresql" if db_url.startswith("postgresql") else None
    return get_deployment_mode(inferred_dialect) == "server"


def ensure_restrictive_permissions(path: Union[str, Path], *, is_dir: bool = False) -> None:
    """Aplica permissões restritivas POSIX (0700 para diretórios, 0600 para arquivos sensíveis)."""
    if os.name == "nt":
        return
    try:
        os.chmod(path, 0o700 if is_dir else 0o600)
    except OSError as exc:
        logger.debug("Não foi possível ajustar permissão restritiva em %s: %s", path, exc)


def _load_or_create_local_secret_bundle() -> Dict[str, str]:
    """Carrega ou gera chaves aleatórias únicas por instalação (Desktop/local) em `<data_dir>/.secret_keys.json` (0600)."""
    data_dir = get_data_dir()
    key_file = data_dir / ".secret_keys.json"
    cache_key = str(key_file.resolve()) if key_file.parent.exists() else str(key_file)

    with _SECRET_FILE_LOCK:
        if key_file.exists():
            cached = _SECRET_FILE_CACHE.get(cache_key)
            if cached and cached.get("encryption_key") and cached.get("jwt_secret"):
                return cached
            try:
                parsed = json.loads(key_file.read_text(encoding="utf-8"))
                if (
                    isinstance(parsed, dict)
                    and isinstance(parsed.get("encryption_key"), str)
                    and isinstance(parsed.get("jwt_secret"), str)
                    and len(parsed["encryption_key"]) >= 32
                    and len(parsed["jwt_secret"]) >= 32
                ):
                    ensure_restrictive_permissions(key_file, is_dir=False)
                    _SECRET_FILE_CACHE[cache_key] = parsed
                    return parsed
            except Exception as exc:
                logger.warning("Arquivo local de chaves ilegível (%s); recriando: %s", key_file, exc)

        data_dir.mkdir(parents=True, exist_ok=True)
        bundle = {
            "encryption_key": secrets.token_urlsafe(48),
            "jwt_secret": secrets.token_urlsafe(48),
        }
        tmp_path = data_dir / f".secret_keys.{os.getpid()}.{secrets.token_hex(4)}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        fd = os.open(str(tmp_path), flags, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(bundle, handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        os.replace(str(tmp_path), str(key_file))
        ensure_restrictive_permissions(key_file, is_dir=False)
        _SECRET_FILE_CACHE[cache_key] = bundle
        return bundle


def _get_fernet_key() -> bytes:
    """Obtém ou deriva uma chave válida de 32 bytes em base64 URL-safe para o Fernet (sem fallback estático)."""
    raw_key = (os.getenv("NFSE_ENCRYPTION_KEY") or os.getenv("SECRET_KEY") or "").strip()
    if raw_key:
        if _is_strict_secret_mode() and _is_weak_secret(raw_key):
            raise SecretConfigurationError(
                "NFSE_ENCRYPTION_KEY é fraca ou usa valor de exemplo. "
                "Defina uma chave forte (>= 16 caracteres aleatórios) no .env do servidor."
            )
    else:
        if _is_strict_secret_mode():
            raise SecretConfigurationError(
                "NFSE_ENCRYPTION_KEY não definida em modo servidor. "
                "Gere uma chave segura (`python manage.py generate-keys`) e configure no .env."
            )
        raw_key = _load_or_create_local_secret_bundle()["encryption_key"]

    derived_32bytes = hashlib.sha256(raw_key.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(derived_32bytes)


def _get_fernet() -> Fernet:
    """Retorna a instância configurada do Fernet."""
    return Fernet(_get_fernet_key())


def _get_legacy_fernet() -> Optional[Fernet]:
    """Retorna uma instância Fernet derivada de `NFSE_LEGACY_ENCRYPTION_KEY` apenas para leitura/migração."""
    legacy_raw = (os.getenv("NFSE_LEGACY_ENCRYPTION_KEY") or "").strip()
    if not legacy_raw:
        return None
    derived_32bytes = hashlib.sha256(legacy_raw.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(derived_32bytes))


def audit_secret_configuration() -> Dict[str, Any]:
    """Valida as chaves `NFSE_ENCRYPTION_KEY` e `JWT_SECRET_KEY` no startup sem expor seus valores."""
    strict = _is_strict_secret_mode()
    errors: list[str] = []
    for label, fn in (("NFSE_ENCRYPTION_KEY", _get_fernet_key), ("JWT_SECRET_KEY", _get_jwt_secret)):
        try:
            fn()
        except SecretConfigurationError as exc:
            errors.append(f"{label}: {exc}")
    return {"ok": len(errors) == 0, "strict_mode": strict, "errors": errors}


def is_encrypted(val: Optional[str]) -> bool:
    """Verifica se um valor textual já se encontra no formato criptografado."""
    if not val or not isinstance(val, str):
        return False
    return val.startswith(PREFIXO_ENCRIPTADO)


def encrypt_secret(plaintext: Optional[str]) -> Optional[str]:
    """
    Criptografa um segredo (senha) para persistência segura em repouso no banco de dados.
    Se já estiver criptografado ou for nulo/vazio, retorna sem alterações.
    """
    if plaintext is None or plaintext == "":
        return plaintext

    if is_encrypted(plaintext):
        return plaintext

    try:
        fernet = _get_fernet()
        encrypted_bytes = fernet.encrypt(plaintext.encode("utf-8"))
        return f"{PREFIXO_ENCRIPTADO}{encrypted_bytes.decode('utf-8')}"
    except Exception as exc:
        logger.error("Erro ao criptografar credencial: %s", exc)
        raise RuntimeError(f"Falha de segurança ao criptografar credencial: {exc}") from exc


def decrypt_secret(ciphertext: Optional[str]) -> Optional[str]:
    """
    Decifra uma credencial armazenada no banco de dados para uso em memória.
    Se o valor for legado (não criptografado) ou nulo/vazio, retorna o valor original com segurança.
    """
    if ciphertext is None or ciphertext == "":
        return ciphertext

    if not is_encrypted(ciphertext):
        try:
            return _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
        except Exception:
            return ciphertext

    raw_token = ciphertext[len(PREFIXO_ENCRIPTADO) :]
    try:
        decrypted_bytes = _get_fernet().decrypt(raw_token.encode("utf-8"))
        return decrypted_bytes.decode("utf-8")
    except InvalidToken:
        legacy_fernet = _get_legacy_fernet()
        if legacy_fernet is not None:
            try:
                return legacy_fernet.decrypt(raw_token.encode("utf-8")).decode("utf-8")
            except InvalidToken:
                pass
        logger.error("Token de credencial inválido ou chave de criptografia incorreta.")
        return ""
    except Exception as exc:
        logger.error("Erro ao decifrar credencial: %s", exc)
        return ""


# ==============================================================================
# Cifragem em Repouso de Certificados A1 (.pfx / .p12)
# ==============================================================================


def is_encrypted_pfx_bytes(raw: bytes) -> bool:
    """Verifica se o conteúdo binário do arquivo `.pfx` está protegido pelo envelope Fernet."""
    return isinstance(raw, (bytes, bytearray)) and bytes(raw).startswith(PFX_ENC_MAGIC)


def encrypt_pfx_bytes(raw: bytes) -> bytes:
    """Envelopa os bytes brutos de um certificado `.pfx` com criptografia autenticada Fernet."""
    if not raw:
        return b""
    if is_encrypted_pfx_bytes(raw):
        return bytes(raw)
    token = _get_fernet().encrypt(bytes(raw))
    return PFX_ENC_MAGIC + token


def decrypt_pfx_bytes(raw: bytes) -> bytes:
    """Decifra bytes de `.pfx` envelopados; mantém leitura transparente para `.pfx` legados."""
    if not raw:
        return b""
    raw_b = bytes(raw)
    if not is_encrypted_pfx_bytes(raw_b):
        return raw_b
    token = raw_b[len(PFX_ENC_MAGIC) :]
    try:
        return _get_fernet().decrypt(token)
    except InvalidToken as exc:
        legacy_fernet = _get_legacy_fernet()
        if legacy_fernet is not None:
            try:
                return legacy_fernet.decrypt(token)
            except InvalidToken:
                pass
        raise RuntimeError(
            "Não foi possível decifrar o certificado digital A1 em repouso (NFSE_ENCRYPTION_KEY divergente ou arquivo corrompido)."
        ) from exc


def read_pfx_bytes(path: Union[str, Path]) -> bytes:
    """Lê um arquivo `.pfx` do disco e retorna seus bytes PKCS#12 decifrados em memória."""
    raw = Path(path).read_bytes()
    return decrypt_pfx_bytes(raw)


def write_encrypted_pfx(path: Union[str, Path], raw_bytes: bytes) -> None:
    """Grava um `.pfx` atomicamente em disco (cifrado em repouso por padrão) com permissão `0600`."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    ensure_restrictive_permissions(target.parent, is_dir=True)

    payload = encrypt_pfx_bytes(raw_bytes) if is_pfx_encryption_enabled() else bytes(raw_bytes)
    tmp_path = target.parent / f".{target.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp"

    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    fd = os.open(str(tmp_path), flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    os.replace(str(tmp_path), str(target))
    ensure_restrictive_permissions(target, is_dir=False)


def secure_unlink_file(path: Optional[Union[str, Path]]) -> None:
    """Sobrescreve com zeros e remove com segurança um arquivo temporário sensível (ex.: `.pfx` materializado)."""
    if not path:
        return
    p = Path(path)
    if not p.exists():
        return
    try:
        size = p.stat().st_size
        if size > 0 and size <= 20 * 1024 * 1024:
            with p.open("r+b") as handle:
                handle.write(b"\x00" * size)
                handle.flush()
    except OSError:
        pass
    try:
        p.unlink(missing_ok=True)
    except OSError:
        pass


def _select_ephemeral_temp_dir() -> str:
    """Prefere `/dev/shm` (RAM) em Linux quando gravável para evitar persistir `.pfx` decifrado em disco."""
    if os.name != "nt":
        shm = Path("/dev/shm")
        if shm.is_dir() and os.access(shm, os.W_OK | os.X_OK):
            return str(shm)
    return tempfile.gettempdir()


def create_temp_pfx_file(source_path: Union[str, Path]) -> str:
    """Materializa um `.pfx` decifrado em arquivo temporário `0600` (preferencialmente em RAM) e retorna o caminho."""
    plaintext = read_pfx_bytes(source_path)
    tmp_dir = _select_ephemeral_temp_dir()
    fd, tmp_name = tempfile.mkstemp(prefix="nfse_cert_", suffix=".pfx", dir=tmp_dir)
    try:
        ensure_restrictive_permissions(tmp_name, is_dir=False)
        with os.fdopen(fd, "wb") as handle:
            handle.write(plaintext)
            handle.flush()
    except Exception:
        secure_unlink_file(tmp_name)
        raise
    return tmp_name


@contextmanager
def materialize_temp_pfx(source_path: Union[str, Path]) -> Iterator[str]:
    """Context manager que entrega um caminho `.pfx` decifrado temporário e o destrói no `finally`."""
    tmp_path = create_temp_pfx_file(source_path)
    try:
        yield tmp_path
    finally:
        secure_unlink_file(tmp_path)


# ==============================================================================
# Hash de Senhas de Operadores (PBKDF2-HMAC-SHA256) e Autenticação JWT
# ==============================================================================


def hash_password(plain_password: str) -> str:
    """Gera hash seguro PBKDF2-HMAC-SHA256 com salt aleatório de 16 bytes."""
    if not plain_password:
        raise ValueError("A senha não pode ser vazia.")
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", plain_password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    salt_b64 = base64.urlsafe_b64encode(salt).decode("ascii").rstrip("=")
    hash_b64 = base64.urlsafe_b64encode(dk).decode("ascii").rstrip("=")
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt_b64}${hash_b64}"


def _pad_b64(val: str) -> str:
    return val + "=" * (-len(val) % 4)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verifica uma senha em texto plano contra um hash PBKDF2-HMAC-SHA256."""
    if not plain_password or not password_hash:
        return False
    try:
        parts = password_hash.split("$")
        if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
            return False
        iterations = int(parts[1])
        salt = base64.urlsafe_b64decode(_pad_b64(parts[2]))
        expected_dk = base64.urlsafe_b64decode(_pad_b64(parts[3]))
        actual_dk = hashlib.pbkdf2_hmac("sha256", plain_password.encode("utf-8"), salt, iterations)
        return secrets.compare_digest(actual_dk, expected_dk)
    except Exception:
        return False


def _get_jwt_secret() -> bytes:
    """Obtém a chave secreta de assinatura JWT (HS256), separada da chave de banco e sem fallback estático."""
    global _WARNED_DERIVED_JWT
    jwt_env = (os.getenv("JWT_SECRET_KEY") or os.getenv("NFSE_JWT_SECRET") or "").strip()
    if jwt_env:
        if _is_strict_secret_mode() and _is_weak_secret(jwt_env):
            raise SecretConfigurationError(
                "JWT_SECRET_KEY é fraca ou usa valor de exemplo. "
                "Defina uma chave forte (>= 16 caracteres aleatórios) no .env do servidor."
            )
        return hashlib.sha256(jwt_env.encode("utf-8")).digest()

    enc_env = (os.getenv("NFSE_ENCRYPTION_KEY") or os.getenv("SECRET_KEY") or "").strip()
    if enc_env:
        if _is_strict_secret_mode() and _is_weak_secret(enc_env):
            raise SecretConfigurationError(
                "JWT_SECRET_KEY não definida e NFSE_ENCRYPTION_KEY é fraca. Defina chaves fortes no .env."
            )
        if not _WARNED_DERIVED_JWT:
            logger.warning(
                "JWT_SECRET_KEY não definida; derivando chave separada por domínio via HMAC a partir de NFSE_ENCRYPTION_KEY. "
                "Em produção, recomenda-se definir JWT_SECRET_KEY dedicada."
            )
            _WARNED_DERIVED_JWT = True
        return hmac.new(enc_env.encode("utf-8"), b"nfse-manager-jwt-hs256-v1", hashlib.sha256).digest()

    if _is_strict_secret_mode():
        raise SecretConfigurationError(
            "JWT_SECRET_KEY não definida em modo servidor. "
            "Configure JWT_SECRET_KEY e NFSE_ENCRYPTION_KEY fortes no .env."
        )

    local_jwt = _load_or_create_local_secret_bundle()["jwt_secret"]
    return hashlib.sha256(local_jwt.encode("utf-8")).digest()


def create_access_token(data: Dict[str, Any], expires_minutes: int = 1440) -> str:
    """Gera um token JWT (HS256) assinado."""
    header = {"alg": "HS256", "typ": "JWT"}
    now = int(time.time())
    payload = dict(data)
    payload["iat"] = now
    payload["exp"] = now + int(expires_minutes * 60)

    h_b64 = (
        base64.urlsafe_b64encode(json.dumps(header, separators=(",", ":")).encode("utf-8")).decode("ascii").rstrip("=")
    )
    p_b64 = (
        base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii").rstrip("=")
    )
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(_get_jwt_secret(), signing_input, hashlib.sha256).digest()
    s_b64 = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    return f"{h_b64}.{p_b64}.{s_b64}"


def verify_access_token(token: str) -> Optional[Dict[str, Any]]:
    """Valida a assinatura e expiração de um token JWT (HS256), retornando o payload ou None."""
    if not token or not isinstance(token, str):
        return None
    parts = token.strip().split(".")
    if len(parts) != 3:
        return None
    h_b64, p_b64, s_b64 = parts
    try:
        signing_input = f"{h_b64}.{p_b64}".encode("ascii")
        expected_sig = hmac.new(_get_jwt_secret(), signing_input, hashlib.sha256).digest()
        actual_sig = base64.urlsafe_b64decode(_pad_b64(s_b64))
        if not secrets.compare_digest(expected_sig, actual_sig):
            return None
        payload = json.loads(base64.urlsafe_b64decode(_pad_b64(p_b64)).decode("utf-8"))
        exp = payload.get("exp")
        if exp is not None and int(time.time()) > int(exp):
            return None
        return payload
    except Exception:
        return None


# ==============================================================================
# Parsing XML Seguro (Anti-XXE e Anti-Billion Laughs / DTD Bomb)
# ==============================================================================


def parse_xml_safe(xml_input: Union[str, bytes]) -> lxml_etree._Element:
    """Faz parsing seguro de XML desabilitando entidades externas, rede, DTD e árvores gigantes."""
    if isinstance(xml_input, str):
        raw_bytes = xml_input.lstrip().encode("utf-8")
    else:
        raw_bytes = bytes(xml_input).lstrip()

    parser = lxml_etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        dtd_validation=False,
        load_dtd=False,
        huge_tree=False,
    )
    return lxml_etree.fromstring(raw_bytes, parser=parser)


# ==============================================================================
# Rate Limiter com Janela Deslizante para Endpoints de Autenticação (HTTP 429)
# ==============================================================================


class AuthRateLimiter:
    """Controla tentativas excessivas em endpoints de autenticação (login/registro) por chave."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: Dict[str, Deque[float]] = {}

    @staticmethod
    def _is_enabled() -> bool:
        raw = (os.getenv("NFSE_AUTH_RATE_LIMIT_ENABLED") or "1").strip().lower()
        return raw not in {"0", "false", "no", "off"}

    @staticmethod
    def _prune(bucket: Deque[float], now: float, window_seconds: int) -> None:
        cutoff = now - window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def is_blocked(self, key: str, *, max_attempts: int, window_seconds: int) -> Tuple[bool, int]:
        if not self._is_enabled():
            return False, 0
        now = time.monotonic()
        with self._lock:
            bucket = self._buckets.get(key)
            if not bucket:
                return False, 0
            self._prune(bucket, now, window_seconds)
            if len(bucket) >= max_attempts:
                retry_after = max(1, int(window_seconds - (now - bucket[0])) + 1)
                return True, retry_after
            return False, 0

    def record(self, key: str, *, window_seconds: int) -> None:
        if not self._is_enabled():
            return
        now = time.monotonic()
        with self._lock:
            bucket = self._buckets.setdefault(key, deque())
            self._prune(bucket, now, window_seconds)
            bucket.append(now)

    def clear(self, key: str) -> None:
        with self._lock:
            self._buckets.pop(key, None)

    def reset_all(self) -> None:
        with self._lock:
            self._buckets.clear()


auth_rate_limiter = AuthRateLimiter()
