# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['ffxiv_keysync.py'],
    pathex=[],
    binaries=[],
    datas=[('icon-final/ff14_keysync.ico', 'icon-final'), ('icon-final/ff14_keysync_48.png', 'icon-final'), ('icon-final/ff14_keysync_40.png', 'icon-final'), ('icon-final/ff14_keysync_36.png', 'icon-final')],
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
    a.binaries,
    a.datas,
    [],
    name='狒狒猫分身',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # 关闭 UPX：降低安全软件误报（v2.7.0 起）
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    uac_admin=True,
    icon=['icon-final/ff14_keysync.ico'],
)
