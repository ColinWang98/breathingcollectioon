# -*- mode: python ; coding: utf-8 -*-
# 打包命令（在 python 目录下执行）: pyinstaller Export_gui.spec

import os


def collect_tree(src_root, dest_root):
    collected = []
    for current_root, _, filenames in os.walk(src_root):
        rel_root = os.path.relpath(current_root, src_root)
        target_root = dest_root if rel_root == "." else os.path.join(dest_root, rel_root)
        for filename in filenames:
            collected.append((os.path.join(current_root, filename), target_root))
    return collected


spec_dir = os.path.dirname(os.path.abspath(SPEC))
tcl_root = os.path.join(
    os.path.expanduser("~"),
    "AppData",
    "Local",
    "Programs",
    "Python",
    "Python313",
    "tcl",
)
dll_root = os.path.join(
    os.path.expanduser("~"),
    "AppData",
    "Local",
    "Programs",
    "Python",
    "Python313",
    "DLLs",
)
stdlib_root = os.path.join(
    os.path.expanduser("~"),
    "AppData",
    "Local",
    "Programs",
    "Python",
    "Python313",
    "Lib",
)
tcl_data = collect_tree(os.path.join(tcl_root, "tcl8.6"), os.path.join("tcl", "tcl8.6"))
tk_data = collect_tree(os.path.join(tcl_root, "tk8.6"), os.path.join("tcl", "tk8.6"))
tkinter_data = collect_tree(os.path.join(stdlib_root, "tkinter"), os.path.join("vendor_stdlib", "tkinter"))
tcl_binaries = [
    (os.path.join(dll_root, "_tkinter.pyd"), "."),
    (os.path.join(dll_root, "tcl86t.dll"), "."),
    (os.path.join(dll_root, "tk86t.dll"), "."),
]

a = Analysis(
    ["Export_gui.py"],
    pathex=[spec_dir],
    binaries=tcl_binaries,
    datas=tcl_data + tk_data + tkinter_data,
    hiddenimports=[
        "gdx",
        "gdx.gdx",
        "gdx.gdx_vpython",
        "godirect",
        "pandas",
        "openpyxl",
        "matplotlib",
        "matplotlib.backends.backend_tkagg",
        "pylsl",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=["pyi_rth_tkinter.py"],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Export_gui",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
