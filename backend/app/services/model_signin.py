"""浏览器授权与钥匙串凭据由本机业务服务管理。"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
from dataclasses import dataclass
from time import time
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import httpx
import jwt

from app.config import get_config
from app.errors import ApiError
from app.services.keychain import KeychainError, MacOSKeychain
from app.services.network_proxy import NetworkProxy
from app.store import JsonObject, LocalStore

_ISSUER = "https://auth.openai.com"
_RESOURCE = "https://api.openai.com/v1"
_SCOPE = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
_REQUIRED_SCOPE = "chatgpt.tokens.use.direct"
_CALLBACK = "/auth/callback"
_ATTEMPT_SECONDS = 300


@dataclass
class LoginAttempt:
    store: LocalStore
    state: str
    nonce: str
    verifier: str
    redirect: str
    account: JsonObject
    server: asyncio.Server | None = None
    timeout: asyncio.TimerHandle | None = None
    consumed: bool = False

    def close(self) -> None:
        if self.timeout:
            self.timeout.cancel()
        if self.server:
            self.server.close()


_attempts: dict[LocalStore, LoginAttempt] = {}
_outcomes: dict[LocalStore, str] = {}
_token_locks: dict[LocalStore, asyncio.Lock] = {}


async def exchange(
    store: LocalStore,
    url: str,
    data: dict[str, str] | None = None,
    *,
    bearer: str = "",
) -> JsonObject:
    proxy = await NetworkProxy(store).route(url)
    try:
        async with httpx.AsyncClient(
            proxy=proxy, timeout=15, trust_env=False, follow_redirects=False
        ) as client:
            response = (
                await client.post(
                    url, data=data, headers={"Accept": "application/json"}
                )
                if data is not None
                else await client.get(
                    url, headers={"Authorization": f"Bearer {bearer}"} if bearer else {}
                )
            )
            response.raise_for_status()
            payload = response.json()
            if isinstance(payload, dict):
                return payload
    except (httpx.HTTPError, ValueError, RecursionError):
        pass
    raise ApiError(502, "model_signin_exchange", "账号授权服务未返回有效响应。")


class ChatGPTSignIn:
    def __init__(self, store: LocalStore) -> None:
        self.store = store
        # 槽位按应用数据目录隔离，开发实例与主实例的授权相互独立。
        profile = hashlib.sha256(str(store.data_dir.resolve()).encode()).hexdigest()[
            :20
        ]
        self.secrets = MacOSKeychain(
            get_config().keychain_service, "chatgpt-" + profile
        )
        self.token_lock = _token_locks.setdefault(store, asyncio.Lock())

    async def _account(self) -> JsonObject:
        saved = await self.secrets.get()
        if not saved:
            return {}
        try:
            decoded = json.loads(saved)
            return decoded if isinstance(decoded, dict) else {}
        except ValueError:
            return {}

    async def configured(self) -> bool:
        account = await self._account()
        return bool(
            account.get("accessToken") and _REQUIRED_SCOPE in account.get("scopes", [])
        )

    async def status(self) -> JsonObject:
        return {
            "connected": await self.configured(),
            "state": _outcomes.get(self.store, "idle"),
        }

    def _finish(self, attempt: LoginAttempt, result: str) -> None:
        if _attempts.get(self.store) is not attempt:
            return
        attempt.close()
        _attempts.pop(self.store, None)
        _outcomes[self.store] = result

    async def start(self) -> str:
        if _attempts.get(self.store) is not None:
            raise ApiError(409, "signin_running", "已有授权窗口，请完成或取消。")
        account = await self._account()
        async with self.store.transaction():
            host = self.store.read_json("models/host.json", {})
            host_id = host.get("id") if isinstance(host, dict) else None
            if not isinstance(host_id, str):
                host_id = "host_" + uuid4().hex
                self.store.write_json("models/host.json", {"id": host_id})
        if self.store in _attempts:
            raise ApiError(409, "signin_running", "已有授权窗口，请完成或取消。")
        attempt = LoginAttempt(
            self.store,
            secrets.token_urlsafe(32),
            secrets.token_urlsafe(32),
            secrets.token_urlsafe(48),
            "",
            account,
        )
        _attempts[self.store] = attempt
        try:

            async def callback(
                reader: asyncio.StreamReader, writer: asyncio.StreamWriter
            ) -> None:
                await self._callback(attempt, reader, writer)

            server = await asyncio.start_server(callback, "127.0.0.1", 0, limit=16384)
            attempt.server = server
            attempt.redirect = (
                f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}{_CALLBACK}"
            )
            attempt.timeout = asyncio.get_running_loop().call_later(
                _ATTEMPT_SECONDS, self._finish, attempt, "expired"
            )
            _outcomes[self.store] = "pending"
        except BaseException:
            self._finish(attempt, "failed")
            raise
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(attempt.verifier.encode()).digest()
        )
        client_id = account.get("clientId")
        params = {
            "client_id": client_id or "dynamic_agent_client",
            "response_type": "code",
            "redirect_uri": attempt.redirect,
            "scope": _SCOPE,
            "resource": _RESOURCE,
            "state": attempt.state,
            "nonce": attempt.nonce,
            "code_challenge": challenge.decode().rstrip("="),
            "code_challenge_method": "S256",
        }
        if not client_id:
            params.update(agent_name_hint="Uikana", ext_agent_host_id=host_id)
        return _ISSUER + "/api/accounts/authorize?" + urlencode(params)

    async def _callback(
        self,
        attempt: LoginAttempt,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        label = "此地址仅用于本次 Uikana 账号授权。"
        status = "400 Bad Request"
        try:
            data = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=4)
            method, target, _ = data.split(b"\r\n", 1)[0].decode("ascii").split()
            parsed = urlsplit(target)
            args = parse_qs(parsed.query, max_num_fields=16)
            provided_state = args.get("state", [])
            if (
                method != "GET"
                or parsed.scheme
                or parsed.netloc
                or parsed.path != _CALLBACK
                or attempt.consumed
                or _attempts.get(self.store) is not attempt
                or len(provided_state) != 1
                or not secrets.compare_digest(provided_state[0], attempt.state)
            ):
                return
            attempt.consumed = True
            if args.get("error"):
                self._finish(attempt, "declined")
                label = "授权已取消，可以返回 Uikana。"
            else:
                await self._accept(attempt, args)
                self._finish(attempt, "connected")
                label = "账号授权已完成，可以回到 Uikana。"
            status = "200 OK"
        except (
            asyncio.LimitOverrunError,
            asyncio.IncompleteReadError,
            TimeoutError,
            ValueError,
            OSError,
            ApiError,
            jwt.PyJWTError,
            KeychainError,
        ):
            if attempt.consumed:
                self._finish(attempt, "failed")
                label = "授权未完成，请回到 Uikana 查看状态。"
        finally:
            content = (
                "<!doctype html><meta charset=utf-8><p>" + label + "</p>"
            ).encode()
            try:
                headers = (
                    f"HTTP/1.1 {status}\r\nContent-Type: text/html; charset=utf-8\r\n"
                    "Referrer-Policy: no-referrer\r\nCache-Control: no-store\r\n"
                    f"Connection: close\r\nContent-Length: {len(content)}\r\n\r\n"
                )
                writer.write(headers.encode() + content)
                await writer.drain()
            except ConnectionError:
                pass
            finally:
                writer.close()

    async def _accept(self, attempt: LoginAttempt, args: dict[str, list[str]]) -> None:
        expected = attempt.account.get("clientId")
        issued = args.get("client_id", [])
        codes = args.get("code", [])
        client_id = expected or (issued[0] if len(issued) == 1 else "")
        if (
            not isinstance(client_id, str)
            or not re.fullmatch(r"oaiapp_[A-Za-z0-9_-]{5,180}", client_id)
            or (issued and issued != [client_id])
            or len(codes) != 1
        ):
            raise ApiError(400, "model_signin_callback", "账号回调无效。")
        reply = await exchange(
            self.store,
            _ISSUER + "/api/accounts/oauth/token",
            {
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": codes[0],
                "code_verifier": attempt.verifier,
                "redirect_uri": attempt.redirect,
                "resource": _RESOURCE,
            },
        )
        id_token = reply.get("id_token")
        if not isinstance(id_token, str) or len(id_token) > 32768:
            raise ApiError(400, "model_signin_identity", "授权方未返回身份信息。")
        header = jwt.get_unverified_header(id_token)
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
            raise ApiError(400, "model_signin_identity", "账号身份签名无效。")
        jwks = await exchange(self.store, _ISSUER + "/.well-known/jwks.json")
        keys = jwks.get("keys")
        entry = (
            next(
                (
                    key
                    for key in keys
                    if isinstance(key, dict) and key.get("kid") == header["kid"]
                ),
                None,
            )
            if isinstance(keys, list)
            else None
        )
        if entry is None:
            raise ApiError(400, "model_signin_identity", "账号身份签名无效。")
        identity = jwt.decode(
            id_token,
            jwt.PyJWK.from_dict(entry).key,
            algorithms=["RS256"],
            issuer=_ISSUER,
            audience=client_id,
            options={"require": ["exp", "sub", "nonce", "iat"]},
        )
        if identity["nonce"] != attempt.nonce or (
            attempt.account and identity["sub"] != attempt.account.get("subject")
        ):
            raise ApiError(400, "model_signin_identity", "账号与此次授权不符。")
        updated = self._tokens(
            reply, {"clientId": client_id, "subject": identity["sub"]}
        )
        async with self.token_lock:
            if _attempts.get(self.store) is not attempt:
                raise ApiError(409, "model_signin_cancelled", "授权已取消或过期。")
            await self.secrets.set(json.dumps(updated, separators=(",", ":")))

    @staticmethod
    def _tokens(reply: JsonObject, account: JsonObject) -> JsonObject:
        access = reply.get("access_token")
        lifetime = reply.get("expires_in")
        scope = reply.get("scope")
        scopes = scope.split() if isinstance(scope, str) else account.get("scopes", [])
        refresh = reply.get("refresh_token") or account.get("refreshToken")
        if (
            not isinstance(access, str)
            or not access
            or len(access) > 32768
            or type(lifetime) is not int
            or not 0 < lifetime <= 86_400
            or not isinstance(scopes, list)
            or _REQUIRED_SCOPE not in scopes
            or not isinstance(refresh, str)
            or not refresh
            or len(refresh) > 32768
        ):
            raise ApiError(
                400, "model_signin_scope", "请授予 ChatGPT 套餐模型调用权限。"
            )
        return {
            **account,
            "accessToken": access,
            "refreshToken": refresh,
            "expiresAt": int(time()) + lifetime,
            "scopes": scopes,
        }

    async def token(self) -> str:
        async with self.token_lock:
            account = await self._account()
            if not account or _REQUIRED_SCOPE not in account.get("scopes", []):
                return ""
            if account.get("expiresAt", 0) > time() + 45:
                return str(account["accessToken"])
            reply = await exchange(
                self.store,
                _ISSUER + "/api/accounts/oauth/token",
                {
                    "grant_type": "refresh_token",
                    "client_id": str(account["clientId"]),
                    "refresh_token": str(account["refreshToken"]),
                    "resource": _RESOURCE,
                },
            )
            updated = self._tokens(reply, account)
            await self.secrets.set(json.dumps(updated, separators=(",", ":")))
            return str(updated["accessToken"])

    async def forget(self, *, logout: bool) -> None:
        if attempt := _attempts.get(self.store):
            self._finish(attempt, "cancelled")
        if logout:
            async with self.token_lock:
                await self.secrets.delete()
            _outcomes[self.store] = "idle"


_device_tasks: dict[LocalStore, asyncio.Task[None]] = {}
_device_states: dict[LocalStore, str] = {}


class CopilotSignIn:
    def __init__(self, store: LocalStore) -> None:
        self.store = store
        profile = hashlib.sha256(str(store.data_dir.resolve()).encode()).hexdigest()[
            :20
        ]
        self.secrets = MacOSKeychain(
            get_config().keychain_service, "copilot-" + profile
        )
        self.client_id = os.getenv("UIKANA_COPILOT_CLIENT_ID", "").strip()

    async def status(self) -> JsonObject:
        return {
            "ready": bool(self.client_id),
            "connected": bool(await self.secrets.get()),
            "state": _device_states.get(self.store, "idle"),
        }

    async def start(self) -> JsonObject:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{4,150}", self.client_id):
            raise ApiError(
                409,
                "copilot_app_missing",
                "请先配置启用了设备授权的 GitHub OAuth 应用。",
            )
        if self.store in _device_tasks:
            raise ApiError(409, "signin_running", "已有授权窗口，请完成或取消。")
        reply = await exchange(
            self.store,
            "https://github.com/login/device/code",
            {"client_id": self.client_id},
        )
        code, url, secret = (
            reply.get("user_code"),
            reply.get("verification_uri"),
            reply.get("device_code"),
        )
        lifetime, interval = reply.get("expires_in"), reply.get("interval")
        if (
            not isinstance(code, str)
            or not re.fullmatch(r"[A-Z0-9-]{6,20}", code)
            or url != "https://github.com/login/device"
            or not isinstance(secret, str)
            or len(secret) > 512
            or type(lifetime) is not int
            or not 1 <= lifetime <= 3600
            or type(interval) is not int
            or not 1 <= interval <= 60
        ):
            raise ApiError(
                502, "copilot_device_failed", "GitHub 未返回有效的设备授权码。"
            )
        if self.store in _device_tasks:
            raise ApiError(409, "signin_running", "已有授权窗口，请完成或取消。")
        _device_states[self.store] = "pending"
        _device_tasks[self.store] = asyncio.create_task(
            self._poll(secret, lifetime, interval)
        )
        return {"url": url, "userCode": code, "expiresIn": lifetime}

    async def _poll(self, device: str, lifetime: int, interval: int) -> None:
        try:
            deadline = asyncio.get_running_loop().time() + lifetime
            while asyncio.get_running_loop().time() + interval <= deadline:
                await asyncio.sleep(interval)
                reply = await exchange(
                    self.store,
                    "https://github.com/login/oauth/access_token",
                    {
                        "client_id": self.client_id,
                        "device_code": device,
                        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                    },
                )
                token = reply.get("access_token")
                if (
                    isinstance(token, str)
                    and 1 <= len(token) <= 4096
                    and reply.get("token_type") == "bearer"
                ):
                    profile = await exchange(
                        self.store, "https://api.github.com/user", bearer=token
                    )
                    if type(profile.get("id")) is not int:
                        break
                    await self.secrets.set(
                        json.dumps({"accessToken": token, "userId": profile["id"]})
                    )
                    _device_states[self.store] = "connected"
                    return
                error = reply.get("error")
                if error == "slow_down":
                    interval += 5
                elif error != "authorization_pending":
                    _device_states[self.store] = (
                        "declined" if error == "access_denied" else "failed"
                    )
                    return
            _device_states[self.store] = "expired"
        except asyncio.CancelledError:
            _device_states[self.store] = "cancelled"
        except (ApiError, KeychainError):
            _device_states[self.store] = "failed"
        finally:
            if _device_tasks.get(self.store) is asyncio.current_task():
                _device_tasks.pop(self.store, None)

    async def forget(self, *, logout: bool) -> None:
        if task := _device_tasks.get(self.store):
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if logout:
            await self.secrets.delete()
            _device_states[self.store] = "idle"
