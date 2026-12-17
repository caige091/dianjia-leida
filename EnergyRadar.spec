# -*- mode: python ; coding: utf-8 -*-
import os
from pathlib import Path
import sys

lib = Path(sys.prefix) / 'Library' / 'bin'
deps = []
if lib.is_dir():
    os.environ['PATH'] = str(lib) + os.pathsep + os.environ['PATH']
    deps = [(str(lib / n), '.') for n in ('libbz2.dll', 'ffi.dll', 'libssl-3-x64.dll',
            'libcrypto-3-x64.dll', 'sqlite3.dll') if (lib / n).is_file()]
# 只收录运行程序和已核对的两座高德真机样本，不收录用户数据库和测试环境。
a = Analysis(['desktop.py'], pathex=[SPECPATH], binaries=deps,
    datas=[('ui/index.html','ui'), ('ui/app.css','ui'), ('ui/app.js','ui'),
           ('ui/amap.html','ui'), ('ui/amap.js','ui'), ('ui/amap.css','ui'),
           ('ui/mark.svg','ui'), ('samples/amap-phone-2026-12-15.json','samples')],
    hiddenimports=['samples.amap_ocr_check'], hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=['rapidocr_onnxruntime','onnxruntime','numpy','cv2','PIL','pandas','torch','tkinter',
              'PyQt5','PyQt6','scipy','selenium','playwright','matplotlib','IPython','pytest'],
    noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz,a.scripts,a.binaries,a.datas,[],name='电价雷达',debug=False,
          bootloader_ignore_signals=False,strip=False,upx=False,console=False,
          disable_windowed_traceback=False,icon='ui/mark.ico')
