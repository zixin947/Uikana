#!/usr/bin/env python3
"""从仓库源码按需构建 Uikana 内核。"""

import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path

VERSION = "v2.61.0"
REVISION = "cd20bb50be3b1eac5fad0648373a158c35767ae4"
COMMAND = "uikana-kernel"
GO_ARCH = {"arm64": "arm64", "x64": "amd64"}


def stamp_contents(binary: Path, origin: str) -> str:
    stat = binary.stat()
    return f"{origin}\n{stat.st_ino}:{stat.st_size}:{stat.st_mtime_ns}\n"


def is_current(binary: Path, origin: str) -> bool:
    try:
        stamp = binary.with_name(".build-stamp").read_text(encoding="utf-8")
        return os.access(binary, os.X_OK) and stamp == stamp_contents(binary, origin)
    except FileNotFoundError:
        return False


def source_fingerprint(source: Path) -> str:
    digest = hashlib.sha256(Path(__file__).read_bytes())
    files = [source / "go.mod", source / "go.sum"]
    for directory in (source / "cmd" / COMMAND, source / "internal"):
        files.extend(path for path in directory.rglob("*") if path.is_file())
    for path in sorted(files):
        digest.update(path.relative_to(source).as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return f"source:{digest.hexdigest()}"


def ensure_source(arch: str, destination: Path) -> None:
    source = Path(__file__).resolve().parents[3] / "kernel"
    fingerprint = source_fingerprint(source)
    if is_current(destination, fingerprint):
        return

    go = shutil.which("go")
    if go is None:
        raise RuntimeError("未找到 Go。请安装 Go 1.26 或更新版本后重新构建。")

    go_arch = GO_ARCH[arch]
    print(f"正在从源码编译 Uikana 内核 {VERSION}（darwin/{go_arch}）…", flush=True)
    env = dict(
        os.environ,
        CGO_ENABLED="0",
        GOOS="darwin",
        GOARCH=go_arch,
        GOTOOLCHAIN="local",
        GOWORK="off",
    )
    productdocs = "uikana/kernel/internal/tools/productdocs"
    ldflags = (
        f"-s -w -X main.version={VERSION} -X main.gitCommit={REVISION[:12]} "
        f"-X {productdocs}.linkedVersion={VERSION} -X {productdocs}.linkedRevision={REVISION}"
    )
    with tempfile.TemporaryDirectory(dir=destination.parent) as scratch:
        binary = Path(scratch) / COMMAND
        subprocess.run(
            [
                go,
                "build",
                "-mod=readonly",
                "-trimpath",
                "-buildvcs=false",
                "-ldflags",
                ldflags,
                "-o",
                str(binary),
                f"./cmd/{COMMAND}",
            ],
            cwd=source,
            env=env,
            check=True,
        )
        if source_fingerprint(source) != fingerprint:
            raise RuntimeError("编译期间内核源码发生变化，请重新构建。")
        stamp = binary.with_name(".build-stamp")
        stamp.write_text(stamp_contents(binary, fingerprint), encoding="utf-8")
        binary.replace(destination)
        stamp.replace(destination.with_name(stamp.name))
    print(f"已编译 Uikana 内核 {VERSION} 到 {destination}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--arch",
        choices=(*GO_ARCH, "amd64"),
        default={"arm64": "arm64", "x86_64": "x64"}.get(platform.machine()),
    )
    args = parser.parse_args()
    if platform.system() != "Darwin" or args.arch is None:
        parser.error("桌面内核构建支持 macOS arm64 和 x64。")

    from fcntl import LOCK_EX, flock

    arch = "x64" if args.arch == "amd64" else args.arch
    root = Path(__file__).resolve().parents[1] / "resources" / "kernel"
    destination = root / f"darwin-{arch}" / COMMAND
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with destination.with_name(".build-lock").open("a") as lock:
            flock(lock, LOCK_EX)
            ensure_source(arch, destination)
    except subprocess.CalledProcessError as error:
        parser.exit(1, f"内核源码编译失败（退出码 {error.returncode}）。\n")
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"准备 Uikana 内核失败。{error}\n")


if __name__ == "__main__":
    main()
