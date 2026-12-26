"""Router de Autenticação JWT e Gestão de Operadores (`/api/auth`).

O primeiro administrador é criado via CLI estilo Django:
    python manage.py create_admin
"""

from __future__ import annotations

import datetime
import logging
import os
import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from sqlalchemy import or_
from sqlalchemy.orm import Session, selectinload

from app.api.permissions import sync_user_clients
from app.core.config import allow_public_register, get_min_password_length
from app.core.security import (
    SecretConfigurationError,
    auth_rate_limiter,
    create_access_token,
    hash_password,
    verify_access_token,
    verify_password,
)
from app.database import get_db
from app.models import User, UserSession
from app.schemas import (
    ChangePasswordRequest,
    LoginRequest,
    TokenResponse,
    UserCreate,
    UserRegister,
    UserResponse,
    UserUpdate,
)
from app.services.audit_service import AuditService, get_client_ip

router = APIRouter(prefix="/api/auth", tags=["auth"])
logger = logging.getLogger(__name__)
AUTH_COOKIE_NAME = "nfse_session"
_SAFE_HTTP_METHODS = {"GET", "HEAD", "OPTIONS"}
_SECRET_CONFIG_HTTP_DETAIL = (
    "Configuração de segurança pendente no servidor: defina chaves fortes em "
    "JWT_SECRET_KEY e NFSE_ENCRYPTION_KEY no arquivo .env (sem valores de exemplo) "
    "e reinicie o backend. Use `python manage.py generate-keys` para gerar as chaves."
)


def _is_cookie_secure(request: Request) -> bool:
    """Determina se o cookie `HttpOnly` deve carregar o atributo `Secure` (HTTPS ou `NFSE_COOKIE_SECURE=1`)."""
    raw_env = (os.getenv("NFSE_COOKIE_SECURE") or "").strip().lower()
    if raw_env in {"1", "true", "yes", "on"}:
        return True
    if raw_env in {"0", "false", "no", "off"}:
        return False
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if proto == "https":
        return True
    return str(getattr(request.url, "scheme", "")).lower() == "https"


def _should_set_auth_cookie(request: Request) -> bool:
    """Emite o cookie `HttpOnly` para sessões Web (SPA envia `X-Requested-With` ou já possui cookie de sessão).

    Clientes puramente programáticos (API REST, MCP, CLI) continuam operando stateless com `Bearer`
    sem poluir cookie jars com sessões implícitas.
    """
    if (request.headers.get("x-requested-with") or "").strip():
        return True
    if (request.headers.get("x-auth-mode") or "").strip().lower() == "cookie":
        return True
    return bool((request.cookies.get(AUTH_COOKIE_NAME) or "").strip())


def _set_auth_cookie(response: Response, request: Request, token: str, max_age: int = 86400) -> None:
    """Define cookie de sessão `HttpOnly; SameSite=Lax` para clientes Web sem expor o JWT ao JavaScript."""
    if not _should_set_auth_cookie(request):
        return
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=_is_cookie_secure(request),
        max_age=max_age,
        path="/",
    )


def _clear_auth_cookie(response: Response, request: Request) -> None:
    """Remove o cookie de sessão `HttpOnly` do navegador."""
    response.delete_cookie(
        key=AUTH_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=_is_cookie_secure(request),
    )


def _rate_limit_config() -> tuple[int, int]:
    try:
        max_attempts = max(3, int(os.getenv("NFSE_AUTH_RATE_LIMIT_MAX", "10")))
    except ValueError:
        max_attempts = 10
    try:
        window_seconds = max(30, int(os.getenv("NFSE_AUTH_RATE_LIMIT_WINDOW_SECONDS", "300")))
    except ValueError:
        window_seconds = 300
    return max_attempts, window_seconds


def _validate_password_policy(password: Optional[str], field_label: str = "A senha") -> None:
    min_len = get_min_password_length()
    if not password or len(password) < min_len:
        raise HTTPException(
            status_code=400,
            detail=f"{field_label} deve ter pelo menos {min_len} caracteres.",
        )


def _parse_device_label(user_agent: str) -> str:
    ua = (user_agent or "").strip()
    if not ua:
        return "Cliente API / Desconhecido"
    u = ua.lower()
    if "tauri" in u:
        os_name = "Windows" if "windows" in u else ("macOS" if "mac" in u else "Linux")
        return f"NFSe Desktop (Tauri / {os_name})"
    browser = "Navegador"
    if "edg/" in u:
        browser = "Edge"
    elif "firefox/" in u:
        browser = "Firefox"
    elif "chrome/" in u or "chromium/" in u:
        browser = "Chrome"
    elif "safari/" in u:
        browser = "Safari"
    elif "python" in u or "httpx" in u or "curl" in u:
        browser = "API / Script"
    os_name = "Windows" if "windows" in u else ("Linux" if "linux" in u else ("macOS" if "mac os" in u else ("Android" if "android" in u else ("iOS" if "iphone" in u or "ipad" in u else "SO"))))
    return f"{browser} · {os_name}"


def _issue_user_token(user: User, expires_minutes: int = 1440, jti: Optional[str] = None) -> str:
    claims = {
        "sub": user.username,
        "uid": user.id,
        "role": user.role,
        "tv": int(getattr(user, "token_version", None) or 1),
    }
    if jti:
        claims["jti"] = jti
    return create_access_token(
        claims,
        expires_minutes=expires_minutes,
    )


def _create_user_session(db: Session, user: User, request: Request) -> str:
    jti = uuid.uuid4().hex
    ua = (request.headers.get("user-agent") or "")[:300]
    sess = UserSession(
        user_id=user.id,
        jti=jti,
        ip_address=get_client_ip(request),
        user_agent=ua,
        device_label=_parse_device_label(ua),
        is_revoked=0,
        created_at=datetime.datetime.now(datetime.UTC),
        last_seen_at=datetime.datetime.now(datetime.UTC),
    )
    db.add(sess)
    return jti


def get_current_user(
    request: Request,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
) -> User:
    """Valida `Authorization: Bearer <token>` ou cookie `HttpOnly` (`nfse_session`) com proteção anti-CSRF."""
    token: Optional[str] = None
    via_cookie = False

    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
    elif request is not None:
        cookie_token = (request.cookies.get(AUTH_COOKIE_NAME) or "").strip()
        if cookie_token:
            token = cookie_token
            via_cookie = True

    if not token:
        raise HTTPException(status_code=401, detail="Token de autenticação não informado.")

    # Defesa anti-CSRF para requisições mutáveis autenticadas exclusivamente via cookie HttpOnly
    if via_cookie and request.method.upper() not in _SAFE_HTTP_METHODS:
        if not (request.headers.get("x-requested-with") or "").strip():
            raise HTTPException(
                status_code=403,
                detail="Cabeçalho anti-CSRF (X-Requested-With) obrigatório para sessão via cookie.",
            )

    payload = verify_access_token(token)
    if not payload or "sub" not in payload:
        raise HTTPException(status_code=401, detail="Token inválido ou expirado.")

    user = (
        db.query(User)
        .options(selectinload(User.client_links))
        .filter(User.username == str(payload["sub"]))
        .first()
    )
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Usuário inativo ou não encontrado.")

    expected_tv = int(getattr(user, "token_version", None) or 1)
    token_tv = payload.get("tv")
    if token_tv is not None:
        try:
            if int(token_tv) != expected_tv:
                raise HTTPException(status_code=401, detail="Sessão revogada. Faça login novamente.")
        except (TypeError, ValueError):
            raise HTTPException(status_code=401, detail="Token inválido ou expirado.")
    elif expected_tv > 1:
        raise HTTPException(status_code=401, detail="Sessão revogada. Faça login novamente.")

    token_jti = payload.get("jti")
    if token_jti:
        sess = db.query(UserSession).filter(UserSession.jti == str(token_jti)).first()
        if sess is not None:
            if sess.is_revoked:
                raise HTTPException(status_code=401, detail="Sessão encerrada pelo administrador. Faça login novamente.")
            now_utc = datetime.datetime.now(datetime.UTC)
            last_seen = sess.last_seen_at
            if last_seen is not None and last_seen.tzinfo is None:
                last_seen = last_seen.replace(tzinfo=datetime.UTC)
            if last_seen is None or (now_utc - last_seen).total_seconds() >= 60:
                sess.last_seen_at = now_utc
                db.add(sess)
                try:
                    db.commit()
                except Exception:
                    db.rollback()
    return user


def require_admin_user(current_user: User = Depends(get_current_user)) -> User:
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Acesso restrito a administradores.")
    return current_user


@router.get("/status")
def auth_status(db: Session = Depends(get_db)):
    """Indica se já existem operadores cadastrados no banco de dados e se o auto-cadastro está aberto."""
    total_users = db.query(User).count()
    return {
        "has_users": total_users > 0,
        "total_users": total_users,
        "allow_self_register": allow_public_register(),
    }


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    """Autentica um operador por username ou e-mail e retorna JWT (Bearer + cookie HttpOnly)."""
    ident = (payload.username or "").strip()
    if not ident or not payload.password:
        raise HTTPException(status_code=400, detail="Informe usuário e senha.")

    ip_addr = get_client_ip(request) or "unknown"
    max_attempts, window_seconds = _rate_limit_config()
    rl_ip_key = f"login:ip:{ip_addr}"
    rl_pair_key = f"login:pair:{ip_addr}:{ident.lower()}"

    for key, limit in ((rl_pair_key, max_attempts), (rl_ip_key, max_attempts * 3)):
        blocked, retry_after = auth_rate_limiter.is_blocked(
            key, max_attempts=limit, window_seconds=window_seconds
        )
        if blocked:
            AuditService.record(
                db,
                action="auth.login_rate_limited",
                entity_type="user",
                actor_username=ident,
                summary=f"Bloqueio temporário por excesso de tentativas de login para '{ident}'.",
                details={"ident": ident, "retry_after": retry_after},
                status="denied",
                ip_address=ip_addr,
                commit=True,
            )
            raise HTTPException(
                status_code=429,
                detail=f"Muitas tentativas de login. Aguarde {retry_after}s e tente novamente.",
                headers={"Retry-After": str(retry_after)},
            )

    user = (
        db.query(User)
        .options(selectinload(User.client_links))
        .filter(or_(User.username == ident, User.email == ident.lower()))
        .first()
    )
    if not user or not verify_password(payload.password, user.password_hash):
        auth_rate_limiter.record(rl_pair_key, window_seconds=window_seconds)
        auth_rate_limiter.record(rl_ip_key, window_seconds=window_seconds)
        AuditService.record(
            db,
            action="auth.login_failed",
            entity_type="user",
            entity_id=user.id if user else None,
            actor_username=user.username if user else ident,
            actor_role=user.role if user else None,
            summary=f"Falha de login para '{ident}'.",
            details={"ident": ident, "reason": "invalid_credentials"},
            status="denied",
            ip_address=ip_addr,
            commit=True,
        )
        raise HTTPException(status_code=401, detail="Credenciais inválidas.")

    if not user.is_active:
        auth_rate_limiter.record(rl_pair_key, window_seconds=window_seconds)
        auth_rate_limiter.record(rl_ip_key, window_seconds=window_seconds)
        AuditService.record(
            db,
            action="auth.login_failed",
            entity_type="user",
            entity_id=user.id,
            current_user=user,
            summary=f"Tentativa de login com usuário desativado '{user.username}'.",
            details={"ident": ident, "reason": "inactive_user"},
            status="denied",
            ip_address=ip_addr,
            commit=True,
        )
        raise HTTPException(status_code=401, detail="Credenciais inválidas.")

    try:
        jti = _create_user_session(db, user, request)
        token = _issue_user_token(user, expires_minutes=1440, jti=jti)
    except SecretConfigurationError as exc:
        db.rollback()
        logger.error("Falha de configuração de segurança ao assinar token no login: %s", exc)
        raise HTTPException(status_code=503, detail=_SECRET_CONFIG_HTTP_DETAIL) from exc

    auth_rate_limiter.clear(rl_pair_key)
    user.last_login_at = datetime.datetime.now(datetime.UTC)
    db.add(user)
    AuditService.record(
        db,
        action="auth.login",
        entity_type="user",
        entity_id=user.id,
        current_user=user,
        summary=f"Login realizado por '{user.username}'.",
        details={"role": user.role},
        status="success",
        ip_address=ip_addr,
        commit=False,
    )
    db.commit()
    user = db.query(User).options(selectinload(User.client_links)).filter(User.id == user.id).first()

    _set_auth_cookie(response, request, token, max_age=86400)
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=86400,
        user=UserResponse.model_validate(user),
    )


@router.post("/register", response_model=TokenResponse)
def register_user(payload: UserRegister, request: Request, response: Response, db: Session = Depends(get_db)):
    """Cadastra um novo operador e já retorna um token JWT autenticado.

    O primeiro operador cadastrado no sistema recebe automaticamente o papel `admin`;
    os demais são criados como `operador` (respeitando `NFSE_ALLOW_PUBLIC_REGISTER`).
    """
    ip_addr = get_client_ip(request) or "unknown"
    max_attempts, window_seconds = _rate_limit_config()
    rl_reg_key = f"register:ip:{ip_addr}"
    blocked, retry_after = auth_rate_limiter.is_blocked(
        rl_reg_key, max_attempts=max_attempts, window_seconds=window_seconds
    )
    if blocked:
        raise HTTPException(
            status_code=429,
            detail=f"Muitas tentativas de cadastro. Aguarde {retry_after}s e tente novamente.",
            headers={"Retry-After": str(retry_after)},
        )

    total_users = db.query(User).count()
    if total_users > 0 and not allow_public_register():
        auth_rate_limiter.record(rl_reg_key, window_seconds=window_seconds)
        raise HTTPException(status_code=403, detail="Auto-cadastro público desabilitado pelo administrador.")

    uname = (payload.username or "").strip()
    if len(uname) < 3:
        raise HTTPException(status_code=400, detail="O usuário deve ter pelo menos 3 caracteres.")
    if " " in uname:
        raise HTTPException(status_code=400, detail="O nome de usuário não pode conter espaços.")
    _validate_password_policy(payload.password, "A senha")

    if db.query(User).filter(User.username == uname).first():
        auth_rate_limiter.record(rl_reg_key, window_seconds=window_seconds)
        raise HTTPException(status_code=400, detail=f"Usuário '{uname}' já está cadastrado.")

    email_clean = (payload.email or "").strip().lower() or None
    if email_clean and db.query(User).filter(User.email == email_clean).first():
        auth_rate_limiter.record(rl_reg_key, window_seconds=window_seconds)
        raise HTTPException(status_code=400, detail=f"E-mail '{email_clean}' já está em uso.")

    is_first_user = total_users == 0
    role = "admin" if is_first_user else "operador"

    new_user = User(
        username=uname,
        email=email_clean,
        full_name=(payload.full_name or "").strip() or None,
        password_hash=hash_password(payload.password),
        role=role,
        is_active=1,
        token_version=1,
        last_login_at=datetime.datetime.now(datetime.UTC),
    )
    db.add(new_user)
    db.flush()
    try:
        token = _issue_user_token(new_user, expires_minutes=1440)
    except SecretConfigurationError as exc:
        db.rollback()
        logger.error("Falha de configuração de segurança ao assinar token no cadastro: %s", exc)
        raise HTTPException(status_code=503, detail=_SECRET_CONFIG_HTTP_DETAIL) from exc

    AuditService.record(
        db,
        action="auth.register",
        entity_type="user",
        entity_id=new_user.id,
        current_user=new_user,
        summary=f"Auto-cadastro realizado para '{new_user.username}' ({role}).",
        details={"role": role, "is_first_user": is_first_user},
        status="success",
        ip_address=ip_addr,
        commit=False,
    )
    db.commit()
    auth_rate_limiter.record(rl_reg_key, window_seconds=window_seconds)
    new_user = db.query(User).options(selectinload(User.client_links)).filter(User.id == new_user.id).first()

    _set_auth_cookie(response, request, token, max_age=86400)
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=86400,
        user=UserResponse.model_validate(new_user),
    )


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)):
    """Retorna os dados do operador autenticado."""
    return current_user


@router.post("/logout")
def logout_session(request: Request, response: Response):
    """Encerra a sessão Web atual removendo o cookie `HttpOnly` (`nfse_session`), com proteção anti-CSRF."""
    if (request.cookies.get(AUTH_COOKIE_NAME) or "").strip() and not (
        request.headers.get("x-requested-with") or ""
    ).strip():
        raise HTTPException(
            status_code=403,
            detail="Cabeçalho anti-CSRF (X-Requested-With) obrigatório para encerrar sessão via cookie.",
        )
    _clear_auth_cookie(response, request)
    return {"message": "Sessão encerrada com sucesso."}


@router.post("/logout-all")
def logout_all_sessions(
    request: Request,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Revoga imediatamente todos os tokens JWT ativos do operador autenticado e limpa o cookie HttpOnly."""
    current_user.token_version = int(getattr(current_user, "token_version", None) or 1) + 1
    db.add(current_user)
    AuditService.record(
        db,
        action="auth.logout_all",
        entity_type="user",
        entity_id=current_user.id,
        current_user=current_user,
        summary=f"Todas as sessões JWT de '{current_user.username}' foram revogadas.",
        status="success",
        ip_address=get_client_ip(request),
        commit=False,
    )
    db.commit()
    _clear_auth_cookie(response, request)
    return {"message": "Todas as sessões ativas foram encerradas com sucesso."}


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Altera a senha do próprio operador autenticado e revoga tokens anteriores."""
    ip_addr = get_client_ip(request)
    if not verify_password(payload.current_password, current_user.password_hash):
        AuditService.record(
            db,
            action="auth.change_password",
            entity_type="user",
            entity_id=current_user.id,
            current_user=current_user,
            summary=f"Tentativa recusada de alteração de senha para '{current_user.username}'.",
            details={"reason": "invalid_current_password"},
            status="denied",
            ip_address=ip_addr,
            commit=True,
        )
        raise HTTPException(status_code=400, detail="Senha atual incorreta.")
    _validate_password_policy(payload.new_password, "A nova senha")

    current_user.password_hash = hash_password(payload.new_password)
    current_user.token_version = int(getattr(current_user, "token_version", None) or 1) + 1
    try:
        new_token = _issue_user_token(current_user, expires_minutes=1440)
    except SecretConfigurationError as exc:
        db.rollback()
        logger.error("Falha de configuração de segurança ao reemitir token na troca de senha: %s", exc)
        raise HTTPException(status_code=503, detail=_SECRET_CONFIG_HTTP_DETAIL) from exc

    db.add(current_user)
    AuditService.record(
        db,
        action="auth.change_password",
        entity_type="user",
        entity_id=current_user.id,
        current_user=current_user,
        summary=f"Senha alterada pelo usuário '{current_user.username}' (sessões anteriores revogadas).",
        details={"self_service": True, "tokens_revoked": True},
        status="success",
        ip_address=ip_addr,
        commit=False,
    )
    db.commit()
    _set_auth_cookie(response, request, new_token, max_age=86400)
    return {
        "message": "Senha alterada com sucesso.",
        "access_token": new_token,
        "token_type": "bearer",
    }


@router.get("/users", response_model=List[UserResponse])
def list_users(
    _admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    """Lista todos os operadores cadastrados (restrito a administradores)."""
    return db.query(User).options(selectinload(User.client_links)).order_by(User.id.asc()).all()


@router.post("/users", response_model=UserResponse)
def create_user(
    payload: UserCreate,
    request: Request,
    admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    """Cria um novo operador (restrito a administradores)."""
    uname = (payload.username or "").strip()
    if len(uname) < 3:
        raise HTTPException(status_code=400, detail="O usuário deve ter pelo menos 3 caracteres.")
    if " " in uname:
        raise HTTPException(status_code=400, detail="O nome de usuário não pode conter espaços.")
    _validate_password_policy(payload.password, "A senha")
    if db.query(User).filter(User.username == uname).first():
        raise HTTPException(status_code=400, detail=f"Username '{uname}' já está em uso.")

    email_clean = (payload.email or "").strip().lower() or None
    if email_clean and db.query(User).filter(User.email == email_clean).first():
        raise HTTPException(status_code=400, detail=f"E-mail '{email_clean}' já está em uso.")

    new_user = User(
        username=uname,
        email=email_clean,
        full_name=(payload.full_name or "").strip() or None,
        password_hash=hash_password(payload.password),
        role=payload.role or "operador",
        is_active=1,
    )
    db.add(new_user)
    db.flush()
    synced_ids: List[int] = []
    if new_user.role != "admin":
        if payload.client_links is not None:
            synced_ids = sync_user_clients(db, new_user.id, client_links=payload.client_links)
        elif payload.client_ids is not None:
            synced_ids = sync_user_clients(db, new_user.id, client_ids=payload.client_ids, access_level="operator")

    AuditService.record(
        db,
        action="auth.user_create",
        entity_type="user",
        entity_id=new_user.id,
        current_user=admin,
        summary=f"Usuário '{new_user.username}' ({new_user.role}) criado por '{admin.username}'.",
        details={
            "target_username": new_user.username,
            "role": new_user.role,
            "client_ids": synced_ids,
            "client_links": [
                {"client_id": link.client_id, "access_level": link.access_level}
                for link in (payload.client_links or [])
            ]
            if payload.client_links is not None
            else None,
        },
        status="success",
        ip_address=get_client_ip(request),
        commit=False,
    )
    db.commit()
    return (
        db.query(User)
        .options(selectinload(User.client_links))
        .filter(User.id == new_user.id)
        .first()
    )


@router.patch("/users/{user_id}", response_model=UserResponse)
def update_user(
    user_id: int,
    payload: UserUpdate,
    request: Request,
    admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    """Atualiza dados, papel, status ativo ou senha de um operador (restrito a administradores)."""
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="Usuário não encontrado.")

    if target.id == admin.id:
        if payload.is_active is not None and payload.is_active == 0:
            raise HTTPException(status_code=400, detail="Não é permitido desativar o próprio usuário autenticado.")
        if payload.role is not None and payload.role != "admin":
            raise HTTPException(status_code=400, detail="Não é permitido rebaixar o próprio perfil para operador.")

    will_deactivate = payload.is_active is not None and payload.is_active == 0
    will_demote = payload.role is not None and payload.role != "admin"
    if target.role == "admin" and target.is_active == 1 and (will_deactivate or will_demote):
        other_active_admins = (
            db.query(User)
            .filter(User.id != target.id, User.role == "admin", User.is_active == 1)
            .count()
        )
        if other_active_admins == 0:
            raise HTTPException(
                status_code=400,
                detail="Não é permitido desativar ou rebaixar o último administrador ativo do sistema.",
            )

    fields_set = payload.model_fields_set
    if "email" in fields_set:
        email_clean = (payload.email or "").strip().lower() or None
        if email_clean:
            conflict = db.query(User).filter(User.email == email_clean, User.id != target.id).first()
            if conflict:
                raise HTTPException(status_code=400, detail=f"E-mail '{email_clean}' já está em uso.")
        target.email = email_clean

    if "full_name" in fields_set:
        target.full_name = (payload.full_name or "").strip() or None

    revoke_tokens = False
    if payload.role is not None and payload.role != target.role:
        target.role = payload.role
        revoke_tokens = True

    if payload.is_active is not None and int(payload.is_active) != int(target.is_active or 0):
        target.is_active = int(payload.is_active)
        if target.is_active == 0:
            revoke_tokens = True

    if payload.password is not None:
        _validate_password_policy(payload.password, "A senha")
        target.password_hash = hash_password(payload.password)
        revoke_tokens = True

    if revoke_tokens:
        target.token_version = int(getattr(target, "token_version", None) or 1) + 1

    if target.role != "admin":
        if payload.client_links is not None:
            sync_user_clients(db, target.id, client_links=payload.client_links)
        elif payload.client_ids is not None:
            sync_user_clients(db, target.id, client_ids=payload.client_ids, access_level="operator")
    elif payload.role == "admin":
        sync_user_clients(db, target.id, [], access_level="operator")

    db.add(target)
    AuditService.record(
        db,
        action="auth.user_update",
        entity_type="user",
        entity_id=target.id,
        current_user=admin,
        summary=f"Usuário '{target.username}' atualizado por '{admin.username}'.",
        details={
            "target_username": target.username,
            "changed_fields": sorted(fields_set),
            "role": target.role,
            "is_active": target.is_active,
            "password_reset": payload.password is not None,
        },
        status="success",
        ip_address=get_client_ip(request),
        commit=False,
    )
    db.commit()
    return (
        db.query(User)
        .options(selectinload(User.client_links))
        .filter(User.id == target.id)
        .first()
    )


@router.delete("/users/{user_id}")
def delete_user(
    user_id: int,
    request: Request,
    admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    """Remove um operador (restrito a administradores)."""
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="Usuário não encontrado.")
    if target.id == admin.id:
        raise HTTPException(status_code=400, detail="Não é permitido excluir o próprio usuário autenticado.")

    target_id = target.id
    target_username = target.username
    target_role = target.role

    db.delete(target)
    AuditService.record(
        db,
        action="auth.user_delete",
        entity_type="user",
        entity_id=target_id,
        current_user=admin,
        summary=f"Usuário '{target_username}' removido por '{admin.username}'.",
        details={"target_username": target_username, "target_role": target_role},
        status="success",
        ip_address=get_client_ip(request),
        commit=False,
    )
    db.commit()
    return {"message": "Usuário removido com sucesso."}


@router.get("/sessions")
def list_active_sessions(
    request: Request,
    authorization: Optional[str] = Header(None),
    include_revoked: bool = False,
    admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    """Lista sessões e dispositivos conectados (restrito a administradores)."""
    current_jti: Optional[str] = None
    raw_token: Optional[str] = None
    if authorization and authorization.lower().startswith("bearer "):
        raw_token = authorization.split(" ", 1)[1].strip()
    elif request is not None:
        raw_token = (request.cookies.get(AUTH_COOKIE_NAME) or "").strip() or None
    if raw_token:
        p = verify_access_token(raw_token)
        if p and p.get("jti"):
            current_jti = str(p["jti"])

    q = db.query(UserSession).options(selectinload(UserSession.user))
    if not include_revoked:
        q = q.filter(UserSession.is_revoked == 0)
    rows = q.order_by(UserSession.last_seen_at.desc()).limit(100).all()

    items = []
    for s in rows:
        u = s.user
        items.append(
            {
                "id": s.id,
                "user_id": s.user_id,
                "username": u.username if u else "-",
                "full_name": (u.full_name or u.username) if u else "-",
                "role": u.role if u else "-",
                "device_label": s.device_label or "Navegador",
                "ip_address": s.ip_address or "-",
                "is_revoked": bool(s.is_revoked),
                "is_current": bool(current_jti and s.jti == current_jti),
                "created_at": s.created_at.isoformat() if s.created_at else None,
                "last_seen_at": s.last_seen_at.isoformat() if s.last_seen_at else None,
                "revoked_at": s.revoked_at.isoformat() if s.revoked_at else None,
            }
        )
    return {"items": items, "total": len(items)}


@router.delete("/sessions/{session_id}")
def revoke_session(
    session_id: int,
    request: Request,
    admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    """Encerra imediatamente uma sessão/dispositivo específico (restrito a administradores)."""
    sess = db.query(UserSession).filter(UserSession.id == session_id).first()
    if not sess:
        raise HTTPException(status_code=404, detail="Sessão não encontrada.")
    sess.is_revoked = 1
    sess.revoked_at = datetime.datetime.now(datetime.UTC)
    db.add(sess)
    AuditService.record(
        db,
        action="auth.session_revoke",
        entity_type="user",
        entity_id=sess.user_id,
        current_user=admin,
        summary=f"Sessão #{sess.id} ({sess.device_label or 'dispositivo'}) encerrada por '{admin.username}'.",
        details={"session_id": sess.id, "ip_address": sess.ip_address},
        status="success",
        ip_address=get_client_ip(request),
        commit=False,
    )
    db.commit()
    return {"message": "Sessão encerrada com sucesso.", "session_id": session_id}
