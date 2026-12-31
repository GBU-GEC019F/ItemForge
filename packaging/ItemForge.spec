# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包规格（Release 用）。

用法（仓库根目录）：
    pyinstaller packaging/ItemForge.spec --noconfirm

产物是 onedir 目录 `dist/ItemForge/`（Windows 下是 ItemForge.exe + `_internal/`）。
把 web/ config/ spec/ prompts/ data/ 原样带上；`out/` 与 `.env` 不打进去，运行时生成。

冻结后 `web/app.py` 等模块的 `__file__` 落在解包目录（PyInstaller 6 的 `_internal/`），
所以 `BASE = __file__.parent.parent` 仍然指到 `_internal/`，`out/`、`config/models.yaml`
都写在该目录下，随解压目录一起持久化。
"""
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent

datas = [
    (str(ROOT / "web"), "web"),
    (str(ROOT / "config"), "config"),
    (str(ROOT / "spec"), "spec"),
    (str(ROOT / "prompts"), "prompts"),
    (str(ROOT / "data"), "data"),
]

# run.py 用 importlib.import_module("modules.a2/a3/a4/a5") 动态装载，必须显式列出；
# uvicorn 的 loop / http / websocket 实现也按字符串动态导入。
hiddenimports = [
    "web.app",
    "web.store",
    "run",
    "modules.contracts",
    "modules.llm",
    "modules.runlog",
    "modules.exporter",
    "modules.a2",
    "modules.a3",
    "modules.a4",
    "modules.a5",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
]

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # tiktoken 不打包：运行时会尝试下载词表，离线用不了；modules/llm.py 有纯字符估算兜底。
    excludes=["tkinter", "matplotlib", "numpy", "pandas", "tiktoken", "pytest", "IPython"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ItemForge",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="ItemForge",
)
