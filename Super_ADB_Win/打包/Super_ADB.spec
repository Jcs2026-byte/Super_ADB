# -*- mode: python ; coding: utf-8 -*-

import os
from PyInstaller.utils.hooks import collect_all

# 打包目录 = 本 spec 所在目录；项目根 = 打包目录的上一级
# （2026-09 适配 CI：原先硬编码本机绝对路径，
#  在 GitHub Actions runner 上不存在，Windows 构建必挂）
# 注：PyInstaller ≥6.21 执行 spec 时不再注入 __file__（NameError），
#  必须使用 PyInstaller 提供的 SPEC（spec 绝对路径）变量，与 Linux/macOS spec 一致。
_打包目录 = os.path.dirname(os.path.abspath(SPEC))
_项目根 = os.path.dirname(_打包目录)

# pywinpty 含原生 pyd / dll / exe（conpty.dll、winpty.dll、winpty-agent.exe 等），
# 需 collect_all 一并收集；未安装时降级为空，不阻断打包（终端回退行模式）。
try:
    _Vwinpty_bin, _Vwinpty_data, _Vwinpty_hidden = collect_all('winpty')
except Exception:
    _Vwinpty_bin, _Vwinpty_data, _Vwinpty_hidden = [], [], []

# Playwright：方案 B 复用对方系统浏览器（Edge/Chrome），不随包带 Chromium 内核，
# 但 playwright Python 封装与内置 driver（node.exe / package）必须打进 _internal，
# 否则冻结后 sync_playwright() 启动失败。未安装时降级为空，不阻断打包。
try:
    _Vpw_bin, _Vpw_data, _Vpw_hidden = collect_all('playwright')
except Exception:
    _Vpw_bin, _Vpw_data, _Vpw_hidden = [], [], []

# driver 目录含 node.exe（可执行文件，不被动态库收集器收录），整目录显式拷贝。
_Vpw_driver_data = []
try:
    import playwright as _pw_pkg
    _Vpw_driver_dir = os.path.join(os.path.dirname(_pw_pkg.__file__), 'driver')
    if os.path.isdir(_Vpw_driver_dir):
        _Vpw_driver_data = [(_Vpw_driver_dir, os.path.join('playwright', 'driver'))]
except Exception:
    _Vpw_driver_data = []

# 抖音解析模块：目录内同级模块以裸名互导（运行时把该目录加入 sys.path），
# 打包静态分析的 pathex 默认不含此子目录，裸名模块会被判 missing 而未入包，
# 冻结后导入 qt_app 抛 ModuleNotFoundError，弹窗点击无反应。这里显式加入路径，
# 并按裸名收集目录内全部 .py 为 hiddenimports。
_抖音目录 = os.path.join(_项目根, '工具', '抖音解析')
_抖音模块 = []
if os.path.isdir(_抖音目录):
    for _f in os.listdir(_抖音目录):
        if _f.endswith('.py') and _f != '__init__.py':
            _抖音模块.append(_f[:-3])


a = Analysis(
    [os.path.join(_项目根, '项目启动入口', 'Super_ADB_主入口.py')],
    pathex=[_项目根, os.path.join(_项目根, '项目UI'), _抖音目录],
    binaries=_Vwinpty_bin + _Vpw_bin,
    datas=[(os.path.join(_项目根, '资源'), '资源'), (os.path.join(_项目根, '外部扩展'), '外部扩展')] + _Vwinpty_data + _Vpw_data + _Vpw_driver_data,
    hiddenimports=['segno', 'segno.helpers', 'zeroconf', 'ifaddr', 'pyzbar', '工具.android调试工具.收藏下拉框', 'png_rc', '项目UI.png_rc', 'cryptography', 'cryptography.hazmat', 'cryptography.hazmat.primitives', 'cryptography.hazmat.primitives.asymmetric', 'cryptography.hazmat.primitives.asymmetric.rsa', 'cryptography.hazmat.primitives.asymmetric.padding', 'cryptography.hazmat.primitives.serialization', 'cryptography.hazmat.primitives.hashes', 'cryptography.hazmat.backends', '工具.android调试工具.自研adb.mdns发现', '工具.android调试工具.自研adb.adb协议', 'usb', 'usb.core', 'usb.util', 'usb.backend.libusb1', 'brotli'] + _Vwinpty_hidden + _Vpw_hidden + _抖音模块,
    hookspath=[os.path.join(_打包目录, 'hooks')],
    hooksconfig={},
    runtime_hooks=[os.path.join(_打包目录, 'hooks', 'runtime_pyzbar.py'),
                   os.path.join(_打包目录, 'hooks', 'runtime_block_numpy.py')],
    excludes=['numpy', 'cv2', 'pyzbar.tests', 'PIL._avif', 'PIL._webp', 'PIL._imagingtk', 'zstandard', '_zstd', '_decimal', 'PIL._imagingcms', 'PIL._imagingmath'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Super_ADB',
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
    icon=[os.path.join(_项目根, '资源', 'Super_ADB.png')],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Super_ADB',
)
