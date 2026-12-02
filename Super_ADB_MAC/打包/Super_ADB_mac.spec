# -*- mode: python ; coding: utf-8 -*-
"""
Super_ADB macOS 打包配置（唯一真相源）
======================================
本 spec 是 macOS 构建的唯一配置来源，build_mac_zip.sh 在装好依赖后会直接执行：
    pyinstaller --distpath 打包/dist --workpath 打包/build 打包/Super_ADB_mac.spec

它在 PyInstaller 阶段一次性完成：
  - 入口/隐藏依赖声明（含自研 ADB 的 cryptography 配对链路、pyusb、zeroconf 等）
  - 资源与 外部扩展 随包
  - libusb 运行时钩子 + libusb-1.0.dylib 随包（USB 直连离线可用，目标机无需装 libusb）

相对路径基于本 spec 文件所在目录（打包/）的上一级（项目根）。
生成 .app 应用包，产物名固定为 Super_ADB_MAC（与一键脚本 / ZIP 名一致）。
"""

import os
import sys
import platform
from PyInstaller.utils.hooks import collect_all

# 项目根目录 = spec 文件所在目录的上一级
_SPEC_DIR = os.path.dirname(os.path.abspath(SPEC))
_PROJECT_ROOT = os.path.dirname(_SPEC_DIR)

# Playwright：方案 B 复用对方系统浏览器（Edge/Chrome），不随包带 Chromium 内核，
# 但 Python 封装与内置 driver（node / package）必须打进包内；未安装时降级为空。
try:
    _Vpw_bin, _Vpw_data, _Vpw_hidden = collect_all('playwright')
except Exception:
    _Vpw_bin, _Vpw_data, _Vpw_hidden = [], [], []
_Vpw_driver_data = []
try:
    import playwright as _pw_pkg
    _Vpw_driver_dir = os.path.join(os.path.dirname(_pw_pkg.__file__), 'driver')
    if os.path.isdir(_Vpw_driver_dir):
        _Vpw_driver_data = [(_Vpw_driver_dir, os.path.join('playwright', 'driver'))]
except Exception:
    _Vpw_driver_data = []

# 入口脚本
_ENTRY = os.path.join(_PROJECT_ROOT, '项目启动入口', 'Super_ADB_主入口.py')

# 资源目录
_RES_DIR = os.path.join(_PROJECT_ROOT, '资源')
_EXT_DIR = os.path.join(_PROJECT_ROOT, '外部扩展')

# 图标：优先 .icns，其次 .png
_ICON_ICNS = os.path.join(_PROJECT_ROOT, '资源', 'Super_ADB.icns')
_ICON_PNG = os.path.join(_PROJECT_ROOT, '资源', 'Super_ADB.png')
_ICON = _ICON_ICNS if os.path.exists(_ICON_ICNS) else _ICON_PNG

# ── 随包 libusb dylib（来自 PyPI 'libusb' 包）───────────────────────────────
# 按本机架构挑选 macOS 的 libusb-1.0.dylib，作为 binary 随包进入
# .app/Contents/MacOS；配合 hooks/runtime_libusb.py 在冻结启动后把
# ctypes.util.find_library('usb-1.0') 重定向到它，使 pyusb 的 libusb 后端
# 在「目标机未装 libusb」时也能离线加载（USB 直连可用）。
_extra_binaries = []
try:
    import libusb as _libusb
    import glob as _glob
    _mac = 'arm64' if platform.machine() == 'arm64' else 'x86_64'
    _libusb_dylib = os.path.join(
        os.path.dirname(_libusb.__file__), '_platform', 'macos', _mac, 'libusb-1.0.dylib')
    if not os.path.isfile(_libusb_dylib):
        # 兜底：在 _platform/macos 下任意子架构目录找
        _cands = _glob.glob(os.path.join(
            os.path.dirname(_libusb.__file__), '_platform', 'macos', '*', 'libusb-1.0.dylib'))
        _libusb_dylib = _cands[0] if _cands else ''
    if _libusb_dylib and os.path.isfile(_libusb_dylib):
        _extra_binaries = [(_libusb_dylib, '.')]  # 落到 .app/Contents/Frameworks（BUNDLE binaries 根）
        print('[build] 内置 libusb dylib:', _libusb_dylib)
    else:
        print('[build][WARN] 未找到 libusb-1.0.dylib，USB 直连在打包版将不可用'
              '（请在构建环境 pip install libusb）')
except Exception as _e:
    print('[build][WARN] 定位 libusb 失败:', _e)

# ── offscreen QPA 平台插件（必须以 binary 进 Frameworks，不能走 datas）───────
# GitHub Actions macOS runner 无 GUI，smoke 用 QT_QPA_PLATFORM=offscreen 启动；
# PySide6 的 hook 在 macOS 只收集 cocoa，故显式补收 libqoffscreen.dylib。
# 注意必须走 binaries（目标 Contents/Frameworks/PySide6/Qt/plugins/platforms），
# 若走 datas 会落到 Contents/Resources，Qt 的插件搜索路径找不到它，
# 运行时仍报 'Could not find the Qt platform plugin "offscreen"'。
try:
    import PySide6 as _pyside6
    _offscreen_plugin = os.path.join(
        os.path.dirname(_pyside6.__file__), 'Qt', 'plugins', 'platforms', 'libqoffscreen.dylib')
    if os.path.isfile(_offscreen_plugin):
        _extra_binaries.append((_offscreen_plugin, 'PySide6/Qt/plugins/platforms'))
        print('[build] offscreen QPA plugin as binary:', _offscreen_plugin)
except Exception:
    pass

# ── datas：资源 + 外部扩展 ─────────────────────────────────────────────────
# 注意：目标路径不要带前导 '/'，否则 macOS 下会被当成绝对路径导致文件丢失。
# 相对名 外部扩展 会落到 .app/Contents/MacOS/外部扩展，与源码目录结构一致，
# ADB工具.py 用 __file__ 定位 外部扩展/ 才能正常工作。
_datas = [
    (_RES_DIR, '资源'),
]
if os.path.isdir(_EXT_DIR):
    _datas.append((_EXT_DIR, '外部扩展'))

# ── 隐藏依赖（与 Win spec / 精简打包exe.py 同步，缺一不可）──────────────────
# 自研 ADB 配对链路硬依赖 cryptography：配对客户端顶层 `from cryptography import
# x509` 直接 ImportError → 配对握手不发 → 手机扫码后一直转圈。故必须显式声明。
# brotli 仅本机已安装才追加（源码用 try/except 包裹，未安装时 PyInstaller 会因
# 找不到模块而报错，故条件化）。
_hiddenimports = [
    'segno', 'segno.helpers', 'zeroconf', 'ifaddr', 'pyzbar', '工具.android调试工具.收藏下拉框',
    'png_rc', '项目UI.png_rc',
    # ★ 自研ADB新增依赖（与 Super_ADB_Win/打包/Super_ADB.spec 同步，缺一不可）：
    #   cryptography 缺失 → adb pair 配对客户端顶层 import 崩溃 → 手机扫码后一直转圈
    'cryptography', 'cryptography.hazmat',
    'cryptography.hazmat.primitives', 'cryptography.hazmat.primitives.asymmetric',
    'cryptography.hazmat.primitives.asymmetric.rsa',
    'cryptography.hazmat.primitives.asymmetric.padding',
    'cryptography.hazmat.primitives.serialization',
    'cryptography.hazmat.primitives.hashes', 'cryptography.hazmat.backends',
    '工具.android调试工具.自研adb.mdns发现',   # 无线调试 mDNS 发现助手（_adb-tls-connect 真实调试端口）
    'usb', 'usb.core', 'usb.util', 'usb.backend.libusb1',
              '工具.android调试工具.ADB工具', '工具.android调试工具.AXML解码器', '工具.便捷工具.JSON读写', '工具.便捷工具.PCAP解析器', '工具.android调试工具.图表JS',
              '工具.便捷工具.轻量PCAP解析', '工具.android调试工具.自研adb.adb协议',
              '对话框.WiFi配对对话框', '对话框.二维码连接页', '对话框.局域网扫描对话框',
              '对话框.设备信息对话框', '对话框.哈希校验对话框', '对话框.环境配置对话框',
              '对话框.JSON工具对话框', '对话框.scrcpy_设置对话框',
              '监控.设备性能监控', '页面.小猫', '页面.文件管理页', '页面.日志查看器页面',
              '项目UI.对话框基类',
]
try:
    import brotli  # 仅本机已安装才声明，避免未安装时 PyInstaller 报错
    _hiddenimports.append('brotli')
except ImportError:
    pass

# 抖音解析模块：目录内同级模块以裸名互导（运行时把该目录加入 sys.path），
# 打包静态分析的 pathex 默认不含此子目录，裸名模块会被判 missing 而未入包，
# 冻结后导入 qt_app 抛 ModuleNotFoundError，弹窗点击无反应。这里显式加入路径，
# 并按裸名收集目录内全部 .py 为 hiddenimports。
_抖音目录 = os.path.join(_PROJECT_ROOT, '工具', '抖音解析')
_抖音模块 = []
if os.path.isdir(_抖音目录):
    for _f in os.listdir(_抖音目录):
        if _f.endswith('.py') and _f != '__init__.py':
            _抖音模块.append(_f[:-3])

a = Analysis(
    [_ENTRY],
    pathex=[_PROJECT_ROOT, os.path.join(_PROJECT_ROOT, '项目UI'), _抖音目录],
    binaries=_extra_binaries + _Vpw_bin,
    datas=_datas + _Vpw_data + _Vpw_driver_data,
    hiddenimports=_hiddenimports + _Vpw_hidden + _抖音模块,
    hookspath=[os.path.join(_SPEC_DIR, 'hooks')],
    hooksconfig={},
    runtime_hooks=[
        # ★ 裸导入别名（开发期靠 sys.path 注入 工具/、项目UI/ 解析的 import png_rc
        #   等，冻结后这些目录非物理存在，故在此把裸名映射到已收集的包限定模块）
        os.path.join(_SPEC_DIR, 'hooks', 'runtime_pkg_alias.py'),
        os.path.join(_SPEC_DIR, 'hooks', 'runtime_pyzbar.py'),
        # ★ 拒绝 numpy 导入：spec 已排除 numpy，但若与旧构建共享运行目录，
        #   残留的 numpy 二进制目录会以命名空间包被 import 命中，导致 openpyxl
        #   访问 numpy.short 抛 AttributeError；此钩子直接让 import numpy 失败，
        #   让 openpyxl 等可选分支正常回退（与 Win 打包一致）。
        os.path.join(_SPEC_DIR, 'hooks', 'runtime_block_numpy.py'),
        # ★ USB 直连随包：pyusb 的 libusb 后端离线加载（目标机无需装 libusb）
        os.path.join(_SPEC_DIR, 'hooks', 'runtime_libusb.py'),
    ],
    excludes=['numpy', 'cv2', 'pyzbar.tests', 'PIL._avif', 'PIL._webp',
              'PIL._imagingtk', 'zstandard', '_zstd', '_decimal',
              'PIL._imagingcms', 'PIL._imagingmath'],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Super_ADB_MAC',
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
    icon=_ICON,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Super_ADB_MAC',
)

# macOS .app 应用包（产物名固定 Super_ADB_MAC，与一键脚本 / ZIP 名一致）
app = BUNDLE(
    coll,
    name='Super_ADB_MAC.app',
    icon=_ICON,
    bundle_identifier='com.superadb.app',
    info_plist={
        'CFBundleName': 'Super_ADB',
        'CFBundleDisplayName': 'Super_ADB',
        'CFBundleVersion': '1.0.0',
        'CFBundleShortVersionString': '1.0.0',
        'NSHighResolutionCapable': True,
        'LSUIElement': False,
        'NSRequiresAquaSystemAppearance': False,
    },
)
