"""Uikana Business API 的 PyInstaller 入口。"""

import uvicorn

from app.main import app


if __name__ == "__main__":
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=8000,
        access_log=True,
    )
