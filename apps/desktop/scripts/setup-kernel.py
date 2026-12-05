#!/usr/bin/env python3
"""安装固定版本的 Kernel 官方 CLI。"""

import argparse
import hashlib
import platform
import shutil
import tarfile
import tempfile
from pathlib import Path, PurePosixPath
from urllib.request import urlopen

TAG = "studio-v2.61.0"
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


def install(arch: str, cached_archive: Path | None = None) -> Path:
    asset, expected = ASSETS[arch]
    root = Path(__file__).resolve().parents[1] / "resources" / "kernel"
    destination = root / f"darwin-{arch}" / "kernel"
    destination.parent.mkdir(parents=True, exist_ok=True)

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
        binary.replace(destination)
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--arch",
        choices=ASSETS,
        default={"arm64": "arm64", "x86_64": "x64"}.get(platform.machine()),
    )
    parser.add_argument("--archive", type=Path, help="使用已下载的发行压缩包")
    args = parser.parse_args()
    if platform.system() != "Darwin" or args.arch is None:
        parser.error("025 第一阶段提供 macOS arm64 和 x64 发行物。")
    destination = install(args.arch, args.archive)
    print(f"SHA-256 校验通过，已安装 Kernel {TAG} 到 {destination}")


if __name__ == "__main__":
    main()
