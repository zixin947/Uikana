from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_submodules,
    is_module_or_submodule,
)


ROOT = Path(SPECPATH).resolve().parents[4]
ENTRYPOINT = ROOT / "apps" / "desktop" / "build" / "services" / "entrypoints" / "business_api_entry.py"
BACKEND = ROOT / "backend"

analysis = Analysis(
    [str(ENTRYPOINT)],
    pathex=[str(BACKEND)],
    binaries=[],
    datas=collect_data_files("openpyxl") + collect_data_files("PIL"),
    hiddenimports=(
        collect_submodules("app")
        + collect_submodules("PIL")
        + collect_submodules("docx")
        + collect_submodules("openpyxl")
        + collect_submodules("pptx")
        + collect_submodules("pypdf")
        # 业务 API 使用 MCP 的库接口。独立命令行入口依赖可选的 typer。
        + collect_submodules(
            "mcp", filter=lambda name: not is_module_or_submodule(name, "mcp.cli")
        )
    ),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "black", "mypy", "ruff"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(analysis.pure)
executable = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="uikana-business-api",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)
bundle = COLLECT(
    executable,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    name="business_api",
)
