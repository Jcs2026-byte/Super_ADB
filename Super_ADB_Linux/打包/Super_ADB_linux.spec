# -*- mode: python ; coding: utf-8 -*-
"""
Super_ADB Linux 打包配置
========================
使用相对路径，基于本 spec 文件所在目录（打包/）的上一级（项目根）。
生成 onedir 模式的可执行文件（dist/Super_ADB/Super_ADB）。

用法：
    cd 项目根目录
    pyinstaller 打包/Super_ADB_linux.spec

或使用一键脚本：
    bash 打包/build_linux.sh
"""

import os
import sys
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

# 图标：Linux 用 .png
_ICON = os.path.join(_PROJECT_ROOT, '资源', 'Super_ADB.png')

# datas：资源 + 外部扩展（目标必须相对路径；PyInstaller >=6.22 对前导 / 直接报错）
_datas = [
    (_RES_DIR, '资源'),
]
if os.path.isdir(_EXT_DIR):
    _datas.append((_EXT_DIR, '外部扩展'))

a = Analysis(
    [_ENTRY],
    pathex=[_PROJECT_ROOT, os.path.join(_PROJECT_ROOT, '项目UI'), _抖音目录],
    binaries=_Vpw_bin,
    datas=_datas + _Vpw_data + _Vpw_driver_data,
    hiddenimports=['segno', 'segno.helpers', 'zeroconf', 'ifaddr', 'pyzbar', '工具.android调试工具.收藏下拉框',
              'png_rc', '项目UI.png_rc',
              'cryptography', 'cryptography.hazmat',
              'cryptography.hazmat.primitives', 'cryptography.hazmat.primitives.asymmetric',
              'cryptography.hazmat.primitives.asymmetric.rsa',
              'cryptography.hazmat.primitives.asymmetric.padding',
              'cryptography.hazmat.primitives.serialization',
              'cryptography.hazmat.primitives.hashes', 'cryptography.hazmat.backends',
              '工具.android调试工具.ADB工具', '工具.android调试工具.AXML解码器', '工具.便捷工具.JSON读写', '工具.便捷工具.PCAP解析器', '工具.android调试工具.图表JS',
              '工具.便捷工具.轻量PCAP解析', '工具.android调试工具.自研adb.adb协议',
              '对话框.WiFi配对对话框', '对话框.二维码连接页', '对话框.局域网扫描对话框',
              '对话框.设备信息对话框', '对话框.哈希校验对话框', '对话框.环境配置对话框',
              '对话框.JSON工具对话框', '对话框.scrcpy_设置对话框',
              '监控.设备性能监控', '页面.小猫', '页面.文件管理页', '页面.日志查看器页面',
              '项目UI.对话框基类',
              '工具.android调试工具.自研adb.mdns发现', 'usb', 'usb.core', 'usb.util', 'usb.backend.libusb1'] + _Vpw_hidden + _抖音模块,
    hookspath=[os.path.join(_SPEC_DIR, 'hooks')],
    hooksconfig={},
    runtime_hooks=[
        os.path.join(_SPEC_DIR, 'hooks', 'runtime_pkg_alias.py'),
        os.path.join(_SPEC_DIR, 'hooks', 'runtime_pyzbar.py'),
        # ★ 拒绝 numpy 导入：spec 已排除 numpy，但若与旧构建共享运行目录，
        #   残留的 numpy 二进制目录会以命名空间包被 import 命中，导致 openpyxl
        #   访问 numpy.short 抛 AttributeError；此钩子直接让 import numpy 失败，
        #   让 openpyxl 等可选分支正常回退（与 Win 打包一致）。
        os.path.join(_SPEC_DIR, 'hooks', 'runtime_block_numpy.py'),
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
    icon=[_ICON],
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
