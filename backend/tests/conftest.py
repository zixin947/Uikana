from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.dependencies import get_store
from app.main import app
from app.services.extensions import ExtensionRegistryService
from app.store import LocalStore


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def local_store(tmp_path: Path) -> AsyncIterator[LocalStore]:
    store = LocalStore(tmp_path / "data")
    await store.initialize()
    await ExtensionRegistryService(store).initialize()
    yield store


@pytest.fixture
def api_client(local_store: LocalStore) -> Iterator[AsyncClient]:
    app.dependency_overrides[get_store] = lambda: local_store
    yield AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    app.dependency_overrides.clear()
