# -*- mode: python ; coding: utf-8 -*-

# PyInstaller spec for ADAdminTool — single-file (onefile), windowed.
#
# Build : .\.venv\Scripts\python.exe -m PyInstaller ADAdminTool.spec --noconfirm
# Output: dist\ADAdminTool.exe
#
# console=False means the shipped EXE shows no console window. For debug only,
# set console=True below (or run `python -m app.main` from the repo root) to
# see startup tracebacks in a terminal.

a = Analysis(
    ['app/main.py'],
    pathex=['.'],
    binaries=[],
    datas=[
        ('app/templates', 'app/templates'),
        ('app/static', 'app/static'),
    ],
    hiddenimports=[
        'ldap3',
        'ldap3.core.exceptions',
        'ldap3.utils.conv',
    ],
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
    name='ADAdminTool',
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
