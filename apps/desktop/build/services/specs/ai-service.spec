from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules


ROOT = Path(SPECPATH).resolve().parents[4]
ENTRYPOINT = ROOT / "apps" / "desktop" / "build" / "services" / "entrypoints" / "ai_service_entry.py"
AI_SERVICE = ROOT / "ai_service"

analysis = Analysis(
    [str(ENTRYPOINT)],
    pathex=[str(AI_SERVICE)],
    binaries=[],
    datas=[],
    hiddenimports=(
        collect_submodules("graphs")
        + collect_submodules("llm")
        + collect_submodules("langchain_openai")
        + collect_submodules("mcp")
        + collect_submodules("openai")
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
    name="uikana-ai-service",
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
    name="ai_service",
)
