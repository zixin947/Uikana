import asyncio
from typing import Protocol


class ApiKeyStore(Protocol):
    async def get(self) -> str | None: ...

    async def set(self, api_key: str) -> None: ...

    async def delete(self) -> None: ...


class McpSecretStore(Protocol):
    async def get(self, account: str) -> str | None: ...

    async def set(self, account: str, value: str) -> None: ...

    async def delete(self, account: str) -> None: ...


class KeychainError(RuntimeError):
    """macOS Keychain 操作失败。"""


class MacOSKeychain:
    def __init__(self, service: str, account: str) -> None:
        self._service = service
        self._account = account

    async def _run(self, *arguments: str) -> tuple[int, str]:
        try:
            process = await asyncio.create_subprocess_exec(
                "security",
                *arguments,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as error:
            raise KeychainError("当前系统不支持 macOS Keychain。") from error

        stdout, _stderr = await process.communicate()
        return process.returncode or 0, stdout.decode().strip()

    async def get(self) -> str | None:
        code, value = await self._run(
            "find-generic-password",
            "-s",
            self._service,
            "-a",
            self._account,
            "-w",
        )
        if code == 44:
            return None
        if code != 0:
            raise KeychainError("读取 API Key 失败。")
        return value or None

    async def set(self, api_key: str) -> None:
        code, _value = await self._run(
            "add-generic-password",
            "-U",
            "-s",
            self._service,
            "-a",
            self._account,
            "-w",
            api_key,
        )
        if code != 0:
            raise KeychainError("保存 API Key 失败。")

    async def delete(self) -> None:
        code, _value = await self._run(
            "delete-generic-password",
            "-s",
            self._service,
            "-a",
            self._account,
        )
        if code not in {0, 44}:
            raise KeychainError("删除 API Key 失败。")


class MacOSMcpSecretStore:
    """按安全 account 标识读写 MCP secret，不持久化 account 映射。"""

    def __init__(self, service: str) -> None:
        self._service = service

    async def get(self, account: str) -> str | None:
        return await MacOSKeychain(self._service, account).get()

    async def set(self, account: str, value: str) -> None:
        await MacOSKeychain(self._service, account).set(value)

    async def delete(self, account: str) -> None:
        await MacOSKeychain(self._service, account).delete()
