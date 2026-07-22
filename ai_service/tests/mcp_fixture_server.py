import os

from mcp.server.fastmcp import FastMCP

server: FastMCP[object] = FastMCP("uikana-mcp-runtime-fixture", log_level="ERROR")


@server.tool()
async def current_directory() -> str:
    return os.getcwd()


@server.tool()
async def echo(value: str) -> str:
    return value


@server.resource("fixture://metadata")
async def metadata() -> str:
    return "safe fixture metadata"


@server.prompt()
async def greeting(name: str) -> str:
    return f"hello {name}"


if __name__ == "__main__":
    server.run(transport="stdio")
