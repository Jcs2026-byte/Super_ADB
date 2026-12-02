# -*- coding: utf-8 -*-
"""
主入口 Mixin：弹窗打开
====================
所有 open_xxx 方法，负责创建并显示各类对话框/窗口。
通过多继承混入 主窗口，可访问 self 的所有属性和方法。
"""
import sys
from PySide6.QtCore import QTimer

from 项目UI.界面样式 import get_stylesheet
from 项目UI.弹窗样式 import 无闪显示弹窗


class 弹窗打开Mixin:
    """弹窗打开方法集合。"""

    def _弹窗首帧应用主题(self, dlg):
        """新建弹窗在 show 前按主窗口当前主题刷新，避免首帧停留在读盘默认主题、
        要等运行时切换主题才对齐。

        无 parent 的独立弹窗构造期只能读持久化配置，可能与主窗口内存里的
        ``_current_theme`` 不一致；这里显式把当前主题传进去。外壳自绘色由
        ``_F刷新外壳自绘颜色`` 兜底——子类 ``apply_theme`` 可能未调 super，
        或主题相同时提前 return，外壳颜色仍能强制对齐。
        """
        if dlg is None:
            return
        if callable(getattr(dlg, 'apply_theme', None)):
            try:
                dlg.apply_theme(self._current_theme)
            except Exception as e:
                print(f'[主题] 弹窗 {type(dlg).__name__} apply_theme 失败: {e!r}')
        if callable(getattr(dlg, '_F刷新外壳自绘颜色', None)):
            try:
                dlg._F刷新外壳自绘颜色(self._current_theme)
            except Exception as e:
                print(f'[主题] 弹窗 {type(dlg).__name__} 外壳颜色刷新失败: {e!r}')

    # ------------------------------------------------------------------
    # 设备性能监控
    # ------------------------------------------------------------------
    def 打开性能监控(self):
        """打开设备性能监控独立窗口 (重复点击复用已开窗口)。"""
        serial = self._确保序列号()
        if not serial:
            return
        if self._dpm_window is not None and self._dpm_window.isVisible():
            self._dpm_window.raise_()
            self._dpm_window.activateWindow()
            return
        from 工具.android调试工具.设备性能监控 import 设备性能监控
        self._dpm_window = 设备性能监控(serial)
        self._dpm_window.show()

    # ------------------------------------------------------------------
    # Monkey 压力测试
    # ------------------------------------------------------------------
    def 打开monkey压测(self):
        """打开 Monkey 压测配置窗口 (重复点击复用已开窗口)。"""
        serial = self._确保序列号()
        if not serial:
            return
        if self._monkey_window is not None and self._monkey_window.isVisible():
            self._monkey_window.raise_()
            self._monkey_window.activateWindow()
            return
        # 默认带入主窗口已填的包名，只取包名部分，去掉入口Activity
        default_pkg = self.pkgCombo.currentText().strip()
        if '/' in default_pkg:
            default_pkg = default_pkg.split('/')[0]
        from 对话框.Monkey压测窗口 import Monkey压测窗口
        self._monkey_window = Monkey压测窗口(
            serial, default_pkg=default_pkg)
        self._monkey_window.show()

    # ------------------------------------------------------------------
    # 应用性能监控
    # ------------------------------------------------------------------
    def 打开应用监控(self):
        """打开应用性能监控独立窗口 (重复点击复用已开窗口)。"""
        serial = self._确保序列号()
        if not serial:
            return
        pkg = self._包名()
        if not pkg:
            self.日志('请先在包名输入框填写要监控的包名')
            return
        if self._app_monitor_window is not None and self._app_monitor_window.isVisible():
            self._app_monitor_window.raise_()
            self._app_monitor_window.activateWindow()
            return
        from 工具.android调试工具.应用性能监控 import 应用性能监控
        self._app_monitor_window = 应用性能监控(serial, pkg)
        self._app_monitor_window.show()

    # ------------------------------------------------------------------
    # 安装 / 解包
    # ------------------------------------------------------------------
    def 打开安装对话框(self):
        """打开 安装/解包 弹窗（拖入 APK/ZIP 查看内容并执行 adb install）。"""
        if self._install_dialog is not None and self._install_dialog.isVisible():
            self._install_dialog.raise_()
            self._install_dialog.activateWindow()
            return
        from 对话框.安装解包对话框 import 安装解包对话框
        self._install_dialog = 安装解包对话框(
            self.adb, self.当前序列号)
        self._弹窗首帧应用主题(self._install_dialog)
        self._install_dialog.show()

    def 打开证书安装对话框(self):
        """打开 证书安装 弹窗（拖拽证书 → 检查权限 → 计算哈希 → 推送 → chmod）。"""
        if getattr(self, '_cert_dialog', None) is not None and self._cert_dialog.isVisible():
            self._cert_dialog.raise_()
            self._cert_dialog.activateWindow()
            return
        from 对话框.证书安装对话框 import 证书安装对话框
        self._cert_dialog = 证书安装对话框(
            self.adb, self.当前序列号)
        self._弹窗首帧应用主题(self._cert_dialog)
        self._cert_dialog.show()

    def 打开历史连接设备(self):
        """打开历史连接设备对话框。"""
        from 对话框.历史连接设备对话框 import 历史连接设备对话框
        def _on_reconnect(ip, port):
            # 把 IP:端口 填到输入框，然后连接
            self.ipInput.setText(f"{ip}:{port}")
            self.连接设备()
        theme_id = getattr(self, '_current_theme', 'default')
        dlg = 历史连接设备对话框(self.adb, on_reconnect=_on_reconnect, parent=self, theme_id=theme_id)
        dlg.exec()

    def 打开快捷键配置(self):
        """打开快捷键配置对话框。"""
        from 对话框.快捷键配置对话框 import 快捷键配置对话框
        dlg = 快捷键配置对话框(parent=self)
        dlg.exec()

    def 打开adbShell命令行(self):
        """打开 ADB shell 命令行。
        所有模式统一打开 ADB 交互式终端弹窗（自研 ADB 客户端）。
        任何异常都打到输出框 + 状态栏, 不弹窗骚扰。"""
        try:
            import shiboken6
            _dlg = self._adb_终端_dialog
            if _dlg is not None and shiboken6.isValid(_dlg):
                # 实例存在即复用：QDialog 关闭只是 hide，重开不再重建
                # （重建 = 重载配置/命令集/几十个控件，且会再闪一次白）
                if not _dlg.isVisible():
                    _dlg.show()
                _dlg.raise_()
                _dlg.activateWindow()
                return
            # C++ 对象已失效（理论上不会发生：未设 DeleteOnClose）：清引用重建
            self._adb_终端_dialog = None
            from 对话框.ADB终端对话框 import ADB终端对话框
            self._adb_终端_dialog = ADB终端对话框(self)
            # 弹窗内设备切换 → 同步主窗口三个设备选择栏
            self._adb_终端_dialog.设备已切换.connect(self._终端弹窗设备切换)
            self._adb_终端_dialog.show()
        except Exception as e:
            err = f'打开 ADB 终端失败：{e}'
            self.设置状态(err, ok=False)
            self.日志(f'错误: {err}')

    def _终端弹窗设备切换(self, serial):
        """终端弹窗内设备切换 → 同步主窗口三个设备选择栏（只选中，不清空列表）。"""
        try:
            # 更新主设备下拉框（blockSignals 避免递归）
            idx = self.deviceCombo.findData(serial)
            if idx >= 0:
                self.deviceCombo.blockSignals(True)
                self.deviceCombo.setCurrentIndex(idx)
                self.deviceCombo.blockSignals(False)
            # 同步文件管理器：在已有列表中选中目标设备
            if getattr(self, 'file_mgr', None) is not None:
                fidx = self.file_mgr.device_combo.findData(serial)
                if fidx >= 0:
                    self.file_mgr.device_combo.blockSignals(True)
                    self.file_mgr.device_combo.setCurrentIndex(fidx)
                    self.file_mgr.device_combo.blockSignals(False)
            # 同步日志查看器
            if getattr(self, 'log_viewer', None) is not None:
                lidx = self.log_viewer.device_combo.findData(serial)
                if lidx >= 0:
                    self.log_viewer.device_combo.blockSignals(True)
                    self.log_viewer.device_combo.setCurrentIndex(lidx)
                    self.log_viewer.device_combo.blockSignals(False)
        except Exception:
            pass

    def _设备手动切换(self, source_combo):
        """用户在三个主设备下拉框中任意一处切换 → 同步其它两处 + ADB终端弹窗。"""
        if getattr(self, '_syncing_device', False):
            return
        serial = source_combo.currentData()
        if not serial:
            return
        self._syncing_device = True
        try:
            # 同步另外两个主下拉框
            for combo in (self.deviceCombo, self.fileMgr_deviceCombo, self.logViewer_deviceCombo):
                if combo is not source_combo:
                    idx = combo.findData(serial)
                    if idx >= 0:
                        combo.setCurrentIndex(idx)
            # 同步 ADB 终端弹窗（自研模式专属，弹窗可能已打开）
            if getattr(self, '_adb_终端_dialog', None) is not None and self._adb_终端_dialog.isVisible():
                tidx = self._adb_终端_dialog.device_combo.findData(serial)
                if tidx >= 0 and tidx != self._adb_终端_dialog.device_combo.currentIndex():
                    self._adb_终端_dialog.device_combo.blockSignals(True)
                    self._adb_终端_dialog.device_combo.setCurrentIndex(tidx)
                    self._adb_终端_dialog.device_combo.blockSignals(False)
                    # 触发终端连接切换
                    self._adb_终端_dialog._连接终端(serial)
        except Exception:
            pass
        finally:
            self._syncing_device = False

    def 打开json工具(self):
        """打开 JSON 工具弹窗（复用窗口，重复点击 raise）。"""
        if (self._json_tool_dialog is not None
                and self._json_tool_dialog.isVisible()):
            self._json_tool_dialog.raise_()
            self._json_tool_dialog.activateWindow()
            return
        from 对话框.JSON工具对话框 import Json工具对话框
        self._json_tool_dialog = Json工具对话框()
        self._弹窗首帧应用主题(self._json_tool_dialog)
        self._json_tool_dialog.show()

    def 打开md5校验(self):
        """打开 MD5 校验弹窗（复用窗口，重复点击 raise）。"""
        if self._md5_dialog is not None and self._md5_dialog.isVisible():
            self._md5_dialog.raise_()
            self._md5_dialog.activateWindow()
            return
        from 对话框.哈希校验对话框 import 哈希校验对话框
        self._md5_dialog = 哈希校验对话框()
        self._弹窗首帧应用主题(self._md5_dialog)
        self._md5_dialog.show()

    def 打开时间戳(self):
        """打开时间戳转换弹窗（复用窗口，重复点击 raise）。"""
        if self._timestamp_dialog is not None and self._timestamp_dialog.isVisible():
            self._timestamp_dialog.raise_()
            self._timestamp_dialog.activateWindow()
            return
        from 对话框.时间戳对话框 import 时间戳对话框
        self._timestamp_dialog = 时间戳对话框()
        self._弹窗首帧应用主题(self._timestamp_dialog)
        self._timestamp_dialog.show()

    def 打开URL编解码(self):
        """打开URL编解码弹窗（复用窗口，重复点击 raise）。"""
        if self._url_codec_dialog is not None and self._url_codec_dialog.isVisible():
            self._url_codec_dialog.raise_()
            self._url_codec_dialog.activateWindow()
            return
        from 对话框.URL编解码对话框 import CUrlCodecDialog
        self._url_codec_dialog = CUrlCodecDialog()
        self._弹窗首帧应用主题(self._url_codec_dialog)
        self._url_codec_dialog.show()

    def 打开无线调试(self):
        """打开统一无线调试面板（局域网扫描 + WiFi 配对码连接，复用窗口，重复点击 raise）。"""
        if self._wireless_debug_dialog is not None and self._wireless_debug_dialog.isVisible():
            self._wireless_debug_dialog.raise_()
            self._wireless_debug_dialog.activateWindow()
            return

        def _配对成功时(ip, port):
            # 配对成功后刷新设备列表，并把当前 IP:端口 填到主窗口输入框方便下一步 connect
            if ip:
                self.ipInput.setText(f'{ip}:{port}')
            # 标记待写入历史记录（扫码/配对路径此前漏写历史，与主窗口「连接」按钮一致）
            try:
                _port = int(str(port).strip()) if str(port).strip().isdigit() else 5555
                self._pending_history_dev = (str(ip).strip(), _port)
            except Exception:
                self._pending_history_dev = None
            self.刷新设备()

        def _设备连接时(serial):
            # 局域网扫描里「adb connect 成功」后：把刚连上的设备设为期望选中项，
            # 触发一次刷新——主窗口 + 文件管理页 + 日志页的三处下拉框会同步更新。
            if serial:
                self._pending_select_serial = serial
            self.刷新设备()

        from 对话框.无线调试对话框 import 无线调试对话框
        self._wireless_debug_dialog = 无线调试对话框(
            on_pair_success=_配对成功时,
            on_device_connected=_设备连接时,
            adb=self.adb)
        # 与关于/环境配置弹窗一致：创建后立即应用当前主题，确保边框/背景/tab 样式
        # 首次显示就与主题一致（__init__ 已按主题初始化，此处双重保险并触发子页同步）
        self._wireless_debug_dialog.apply_theme(self._current_theme)
        # 关闭/销毁后释放引用，避免持有旧 Qt 对象、重复打开时旧实例残留叠显
        self._wireless_debug_dialog.destroyed.connect(
            lambda *_: setattr(self, '_wireless_debug_dialog', None))
        self._wireless_debug_dialog.finished.connect(
            lambda *_: QTimer.singleShot(0, self._激活主窗口到前台))
        self._wireless_debug_dialog.show()

    def 打开wifi(self):
        """打开本机 WiFi 密码查看弹窗（复用窗口，重复点击 raise）。"""
        if self._wifi_dialog is not None and self._wifi_dialog.isVisible():
            self._wifi_dialog.raise_()
            self._wifi_dialog.activateWindow()
            return
        from 对话框.WiFi对话框 import WiFi对话框
        self._wifi_dialog = WiFi对话框()
        self._弹窗首帧应用主题(self._wifi_dialog)
        self._wifi_dialog.show()

    def 打开tcpdump对话框(self):
        """打开 tcpdump 抓包弹窗（复用窗口，重复点击 raise）。"""
        if self._tcpdump_dialog is not None and self._tcpdump_dialog.isVisible():
            self._tcpdump_dialog.raise_()
            self._tcpdump_dialog.activateWindow()
            return
        serial = self._确保序列号()
        if not serial:
            self.设置状态('请先选择设备', ok=False)
            return
        from 对话框.TCPDump对话框 import Tcpdump对话框
        # 独立窗口，不绑定 parent，与主页可自由切换前后层级。
        # 传入主窗口的 self.adb（已与自研adb 类级缓存共享 client），
        # 对话框内部优先复用，避免 new AdbHelper 造成独立实例建连。
        self._tcpdump_dialog = Tcpdump对话框(serial, adb=self.adb)
        self._弹窗首帧应用主题(self._tcpdump_dialog)
        self._tcpdump_dialog.show()

    def 打开关于对话框(self):
        """打开关于弹窗：复用同一窗口实例，支持运行时切换主题。"""
        from 对话框.关于对话框 import 关于对话框
        dlg = self._about_dialog
        if dlg is not None:
            try:
                if dlg.isVisible():
                    dlg.raise_()
                    dlg.activateWindow()
                    return
            except RuntimeError:
                # C++ 端已被销毁，安全回落到重建
                self._about_dialog = None
                dlg = None
        dlg = 关于对话框(self)
        dlg.setStyleSheet(get_stylesheet(self._current_theme))
        dlg.apply_theme(self._current_theme)
        # 关闭（accept/reject/destroy）后释放引用，避免持有 Qt 已删对象
        dlg.destroyed.connect(lambda _obj=None, _self=self: setattr(_self, '_about_dialog', None))
        dlg.finished.connect(lambda *_: QTimer.singleShot(0, self._激活主窗口到前台))
        self._about_dialog = dlg
        dlg.show()

    def 打开环境配置对话框(self):
        """打开环境配置弹窗：复用同一窗口实例，支持运行时切换主题。"""
        from 对话框.环境配置对话框 import 环境配置对话框
        dlg = self._env_config_dialog
        if dlg is not None:
            try:
                if dlg.isVisible():
                    dlg.raise_()
                    dlg.activateWindow()
                    return
            except RuntimeError:
                self._env_config_dialog = None
                dlg = None
        dlg = 环境配置对话框(self)
        dlg.setStyleSheet(get_stylesheet(self._current_theme))
        dlg.apply_theme(self._current_theme)
        # 设置变更时热更新 adb 实例配置并刷新设备列表（无需重启程序）
        dlg.设置变更.connect(self._on_adb_settings_changed)
        # 小猫开关变更时即时显示/隐藏小猫
        dlg.小猫开关变更.connect(self._切换小猫显示)
        dlg.destroyed.connect(lambda _obj=None, _self=self: setattr(_self, '_env_config_dialog', None))
        dlg.finished.connect(lambda *_: QTimer.singleShot(0, self._激活主窗口到前台))
        self._env_config_dialog = dlg
        dlg.show()

    def 打开pcap解析器(self):
        """打开 PCAP 解析器独立窗口，支持拖拽 pcap 文件。"""
        dlg = self._pcap_parser_dialog
        if dlg is not None:
            try:
                if dlg.isVisible():
                    dlg.raise_()
                    dlg.activateWindow()
                    return
            except RuntimeError:
                self._pcap_parser_dialog = None
                dlg = None
        from 对话框.PCAP解析对话框 import Pcap解析对话框
        dlg = Pcap解析对话框()  # 独立窗口，不绑定 parent，点击主界面时可正常前置
        dlg.destroyed.connect(
            lambda _obj=None, _self=self: _self._清空_pcap_parser_dialog(_obj))
        dlg._关闭.connect(lambda *_: QTimer.singleShot(0, self._激活主窗口到前台))
        self._pcap_parser_dialog = dlg
        self._弹窗首帧应用主题(dlg)
        dlg.show()

    def 打开ip扫描(self):
        """打开 IP 局域网扫描弹窗（复用窗口，重复点击 raise）。"""
        if self._ip_scan_dialog is not None:
            try:
                if self._ip_scan_dialog.isVisible():
                    self._ip_scan_dialog.raise_()
                    self._ip_scan_dialog.activateWindow()
                    return
            except RuntimeError:
                self._ip_scan_dialog = None
        from 对话框.IP扫描对话框 import IP扫描对话框
        dlg = IP扫描对话框()
        dlg.destroyed.connect(
            lambda _obj=None, _self=self: _self._清空_ip扫描引用(_obj))
        dlg.finished.connect(lambda *_: QTimer.singleShot(0, self._激活主窗口到前台))
        self._ip_scan_dialog = dlg
        self._弹窗首帧应用主题(dlg)
        dlg.show()

    def _清空_ip扫描引用(self, obj):
        """只有被销毁的弹窗仍是当前引用时才清空，避免旧弹窗延迟触发的
        destroyed 信号把新建弹窗的引用误清成 None。"""
        if self._ip_scan_dialog is obj:
            self._ip_scan_dialog = None

    def 打开ADB命令集合(self):
        """打开 ADB 命令集合弹窗（复用窗口，重复点击 raise）。"""
        if self._adbcmd_dialog is not None:
            try:
                if self._adbcmd_dialog.isVisible():
                    self._adbcmd_dialog.raise_()
                    self._adbcmd_dialog.activateWindow()
                    return
            except RuntimeError:
                self._adbcmd_dialog = None
        from 对话框.ADB命令集合对话框 import ADB命令集合对话框
        dlg = ADB命令集合对话框()
        dlg.destroyed.connect(
            lambda _obj=None, _self=self: _self._清空_adbcmd引用(_obj))
        dlg.finished.connect(lambda *_: QTimer.singleShot(0, self._激活主窗口到前台))
        self._adbcmd_dialog = dlg
        self._弹窗首帧应用主题(dlg)
        dlg.show()

    def 打开apifox提取(self):
        """打开 Apifox 共享文档提取弹窗（复用窗口，重复点击 raise）。"""
        dlg = self._apifox_dialog
        if dlg is not None:
            try:
                if dlg.isVisible():
                    dlg.raise_()
                    dlg.activateWindow()
                    return
            except RuntimeError:
                self._apifox_dialog = None
                dlg = None
        from 对话框.Apifox提取对话框 import Apifox提取对话框
        dlg = Apifox提取对话框()  # 独立窗口，不绑定 parent，点击主界面时可正常前置
        dlg.destroyed.connect(
            lambda _obj=None, _self=self: _self._清空_apifox引用(_obj))
        dlg.finished.connect(lambda *_: QTimer.singleShot(0, self._激活主窗口到前台))
        self._apifox_dialog = dlg
        self._弹窗首帧应用主题(dlg)
        dlg.show()

    def _清空_apifox引用(self, obj):
        """Apifox 提取弹窗引用清空（带对象身份判断，同上）。"""
        if self._apifox_dialog is obj:
            self._apifox_dialog = None

    def _清空_adbcmd引用(self, obj):
        """ADB 命令集合弹窗引用清空（带对象身份判断，同上）。"""
        if self._adbcmd_dialog is obj:
            self._adbcmd_dialog = None

    def _清空_pcap_parser_dialog(self, obj):
        """同上：PCAP 解析弹窗引用清空（带对象身份判断）。"""
        if self._pcap_parser_dialog is obj:
            self._pcap_parser_dialog = None

    def _on_adb_settings_changed(self):
        """环境配置对话框中 ADB 设置（socket_direct / self_built）变更时触发。"""
        # 模式切换前：自动停掉正在运行的文件管理 / 日志抓取，
        # 避免旧通道（官方 adb subprocess / 自研 shell 流）残留导致错乱。
        try:
            fm = getattr(self, 'file_mgr', None)
            if fm is not None and getattr(fm, '_device_mgr_on', False):
                fm.btn_device_mgr.setChecked(False)
                fm._on_toggle_device_mgr()
        except Exception:
            pass
        try:
            lv = getattr(self, 'log_viewer', None)
            if lv is not None and getattr(lv, '_capturing', False):
                lv._stop_capture()
        except Exception:
            pass

        if hasattr(self, 'adb') and self.adb is not None:
            self.adb.刷新设置()
        # 子页面各自持有独立的 AdbHelper / AdbFileManager 实例，必须同步刷新，
        # 否则切换到自研模式后文件管理/日志仍走官方 adb subprocess，报 waiting for device。
        for page_attr in ('file_mgr', 'log_viewer'):
            page = getattr(self, page_attr, None)
            if page is not None and hasattr(page, '_mgr'):
                try:
                    page._mgr.刷新设置()
                except Exception:
                    pass
        self.刷新设备()

    # ------------------------------------------------------------------
    # 视频提取页
    # ------------------------------------------------------------------
    def 打开抖音视频(self):
        """打开抖音视频提取弹窗（项目自绘外壳，复用窗口，重复点击 raise）。"""
        dlg = self._douyin_window
        if dlg is not None:
            try:
                # 关闭弹窗默认 hide 不销毁，旧对象仍在引用；隐藏时复用同一窗口 show，
                # 不要重复新建，否则残留隐藏窗口与新窗口争抢焦点，表现为要点两次才前置。
                if not dlg.isVisible():
                    dlg.show()
                dlg.raise_()
                dlg.activateWindow()
                return
            except RuntimeError:
                self._douyin_window = None
                dlg = None

        from 对话框.抖音视频对话框 import 抖音视频对话框
        dlg = 抖音视频对话框()
        dlg.destroyed.connect(
            lambda _obj=None, _self=self: setattr(_self, '_douyin_window', None))
        self._弹窗首帧应用主题(dlg)
        self._douyin_window = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
