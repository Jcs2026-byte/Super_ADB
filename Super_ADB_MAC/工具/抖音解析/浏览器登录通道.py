# -*- coding: utf-8 -*-
"""
Playwright 网页登录通道
======================
后台线程拉起真实有头 Chromium 独立窗口，扫码 / 密码登录抖音；登录成功后从
``context.cookies()`` 取全量凭证（含 HttpOnly 的 sessionid_ss 等）拼成请求头串回传，
同时把会话落盘为 ``storage_state`` 供浏览器列表 / 动作通道复用。

启动 / 反检测 / 会话复用复用 ``浏览器公共底座``。本通道基于 Playwright 同步 API，
阻塞调用必须放在 QThread 后台线程内，不能占 GUI 主线程。

对外信号（兼容旧对话框接线）：
- ``cookie_ready(str)``：已拼好的请求头 Cookie 串（name=value; ...）
- ``状态(str)``：阶段进度提示
- ``失败(str)``：不可用 / 超时 / 异常原因
"""
import os
import time

from PySide6.QtCore import QThread, Signal

from 浏览器公共底座 import C会话上下文, F已登录, F安全导航, V扫码超时秒

_V轮询间隔毫秒 = 1500


class C登录Worker(QThread):
    """Playwright 网页登录后台线程。"""

    cookie_ready = Signal(str)
    状态 = Signal(str)
    失败 = Signal(str)

    def __init__(self, cookie_str: str = "", state_path: str = "", ua: str = ""):
        super().__init__()
        self.VCookie串 = (cookie_str or "").lstrip("﻿").strip()
        self.V状态路径 = state_path
        self.Vua = ua
        self._V取消 = False

    def F取消(self):
        self._V取消 = True

    def is_cancelled(self) -> bool:
        return self._V取消

    # ── 主流程 ──────────────────────────────────────────────────
    def run(self):
        try:
            from playwright.sync_api import sync_playwright  # noqa: F401
        except Exception as 异常:
            self.失败.emit(f"未安装 Playwright：{异常}")
            return

        try:
            with C会话上下文(self.VCookie串, self.V状态路径, self.Vua) as 上下文:
                V页 = 上下文.new_page()
                self.状态.emit("正在打开抖音首页…")
                F安全导航(V页, "https://www.douyin.com/")
                V页.wait_for_timeout(2500)

                # 等待扫码 / 密码登录，轮询 self 接口判定登录态
                截止 = time.time() + V扫码超时秒
                已登 = F已登录(V页)
                while not 已登 and time.time() < 截止 and not self._V取消:
                    self.状态.emit("未检测到登录态，请在弹出的浏览器窗口扫码 / 登录…")
                    V页.wait_for_timeout(_V轮询间隔毫秒)
                    已登 = F已登录(V页)

                if self._V取消:
                    return
                if not 已登:
                    self.失败.emit("等待登录超时：未检测到有效登录态")
                    return

                self.状态.emit("登录成功，正在提取 Cookie…")
                try:
                    if self.V状态路径:
                        上下文.storage_state(path=self.V状态路径)
                except Exception:
                    pass

                Vcookies = 上下文.cookies()
                串 = "; ".join(
                    f"{c.get('name')}={c.get('value')}"
                    for c in Vcookies if c.get("name")
                )
                if 串:
                    self.cookie_ready.emit(串)
                else:
                    self.失败.emit("登录成功但未取到 Cookie")
        except Exception as 异常:
            self.失败.emit(f"登录通道异常：{异常}")
