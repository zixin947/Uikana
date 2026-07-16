"""Uikana AI Service 的 PyInstaller 入口。"""

import uvicorn

from main import app


if __name__ == "__main__":
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=8001,
        access_log=False,
    )
