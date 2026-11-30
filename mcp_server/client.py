"""Cliente HTTP assíncrono autenticado para a API REST do NFSe Manager Pro."""

from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

import httpx

from mcp_server.config import McpSettings, sanitize_payload


class NfseApiError(RuntimeError):
    """Erro estruturado retornado ao chamar a API REST do NFSe Manager."""

    def __init__(self, message: str, *, status_code: Optional[int] = None, detail: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail


class NfseApiClient:
    """Encapsula chamadas HTTP autenticadas com renovação automática de JWT."""

    def __init__(
        self,
        settings: McpSettings,
        *,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ):
        self.settings = settings
        self._transport = transport
        self._cached_token: Optional[str] = settings.token
        self._auth_lock = asyncio.Lock()

    def _build_client(self) -> httpx.AsyncClient:
        kwargs: Dict[str, Any] = {
            "base_url": self.settings.api_url,
            "timeout": self.settings.timeout,
            "follow_redirects": True,
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        else:
            kwargs["verify"] = self.settings.verify_ssl
        return httpx.AsyncClient(**kwargs)

    @staticmethod
    def _extract_error_detail(response: httpx.Response) -> Any:
        try:
            payload = sanitize_payload(response.json())
            if isinstance(payload, dict) and "detail" in payload:
                return payload["detail"]
            return payload
        except Exception:
            text = (response.text or "").strip()
            return text[:400] if text else response.reason_phrase

    async def _authenticate(
        self,
        client: httpx.AsyncClient,
        *,
        force_refresh: bool = False,
        failed_token: Optional[str] = None,
    ) -> str:
        async with self._auth_lock:
            if self._cached_token and (
                not force_refresh or (failed_token is not None and self._cached_token != failed_token)
            ):
                return self._cached_token

            if self.settings.token and not (self.settings.username and self.settings.password):
                if force_refresh:
                    raise NfseApiError(
                        "Token JWT (NFSE_MCP_TOKEN) expirado ou inválido. Gere um novo token ou configure NFSE_MCP_USERNAME e NFSE_MCP_PASSWORD.",
                        status_code=401,
                    )
                self._cached_token = self.settings.token
                return self._cached_token

            if not (self.settings.username and self.settings.password):
                raise NfseApiError(
                    "Credenciais MCP não configuradas. Defina NFSE_MCP_TOKEN ou NFSE_MCP_USERNAME + NFSE_MCP_PASSWORD.",
                    status_code=401,
                )

            try:
                resp = await client.post(
                    "/api/auth/login",
                    json={
                        "username": self.settings.username,
                        "password": self.settings.password,
                    },
                )
            except httpx.HTTPError as exc:
                raise NfseApiError(
                    f"Não foi possível conectar ao servidor NFSe Manager em {self.settings.api_url}: {exc}"
                ) from exc

            if resp.status_code != 200:
                detail = self._extract_error_detail(resp)
                raise NfseApiError(
                    f"Falha ao autenticar usuário MCP '{self.settings.username}' (HTTP {resp.status_code}): {detail}",
                    status_code=resp.status_code,
                    detail=detail,
                )

            data = resp.json()
            token = (data.get("access_token") or "").strip()
            if not token:
                raise NfseApiError("Resposta de login não retornou access_token válido.", status_code=502)

            self._cached_token = token
            return token

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        require_auth: bool = True,
    ) -> Any:
        """Executa requisição HTTP à API, renovando o JWT uma vez em caso de HTTP 401."""
        clean_params = {k: v for k, v in (params or {}).items() if v is not None}

        async with self._build_client() as client:
            headers: Dict[str, str] = {"Accept": "application/json"}
            if require_auth:
                token = await self._authenticate(client, force_refresh=False)
                headers["Authorization"] = f"Bearer {token}"

            try:
                resp = await client.request(
                    method.upper(),
                    path,
                    params=clean_params or None,
                    json=json_body,
                    headers=headers,
                )
            except httpx.HTTPError as exc:
                raise NfseApiError(
                    f"Erro de comunicação com {self.settings.api_url}{path}: {exc}"
                ) from exc

            if resp.status_code == 401 and require_auth and self.settings.username and self.settings.password:
                token = await self._authenticate(client, force_refresh=True, failed_token=token)
                headers["Authorization"] = f"Bearer {token}"
                try:
                    resp = await client.request(
                        method.upper(),
                        path,
                        params=clean_params or None,
                        json=json_body,
                        headers=headers,
                    )
                except httpx.HTTPError as exc:
                    raise NfseApiError(
                        f"Erro de comunicação após renovação de token em {self.settings.api_url}{path}: {exc}"
                    ) from exc

            if resp.status_code >= 400:
                detail = self._extract_error_detail(resp)
                raise NfseApiError(
                    f"API retornou HTTP {resp.status_code} em {method.upper()} {path}: {detail}",
                    status_code=resp.status_code,
                    detail=detail,
                )

            if not resp.content:
                return {"ok": True}

            try:
                return sanitize_payload(resp.json())
            except Exception:
                return {"raw": (resp.text or "")[:4000]}

    async def get(
        self,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        require_auth: bool = True,
    ) -> Any:
        return await self.request("GET", path, params=params, require_auth=require_auth)

    async def post(
        self,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        require_auth: bool = True,
    ) -> Any:
        return await self.request("POST", path, params=params, json_body=json_body, require_auth=require_auth)
