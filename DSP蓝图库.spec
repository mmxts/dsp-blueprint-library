# -*- mode: python ; coding: utf-8 -*-
import os


editions = {
    'standard': ('run_desktop.py', 'DSP蓝图库'),
    'user': ('run_beta_user.py', 'DSP蓝图库-Beta-用户端'),
    'admin': ('run_beta_admin.py', 'DSP蓝图库-Beta-管理员端'),
}
edition = os.environ.get('DSPM_BUILD_EDITION', 'standard')
if edition not in editions:
    raise SystemExit('DSPM_BUILD_EDITION 仅支持 standard、user 或 admin')
entry, app_name = editions[edition]

a = Analysis(
    [entry],
    pathex=[],
    binaries=[],
    datas=[('dspm/mod/DSPMDysonApply.dll', 'dspm/mod'), ('assets', 'assets')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=app_name,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/app.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name=app_name,
)
