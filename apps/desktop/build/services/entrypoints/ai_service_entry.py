"""Uikana AI Service 的 PyInstaller 入口。"""

import sys


def main() -> int:
    if len(sys.argv) >= 3 and sys.argv[1] == "--mcp-spike":
        from mcp_spike import cli

        return cli(sys.argv[2:])

    import uvicorn

    from main import app

    uvicorn.run(
        app,
        host="127.0.0.1",
        port=8001,
        access_log=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
