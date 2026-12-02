# -*- coding: utf-8 -*-
"""
抖音视频提取对话框
==================
主界面「视频提取 → 抖音视频」按钮打开的独立弹窗。

外壳沿用项目统一的自绘对话框（跟随主题、平级窗口、主题色发光边框），
内部嵌入内置抖音无水印解析器（工具/抖音解析/qt_app.py）的功能界面，
保留其单视频解析 / 主页批量解析 / Cookie 与保存目录配置能力。

顶部工具条提供「网页登录」入口：拉起 Playwright 驱动的系统浏览器打开抖音登录页，
扫码 / 密码登录后提取 Cookie，回写解析器并持久化；环境不可用时提示安装 Edge/Chrome。
"""
import os
import sys

from PySide6.QtCore import Qt, QStandardPaths, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QMessageBox, QPushButton, QSizePolicy, QVBoxLayout,
)


from 项目UI.对话框基类 import 对话框基类
from 项目UI.弹窗样式 import _create_popup_card


class 抖音视频对话框(对话框基类):
    """抖音无水印视频提取弹窗：内嵌解析器 Qt 界面 + 网页登录入口。"""

    def __init__(self, parent=None):
        super().__init__(parent, 标题='抖音视频提取', 最小尺寸=(1080, 680),
                         显示最小化=True, 显示最大化=True)
        # 与主窗口平级的独立顶层窗口：去掉附属 Dialog 标志，非模态，点谁谁在前，
        # 任务栏可独立切换；不随主窗口最小化/置顶联动。
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(False)
        self._dy_win = None
        self._state_path = ''
        self._login_worker = None
        self.card, _ = _create_popup_card(self, self._主题id)
        self._构建界面()

    def _构建界面(self):
        # 抖音解析模块已内化到副本内 工具/抖音解析，加入搜索路径后导入其 Qt 界面
        _here = os.path.dirname(os.path.abspath(__file__))
        _win_root = os.path.dirname(_here)
        _dy_dir = os.path.join(_win_root, '工具', '抖音解析')
        if os.path.isdir(_dy_dir) and _dy_dir not in sys.path:
            sys.path.insert(0, _dy_dir)
        from 工具.抖音解析.qt_app import (
            save_config, F清除持久化会话, DOUYIN_UA, MainWindow,
            DEFAULT_SAVE_DIR, STATE_PATH)
        # from qt_app import MainWindow, save_config, DOUYIN_UA, DEFAULT_SAVE_DIR
        self._save_config = save_config
        self._ua = DOUYIN_UA
        self._state_path = STATE_PATH
        self._dy_win = MainWindow()
        self._设置默认保存目录(DEFAULT_SAVE_DIR)
        # QMainWindow 不能直接嵌入布局，取出中心控件（功能标签页）挂到卡片上
        central = self._dy_win.takeCentralWidget()

        root = QVBoxLayout(self.card)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        # ── 顶部工具条：Cookie 状态 + 网页登录 ──
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self._状态标签 = QLabel()
        self._状态标签.setSizePolicy(QSizePolicy.Policy.Expanding,
                                     QSizePolicy.Policy.Fixed)
        self._登录按钮 = QPushButton('🌐 网页登录')
        self._登录按钮.setToolTip('调用系统浏览器打开抖音登录页，登录后自动提取 Cookie')
        bar.addWidget(self._状态标签, 1)
        bar.addWidget(self._登录按钮)
        root.addLayout(bar)

        root.addWidget(central, 1)

        self._登录按钮.clicked.connect(self._打开网页登录)
        self._刷新Cookie状态()

    # ── 网页登录 ────────────────────────────────────────────────
    def _打开网页登录(self):
        # 仅走 Playwright 独立浏览器通道；环境不可用时弹缺失提示，不再回退 QWebEngine 内嵌窗。
        if self._login_worker is not None and self._login_worker.isRunning():
            self._状态标签.setText('登录通道运行中，请在弹出的浏览器窗口完成登录…')
            return
        self._F尝试Playwright登录()

    def _F尝试Playwright登录(self) -> bool:
        """拉起 Playwright 登录线程；环境不可用时返回 False 并弹出缺失提示。"""
        try:
            from 工具.抖音解析.浏览器公共底座 import (
                F检查浏览器环境, _VEdge下载, _VChrome下载)
        except Exception:
            return False
        就绪, 检查文案 = F检查浏览器环境()
        if not 就绪:
            self._F弹环境缺失(检查文案, _VEdge下载, _VChrome下载)
            return False
        try:
            from 工具.抖音解析.浏览器登录通道 import C登录Worker
        except Exception:
            return False
        dy = self._dy_win
        cookie = getattr(getattr(dy, 'parser', None), 'cookie', '') or ''
        self._login_worker = C登录Worker(cookie_str=cookie, state_path=self._state_path,
                                        ua=self._ua)
        self._login_worker.cookie_ready.connect(self._on_cookie_ready)
        self._login_worker.状态.connect(lambda t: self._状态标签.setText(t))
        self._login_worker.失败.connect(self._onPlaywright登录失败)
        self._login_worker.finished.connect(self._on登录线程结束)
        self._login_worker.start()
        self._状态标签.setText('正在拉起浏览器登录窗口…')
        return True

    def _F弹环境缺失(self, 文案: str, edge_url: str, chrome_url: str):
        """环境缺失弹窗：展示原因并提供一键打开浏览器下载页。"""
        框 = QMessageBox(self)
        框.setIcon(QMessageBox.Icon.Warning)
        框.setWindowTitle('浏览器环境缺失')
        框.setText(文案)
        按钮Edge = 框.addButton('下载 Edge', QMessageBox.ButtonRole.AcceptRole)
        按钮Chrome = 框.addButton('下载 Chrome', QMessageBox.ButtonRole.AcceptRole)
        框.addButton('关闭', QMessageBox.ButtonRole.RejectRole)
        框.exec()
        if 框.clickedButton() is 按钮Edge:
            QDesktopServices.openUrl(QUrl(edge_url))
        elif 框.clickedButton() is 按钮Chrome:
            QDesktopServices.openUrl(QUrl(chrome_url))

    def _onPlaywright登录失败(self, 文案: str):
        """Playwright 登录失败：环境缺失时提示安装浏览器，不再回退内嵌旧窗。"""
        if ('未安装 Playwright' in 文案 or 'Playwright 运行库' in 文案
                or '未检测到可用的浏览器' in 文案):
            self._状态标签.setText('浏览器环境不可用，请安装 Edge/Chrome 后重试')
        else:
            self._状态标签.setText(文案)

    def _on登录线程结束(self):
        if self._login_worker is not None:
            self._login_worker.deleteLater()
            self._login_worker = None

    def _on_cookie_ready(self, cookie_str: str):
        """网页登录成功：回写解析器、持久化配置、同步内嵌配置页输入框。"""
        dy = self._dy_win
        dy.parser.set_cookie(cookie_str)
        self._save_config(cookie_str, dy.save_dir)
        if hasattr(dy, 'cookie_editor'):
            dy.cookie_editor.setPlainText(cookie_str)
        self._状态标签.setText('✅ Cookie 已保存，可开始解析')

    def _on_cookie_cleared(self):
        """网页登录 Cookie 被清除：清空解析器会话、持久化空配置并刷新状态。"""
        dy = self._dy_win
        dy.parser.set_cookie("")
        # 一并作废 Playwright 持久化会话文件，避免下次网页登录恢复旧登录态
        F清除持久化会话()
        self._save_config("", dy.save_dir)
        if hasattr(dy, 'cookie_editor'):
            dy.cookie_editor.setPlainText("")
        self._状态标签.setText('未登录，点击「网页登录」扫码 / 密码获取 Cookie')

    def _设置默认保存目录(self, 旧默认目录: str):
        """下载默认目录指向 桌面/Super_ADB/视频处理/下载；用户手动选过的目录保留。"""
        桌面 = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)
        新目录 = os.path.normpath(os.path.join(桌面, 'Super_ADB', '视频处理', '下载'))
        os.makedirs(新目录, exist_ok=True)
        dy = self._dy_win
        当前 = (dy.save_dir or '').strip()
        沿用新目录 = (not 当前) or os.path.normpath(当前) == os.path.normpath(旧默认目录)
        if 沿用新目录:
            dy.save_dir = 新目录
            if hasattr(dy, 'save_path_input'):
                dy.save_path_input.setText(新目录)

    def _刷新Cookie状态(self):
        """按当前已载入 Cookie 刷新顶部状态提示。"""
        dy = self._dy_win
        cookie = getattr(getattr(dy, 'parser', None), 'cookie', '') or ''
        凭证 = ("sessionid=", "sessionid_ss=", "sid_guard=", "sid_tt=")
        if any(名 in cookie for 名 in 凭证):
            self._状态标签.setText('✅ 已载入登录 Cookie')
        else:
            self._状态标签.setText('未登录，点击「网页登录」扫码 / 密码获取 Cookie')

    def _停止内嵌线程(self):
        """关闭时收尾解析器内部后台线程，避免 QThread 残留。"""
        if self._dy_win is None:
            return
        for _attr in ('single_worker', 'user_worker', 'list_worker',
                      'download_worker', 'single_download_worker', 'all_worker',
                      'retry_worker', '_action_worker', '_action_check_worker',
                      '_V发布Worker', '_V创作者Worker', '_V克隆Worker', '_V文件夹Worker'):
            _worker = getattr(self._dy_win, _attr, None)
            if _worker is not None:
                try:
                    if hasattr(_worker, 'cancel'):
                        _worker.cancel()
                    if _worker.isRunning():
                        _worker.quit()
                        _worker.wait(3000)
                except Exception:
                    pass

    def _F关闭登录窗(self):
        """本窗关闭时连带结束登录后台线程，避免孤儿线程残留。"""
        if self._login_worker is not None:
            try:
                if hasattr(self._login_worker, 'F取消'):
                    self._login_worker.F取消()
                if self._login_worker.isRunning():
                    self._login_worker.quit()
                    self._login_worker.wait(3000)
            except Exception:
                pass
            self._login_worker = None

    def closeEvent(self, event):
        self._停止内嵌线程()
        self._F关闭登录窗()
        super().closeEvent(event)
