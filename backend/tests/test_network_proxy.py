import asyncio
from pathlib import Path

import httpx
import pytest

from app.dependencies import get_settings_service, get_store
from app.main import app
from app.services.keychain import MacOSKeychain
from app.services.network_proxy import NetworkProxy, ProxySettings
from app.services.settings import SettingsFile, SettingsService
from app.store import LocalStore


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_saved_routes_and_extension_boundary(tmp_path: Path) -> None:
    network = NetworkProxy(LocalStore(tmp_path))
    assert network.load().mode == "system"
    settings = await network.save(
        ProxySettings(
            mode="manual", address="http://127.0.0.1:8500/", bypass=" .local.test "
        )
    )
    assert NetworkProxy(LocalStore(tmp_path)).load() == settings
    assert await network.route("https://provider.test/v1") == "http://127.0.0.1:8500"
    assert await network.route("https://dept.local.test/") is None
    assert await network.route("http://[::ffff:127.0.0.1]:8000/") is None
    env = network.extension_environment({"http_proxy": "wrong", "X": "keep"})
    assert env["http_proxy"] == env["HTTP_PROXY"] == settings.address
    assert env["X"] == "keep"
    await network.save(ProxySettings(mode="direct"))
    assert await network.route("https://provider.test/v1") is None
    assert network.extension_environment({"HTTPS_PROXY": "wrong"})["HTTPS_PROXY"] == ""


@pytest.mark.anyio
async def test_connection_check_uses_unsaved_proxy_without_provider_key(
    tmp_path: Path,
) -> None:
    requests: list[bytes] = []

    async def respond(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        requests.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(
            b"HTTP/1.1 401 Unauthorized\r\n"
            b"Content-Length: 0\r\nConnection: close\r\n\r\n"
        )
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    async with await asyncio.start_server(respond, "127.0.0.1", 0) as proxy:
        socket = proxy.sockets[0]
        address = f"http://127.0.0.1:{socket.getsockname()[1]}"
        store = LocalStore(tmp_path)
        app.dependency_overrides[get_store] = lambda: store
        app.dependency_overrides[get_settings_service] = lambda: SettingsService(
            tmp_path / "settings.json",
            MacOSKeychain("uikana-test", "unused"),
            SettingsFile(baseUrl="http://fixture.test/v1"),
        )
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://local"
            ) as client:
                payload = {"mode": "manual", "address": address}
                tested = await client.post("/api/v1/network/proxy/check", json=payload)
                assert tested.status_code == 200
                assert tested.json()["proxied"] and tested.json()["reachable"]
                assert tested.json()["status"] == 401
                current = await client.get("/api/v1/network/proxy")
                assert current.json()["mode"] == "system"
                invalid = await client.put(
                    "/api/v1/network/proxy",
                    json={
                        "mode": "manual",
                        "address": "http://user:password@127.0.0.1:88",
                    },
                )
                assert invalid.status_code == 400
                saved = await client.put("/api/v1/network/proxy", json=payload)
                assert saved.status_code == 200 and saved.json()["address"] == address
            assert len(requests) == 1
            assert requests[0].startswith(b"GET http://fixture.test/v1/models HTTP/")
            assert b"authorization:" not in requests[0].lower()
        finally:
            app.dependency_overrides.pop(get_store, None)
            app.dependency_overrides.pop(get_settings_service, None)
