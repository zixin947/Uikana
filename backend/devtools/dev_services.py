from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple


class ManagedProcess(NamedTuple):
    name: str
    process: subprocess.Popen[bytes]


def ai_service_command() -> list[str]:
    return [
        "uv",
        "run",
        "uvicorn",
        "main:app",
        "--host",
        "127.0.0.1",
        "--port",
        "8001",
        "--no-access-log",
    ]


def business_api_command() -> list[str]:
    return [
        "uv",
        "run",
        "uvicorn",
        "app.main:app",
        "--host",
        "127.0.0.1",
        "--port",
        "8000",
    ]


def start_process(
    name: str,
    command: Sequence[str],
    cwd: Path,
    extra_env: dict[str, str] | None = None,
) -> ManagedProcess:
    print(f"启动{name}: {' '.join(command)}", flush=True)
    env = None
    if extra_env:
        env = {**os.environ, **extra_env}
    process: subprocess.Popen[bytes] = subprocess.Popen(command, cwd=cwd, env=env)
    return ManagedProcess(name=name, process=process)


def stop_processes(processes: Sequence[ManagedProcess]) -> None:
    for managed in processes:
        if managed.process.poll() is None:
            print(f"停止{managed.name}...", flush=True)
            managed.process.terminate()

    deadline = time.monotonic() + 5
    for managed in processes:
        if managed.process.poll() is not None:
            continue
        remaining = max(0.1, deadline - time.monotonic())
        try:
            managed.process.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            print(f"强制停止{managed.name}。", flush=True)
            managed.process.kill()


def main() -> int:
    backend_dir = Path(__file__).resolve().parents[1]
    repo_dir = backend_dir.parent
    ai_service_dir = repo_dir / "ai_service"

    if not ai_service_dir.exists():
        print("未找到 ai_service 目录，无法启动 AI 编排服务。", file=sys.stderr)
        return 1

    processes: list[ManagedProcess] = []
    data_dir = Path(
        os.environ.get("UIKANA_DATA_DIR", str(backend_dir / ".data"))
    ).expanduser()
    try:
        processes.append(
            start_process(
                "AI 编排服务",
                ai_service_command(),
                ai_service_dir,
                extra_env={"UIKANA_DATA_DIR": str(data_dir.resolve())},
            )
        )
        processes.append(
            start_process(
                "业务 API",
                business_api_command(),
                backend_dir,
            )
        )
        print(
            "服务启动中: business_api=http://127.0.0.1:8000, "
            "ai_service=http://127.0.0.1:8001",
            flush=True,
        )

        while True:
            for managed in processes:
                exit_code = managed.process.poll()
                if exit_code is not None:
                    print(f"{managed.name}已退出，退出码 {exit_code}。", flush=True)
                    return exit_code
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("收到停止信号，正在关闭后端服务...", flush=True)
        return 130
    except FileNotFoundError:
        print("未找到 uv 命令，请先安装 uv。", file=sys.stderr)
        return 1
    finally:
        stop_processes(processes)


if __name__ == "__main__":
    raise SystemExit(main())
