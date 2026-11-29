# -*- mode: python -*-
# PyInstaller spec for stand-alone soundplay_2 GUI executable (single file, no console window).
# Build with "make exe" (for current OS) or "make exe-windows" (Windows .exe, using Wine in Docker).
# pylint: skip-file
# type: ignore

a = Analysis(
    ['sp2_gui.py'],
    pathex=['.'],
    # Trigger names, flags etc. are loaded at runtime from this file
    datas=[('soundplay_2/settings.json', 'soundplay_2')],
    # miniaudio is a CFFI module; make sure its backend is bundled
    hiddenimports=['_cffi_backend'],
    excludes=['test', 'unittest', 'pydoc'],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name='sp2_gui',
    console=False,
    upx=False,
)
