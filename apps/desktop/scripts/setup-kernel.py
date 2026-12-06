#!/usr/bin/env python3
"""从源码构建固定版本的 Kernel CLI，或安装校验过的官方发行包。"""

import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path, PurePosixPath
from urllib.request import urlopen

TAG = "studio-v2.61.0"
VERSION = TAG.removeprefix("studio-")
REVISION = "cd20bb50be3b1eac5fad0648373a158c35767ae4"
RELEASE = f"https://github.com/uikana/kernel/releases/download/{TAG}"
ASSETS = {
    "arm64": (
        "kernel-darwin-arm64.tar.gz",
        "7318b46b28c2a05d53ea06b5f3346aa7ee86428e6ee76024ea728f1a47714d0d",
    ),
    "x64": (
        "kernel-darwin-amd64.tar.gz",
        "8320aefaceb2685102fb0fff532661e9ea5f6acfffe005db778fc617598f68f1",
    ),
}


def stamp_contents(binary: Path, origin: str) -> str:
    stat = binary.stat()
    return f"{origin}\n{stat.st_ino}:{stat.st_size}:{stat.st_mtime_ns}\n"


def is_current(destination: Path, origin: str) -> bool:
    try:
        stamp = destination.with_name(".build-stamp").read_text(encoding="utf-8")
        return os.access(destination, os.X_OK) and stamp == stamp_contents(
            destination, origin
        )
    except FileNotFoundError:
        return False


def publish(binary: Path, destination: Path, origin: str) -> None:
    stamp = binary.with_name(".build-stamp")
    stamp.write_text(stamp_contents(binary, origin), encoding="utf-8")
    binary.replace(destination)
    stamp.replace(destination.with_name(stamp.name))


def install(arch: str, destination: Path, cached_archive: Path | None = None) -> None:
    asset, expected = ASSETS[arch]

    with tempfile.TemporaryDirectory(dir=destination.parent) as scratch:
        archive = cached_archive or (Path(scratch) / asset)
        if cached_archive is None:
            with urlopen(f"{RELEASE}/{asset}", timeout=45) as response, archive.open(
                "wb"
            ) as output:
                shutil.copyfileobj(response, output, 1024 * 1024)
        with archive.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        if digest != expected:
            raise ValueError(f"{asset} 的 SHA-256 与固定发行记录不符。")

        binary = Path(scratch) / "kernel"
        with tarfile.open(archive, "r:gz") as bundle:
            (member,) = (
                item
                for item in bundle.getmembers()
                if item.isfile() and PurePosixPath(item.name).name == "kernel"
            )
            source = bundle.extractfile(member)
            if source is None:
                raise ValueError("发行包没有 Kernel 可执行文件。")
            with source, binary.open("wb") as output:
                shutil.copyfileobj(source, output)
        binary.chmod(0o755)
        publish(binary, destination, f"release:{expected}")
    print(f"SHA-256 校验通过，已安装 Kernel {TAG} 到 {destination}")


def source_fingerprint(source: Path) -> str:
    digest = hashlib.sha256(Path(__file__).read_bytes())
    files = [source / "go.mod", source / "go.sum"]
    for directory in (source / "cmd" / "kernel", source / "internal"):
        files.extend(path for path in directory.rglob("*") if path.is_file())
    for path in sorted(files):
        stat = path.stat()
        digest.update(
            f"{path.relative_to(source)}\0{stat.st_mtime_ns}\0{stat.st_size}\0".encode()
        )
        digest.update(path.read_bytes())
    return f"source:{digest.hexdigest()}"


def ensure_source(arch: str, destination: Path) -> None:
    source = Path(__file__).resolve().parents[3] / "third_party" / "kernel"
    fingerprint = source_fingerprint(source)
    if is_current(destination, fingerprint):
        return

    go = shutil.which("go")
    if go is None:
        print(
            "未找到 Go（源码编译需要 Go 1.26 或更新版本），使用固定版本的官方发行包。",
            flush=True,
        )
        if not is_current(destination, f"release:{ASSETS[arch][1]}"):
            install(arch, destination)
        return

    go_arch = {"arm64": "arm64", "x64": "amd64"}[arch]
    print(f"正在从源码编译 Kernel {VERSION}（darwin/{go_arch}）…", flush=True)
    env = dict(
        os.environ,
        CGO_ENABLED="0",
        GOOS="darwin",
        GOARCH=go_arch,
        GOTOOLCHAIN="local",
        GOWORK="off",
    )
    productdocs = "kernel/internal/tools/productdocs"
    ldflags = (
        f"-s -w -X main.version={VERSION} -X main.gitCommit={REVISION[:12]} "
        f"-X {productdocs}.linkedVersion={VERSION} -X {productdocs}.linkedRevision={REVISION}"
    )
    with tempfile.TemporaryDirectory(dir=destination.parent) as scratch:
        binary = Path(scratch) / "kernel"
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
                "./cmd/kernel",
            ],
            cwd=source,
            env=env,
            check=True,
        )
        if source_fingerprint(source) != fingerprint:
            raise RuntimeError(
                "编译期间 Kernel 源码发生变化，请重新运行启动或构建命令。"
            )
        publish(binary, destination, fingerprint)
    print(f"已编译 Kernel {VERSION} 到 {destination}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--arch",
        choices=(*ASSETS, "amd64"),
        default={"arm64": "arm64", "x86_64": "x64"}.get(platform.machine()),
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--archive", type=Path, help="使用已下载的发行压缩包")
    mode.add_argument(
        "--from-source", action="store_true", help="优先从本地源码按需编译"
    )
    args = parser.parse_args()
    if platform.system() != "Darwin" or args.arch is None:
        parser.error("Kernel 桌面构建支持 macOS arm64 和 x64。")

    from fcntl import LOCK_EX, flock

    arch = "x64" if args.arch == "amd64" else args.arch
    root = Path(__file__).resolve().parents[1] / "resources" / "kernel"
    destination = root / f"darwin-{arch}" / "kernel"
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with destination.with_name(".build-lock").open("a") as lock:
            flock(lock, LOCK_EX)
            if args.from_source:
                ensure_source(arch, destination)
            else:
                install(arch, destination, args.archive)
    except subprocess.CalledProcessError as error:
        parser.exit(1, f"Kernel 源码编译失败（退出码 {error.returncode}）。\n")
    except (OSError, RuntimeError, ValueError, tarfile.TarError) as error:
        parser.exit(1, f"准备 Kernel 失败。{error}\n")


if __name__ == "__main__":
    main()
