"""Serviço de Backup & Restauração 1-clique (ZIP portátil compatível com SQLite e PostgreSQL 16).

Regras de segurança:
- Nunca inclui `.env`, chaves mestras (`NFSE_ENCRYPTION_KEY`) nem variáveis de ambiente.
- Campos `EncryptedString` são exportados e reimportados em sua forma cifrada diretamente via SQL
  para nunca expor segredos em texto claro no arquivo ZIP.
- Validação rigorosa contra Zip Slip / path traversal na restauração.
- Rotação automática dos últimos 5 backups em `<data_dir>/backups/`.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional
import zipfile

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from fastapi import HTTPException
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from app.core.config import get_certs_dir, get_data_dir
from app.version import VERSION as CURRENT_VERSION

logger = logging.getLogger(__name__)

BACKUP_FORMAT_VERSION = 1
MAX_ROTATED_BACKUPS = 5
MAX_RESTORE_ZIP_BYTES = 100 * 1024 * 1024  # 100 MB comprimido
MAX_UNCOMPRESSED_ZIP_BYTES = 250 * 1024 * 1024  # 250 MB descomprimido (anti Zip Bomb)

# Ordem topológica segura para inserção respeitando todas as FKs (deleção ocorre na ordem inversa)
BACKUP_TABLES_ORDER = (
    "users",
    "clients",
    "user_clients",
    "customers",
    "service_items",
    "invoices",
    "recurring_batch_templates",
    "recurring_batch_template_items",
    "system_settings",
)


def get_backups_dir() -> Path:
    path = get_data_dir() / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _serialize_cell(value: Any) -> Any:
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="ignore")
    return value


def _iter_backup_files(backups_dir: Path):
    for p in backups_dir.iterdir():
        if p.is_file() and p.suffix.lower() in (".zip", ".nfsebak"):
            yield p


def _rotate_backups(backups_dir: Path, keep: int = MAX_ROTATED_BACKUPS) -> None:
    files = sorted(
        _iter_backup_files(backups_dir),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for stale in files[keep:]:
        try:
            stale.unlink(missing_ok=True)
        except Exception as exc:
            logger.warning("Não foi possível remover backup antigo %s: %s", stale, exc)


def list_local_backups() -> List[Dict[str, Any]]:
    backups_dir = get_backups_dir()
    items = []
    for p in sorted(
        _iter_backup_files(backups_dir),
        key=lambda x: x.stat().st_mtime,
        reverse=True,
    ):
        stat = p.stat()
        items.append(
            {
                "filename": p.name,
                "size_bytes": stat.st_size,
                "encrypted": p.suffix.lower() == ".nfsebak",
                "created_at": dt.datetime.fromtimestamp(stat.st_mtime, tz=dt.UTC).isoformat(),
            }
        )
    return items


def _dump_database_logical(db_engine: Engine) -> Dict[str, List[Dict[str, Any]]]:
    insp = inspect(db_engine)
    existing_tables = set(insp.get_table_names())
    dump: Dict[str, List[Dict[str, Any]]] = {}

    with db_engine.connect() as conn:
        for table_name in BACKUP_TABLES_ORDER:
            if table_name not in existing_tables:
                dump[table_name] = []
                continue
            rows = conn.execute(text(f'SELECT * FROM "{table_name}"')).mappings().all()
            dump[table_name] = [{k: _serialize_cell(v) for k, v in dict(r).items()} for r in rows]
    return dump


ENCRYPTED_BACKUP_MAGIC = b"NFSE_BAK_ENC_V1:"
_PBKDF2_ITERATIONS = 390_000
_SALT_LEN = 16
_NONCE_LEN = 12


def is_encrypted_backup_bytes(raw: bytes) -> bool:
    """Retorna True se o payload de backup usa o envelope cifrado AES-256-GCM (NFSE_BAK_ENC_V1:)."""
    return bool(raw and raw.startswith(ENCRYPTED_BACKUP_MAGIC))


def _derive_backup_key(password: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=_PBKDF2_ITERATIONS,
    )
    return kdf.derive(password.encode("utf-8"))


def encrypt_backup_bytes(zip_bytes: bytes, password: str) -> bytes:
    """Envelopa o ZIP de backup com AES-256-GCM + PBKDF2-HMAC-SHA256 (390k iterações)."""
    pwd = (password or "").strip()
    if len(pwd) < 6:
        raise HTTPException(
            status_code=400,
            detail="A senha de proteção do backup deve ter pelo menos 6 caracteres.",
        )
    salt = os.urandom(_SALT_LEN)
    nonce = os.urandom(_NONCE_LEN)
    key = _derive_backup_key(pwd, salt)
    ciphertext = AESGCM(key).encrypt(nonce, zip_bytes, ENCRYPTED_BACKUP_MAGIC)
    return ENCRYPTED_BACKUP_MAGIC + salt + nonce + ciphertext


def decrypt_backup_bytes(raw_bytes: bytes, password: Optional[str]) -> bytes:
    """Decifra um backup envelopado (NFSE_BAK_ENC_V1:) validando integridade AES-256-GCM."""
    if not is_encrypted_backup_bytes(raw_bytes):
        return raw_bytes
    pwd = (password or "").strip()
    if not pwd:
        raise HTTPException(
            status_code=400,
            detail="Este backup está criptografado. Informe a senha de proteção para restaurar.",
        )
    header_len = len(ENCRYPTED_BACKUP_MAGIC) + _SALT_LEN + _NONCE_LEN
    if len(raw_bytes) <= header_len + 16:
        raise HTTPException(status_code=400, detail="Arquivo de backup criptografado inválido ou truncado.")

    salt_start = len(ENCRYPTED_BACKUP_MAGIC)
    nonce_start = salt_start + _SALT_LEN
    salt = raw_bytes[salt_start:nonce_start]
    nonce = raw_bytes[nonce_start:header_len]
    ciphertext = raw_bytes[header_len:]
    key = _derive_backup_key(pwd, salt)
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, ENCRYPTED_BACKUP_MAGIC)
    except InvalidTag as exc:
        raise HTTPException(
            status_code=400,
            detail="Senha de backup incorreta ou arquivo corrompido.",
        ) from exc


def create_backup_zip(
    db_engine: Engine,
    *,
    include_certs: bool = True,
    prefix: str = "backup_nfse",
    save_local_copy: bool = True,
    password: Optional[str] = None,
) -> tuple[bytes, str, Dict[str, Any]]:
    """Cria um ZIP portátil contendo manifesto, dump lógico das tabelas e certificados (opcional).

    Quando `password` é informado, envelopa o ZIP com AES-256-GCM (`NFSE_BAK_ENC_V1:`) e extensão `.nfsebak`.
    """
    now = dt.datetime.now(dt.UTC)
    stamp = now.strftime("%Y%m%d_%H%M%S")
    encrypted = bool((password or "").strip())
    filename = f"{prefix}_{stamp}.nfsebak" if encrypted else f"{prefix}_{stamp}.zip"

    dump = _dump_database_logical(db_engine)
    table_counts = {tbl: len(rows) for tbl, rows in dump.items()}

    certs_dir = get_certs_dir().resolve()
    cert_files: List[tuple[Path, str]] = []
    if include_certs and certs_dir.exists():
        for fp in sorted(certs_dir.rglob("*")):
            if not fp.is_file():
                continue
            try:
                rel = fp.resolve().relative_to(certs_dir)
            except Exception:
                continue
            if rel.name.startswith(".") or rel.suffix.lower() == ".env":
                continue
            cert_files.append((fp, f"certificados/{rel.as_posix()}"))

    manifest = {
        "format_version": BACKUP_FORMAT_VERSION,
        "app_version": CURRENT_VERSION,
        "created_at": now.isoformat(),
        "db_dialect": db_engine.dialect.name,
        "table_counts": table_counts,
        "includes_certs": bool(include_certs),
        "cert_files_count": len(cert_files),
    }

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        zf.writestr("database_dump.json", json.dumps(dump, ensure_ascii=False))
        for fp, arcname in cert_files:
            zf.write(fp, arcname=arcname)

    zip_bytes = buf.getvalue()
    if encrypted:
        zip_bytes = encrypt_backup_bytes(zip_bytes, password or "")
        manifest["encrypted"] = True
    else:
        manifest["encrypted"] = False

    if save_local_copy:
        backups_dir = get_backups_dir()
        target = backups_dir / filename
        target.write_bytes(zip_bytes)
        _rotate_backups(backups_dir, keep=MAX_ROTATED_BACKUPS)

    return zip_bytes, filename, manifest


def _validate_zip_members(zf: zipfile.ZipFile) -> None:
    """Bloqueia Zip Slip, Zip Bomb, caminhos absolutos/drive Windows, symlinks e arquivos `.env*`."""
    total_uncompressed = 0
    for info in zf.infolist():
        name = info.filename
        if not name or name.startswith("/") or name.startswith("\\") or ":" in name:
            raise HTTPException(status_code=400, detail=f"Arquivo ZIP inválido (caminho proibido): {name}")
        norm = Path(name.replace("\\", "/"))
        if ".." in norm.parts:
            raise HTTPException(status_code=400, detail=f"Arquivo ZIP inválido (path traversal detectado): {name}")
        # Checar symlink unix (S_IFLNK = 0o120000)
        mode = (info.external_attr >> 16) & 0o170000
        if mode == 0o120000:
            raise HTTPException(status_code=400, detail=f"Links simbólicos não são permitidos no backup: {name}")
        lower_name = norm.name.lower()
        if lower_name == ".env" or lower_name.startswith(".env.") or lower_name.endswith(".env"):
            raise HTTPException(status_code=400, detail="Arquivos .env não são permitidos em pacotes de backup.")
        total_uncompressed += max(0, int(info.file_size or 0))
        if total_uncompressed > MAX_UNCOMPRESSED_ZIP_BYTES:
            raise HTTPException(
                status_code=400,
                detail="Pacote ZIP excede o limite seguro de tamanho descomprimido (250 MB).",
            )


def _parse_column_value(val: Any, col_type_str: str, dialect_name: str) -> Any:
    if val is None:
        return None
    upper = col_type_str.upper()
    if isinstance(val, str) and ("DATETIME" in upper or "TIMESTAMP" in upper):
        if dialect_name == "sqlite":
            return val.replace("T", " ").replace("+00:00", "").replace("Z", "")
        try:
            parsed = dt.datetime.fromisoformat(val.replace("Z", "+00:00"))
            return parsed.replace(tzinfo=None) if parsed.tzinfo is not None else parsed
        except Exception:
            return val
    return val


def _sync_pg_sequences(conn, table_name: str, columns: Dict[str, Any]) -> None:
    if "id" not in columns:
        return
    try:
        with conn.begin_nested():
            seq_row = conn.execute(
                text("SELECT pg_get_serial_sequence(:tbl, 'id')"),
                {"tbl": table_name},
            ).fetchone()
            seq_name = seq_row[0] if seq_row else None
            if seq_name:
                conn.execute(
                    text(
                        f'SELECT setval(:seq, COALESCE((SELECT MAX("id") FROM "{table_name}"), 1), '
                        f'EXISTS (SELECT 1 FROM "{table_name}"))'
                    ),
                    {"seq": seq_name},
                )
    except Exception as exc:
        logger.warning("Aviso ao sincronizar sequence PG de %s: %s", table_name, exc)


def restore_backup_zip(
    db_engine: Engine,
    zip_bytes: bytes,
    *,
    password: Optional[str] = None,
) -> Dict[str, Any]:
    """Valida e restaura um backup ZIP (ou .nfsebak cifrado) transacionalmente após criar snapshot pré-restore."""
    if not zip_bytes:
        raise HTTPException(status_code=400, detail="Arquivo de backup vazio.")
    if len(zip_bytes) > MAX_RESTORE_ZIP_BYTES:
        raise HTTPException(status_code=413, detail="Arquivo de backup excede o limite de 100 MB.")

    if is_encrypted_backup_bytes(zip_bytes):
        zip_bytes = decrypt_backup_bytes(zip_bytes, password)

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise HTTPException(status_code=400, detail="Arquivo enviado não é um ZIP válido.") from exc

    with zf:
        _validate_zip_members(zf)
        names = set(zf.namelist())
        if "manifest.json" not in names or "database_dump.json" not in names:
            raise HTTPException(
                status_code=400,
                detail="Pacote de backup inválido: manifest.json ou database_dump.json ausente.",
            )

        try:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            dump = json.loads(zf.read("database_dump.json").decode("utf-8"))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Erro ao ler conteúdo JSON do backup: {exc}") from exc

        if not isinstance(manifest, dict) or manifest.get("format_version") != BACKUP_FORMAT_VERSION:
            raise HTTPException(
                status_code=400,
                detail=f"Versão de formato de backup não suportada: {manifest.get('format_version') if isinstance(manifest, dict) else 'desconhecida'}.",
            )
        if not isinstance(dump, dict):
            raise HTTPException(status_code=400, detail="database_dump.json inválido.")

        # 0. Pré-validar todos os destinos de certificados ANTES de qualquer escrita no banco ou disco
        certs_dir = get_certs_dir().resolve()
        staged_certs: List[tuple[Path, bytes]] = []
        for info in zf.infolist():
            if info.is_dir() or not info.filename.startswith("certificados/"):
                continue
            rel_str = info.filename[len("certificados/") :].strip("/")
            if not rel_str:
                continue
            target = (certs_dir / rel_str).resolve()
            try:
                target.relative_to(certs_dir)
            except Exception as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"Caminho de certificado fora da raiz: {info.filename}",
                ) from exc
            staged_certs.append((target, zf.read(info)))

        # 1. Criar snapshot automático pré-restore antes de qualquer escrita
        _, pre_backup_name, _ = create_backup_zip(
            db_engine,
            include_certs=True,
            prefix="pre_restore_nfse",
            save_local_copy=True,
        )

        # 2. Restaurar banco de dados e certificados de forma coordenada (se falhar escrita em disco, SQL sofre rollback)
        insp = inspect(db_engine)
        existing_tables = set(insp.get_table_names())
        table_columns = {
            tbl: {c["name"]: str(c["type"]) for c in insp.get_columns(tbl)}
            for tbl in BACKUP_TABLES_ORDER
            if tbl in existing_tables
        }

        restored_counts: Dict[str, int] = {}
        restored_certs = 0
        previous_cert_contents: List[tuple[Path, bytes | None]] = []

        try:
            with db_engine.begin() as conn:
                # Limpa tabelas dependentes fora da lista principal para evitar violação de FK
                for extra_tbl in ("batch_import_items", "batch_imports"):
                    if extra_tbl in existing_tables:
                        conn.execute(text(f'DELETE FROM "{extra_tbl}"'))
                if "audit_logs" in existing_tables:
                    conn.execute(text('UPDATE "audit_logs" SET "actor_user_id" = NULL, "client_id" = NULL'))

                for tbl in reversed(BACKUP_TABLES_ORDER):
                    if tbl in existing_tables:
                        conn.execute(text(f'DELETE FROM "{tbl}"'))

                for tbl in BACKUP_TABLES_ORDER:
                    if tbl not in existing_tables:
                        continue
                    rows = dump.get(tbl) or []
                    if not isinstance(rows, list):
                        raise HTTPException(status_code=400, detail=f"Dados inválidos para a tabela '{tbl}'.")
                    valid_cols = table_columns[tbl]
                    inserted = 0
                    for row in rows:
                        if not isinstance(row, dict):
                            continue
                        filtered = {
                            k: _parse_column_value(v, valid_cols[k], db_engine.dialect.name)
                            for k, v in row.items()
                            if k in valid_cols
                        }
                        if not filtered:
                            continue
                        cols_sql = ", ".join(f'"{c}"' for c in filtered.keys())
                        params_sql = ", ".join(f":{c}" for c in filtered.keys())
                        conn.execute(
                            text(f'INSERT INTO "{tbl}" ({cols_sql}) VALUES ({params_sql})'),
                            filtered,
                        )
                        inserted += 1
                    restored_counts[tbl] = inserted
                    if db_engine.dialect.name == "postgresql":
                        _sync_pg_sequences(conn, tbl, valid_cols)

                # Grava certificados ANTES do commit da transação SQL (erro em disco dispara rollback SQL)
                certs_dir.mkdir(parents=True, exist_ok=True)
                for target, content in staged_certs:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    prev_bytes = target.read_bytes() if target.exists() and target.is_file() else None
                    previous_cert_contents.append((target, prev_bytes))
                    target.write_bytes(content)
                    restored_certs += 1
        except Exception:
            for target, prev_bytes in reversed(previous_cert_contents):
                try:
                    if prev_bytes is None:
                        target.unlink(missing_ok=True)
                    else:
                        target.write_bytes(prev_bytes)
                except Exception:
                    pass
            raise

    return {
        "restored": True,
        "pre_restore_backup": pre_backup_name,
        "source_app_version": manifest.get("app_version"),
        "source_created_at": manifest.get("created_at"),
        "restored_counts": restored_counts,
        "restored_certs": restored_certs,
    }
