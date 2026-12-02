# -*- coding: utf-8 -*-
"""
浏览器列表通道
==============
用 Playwright 拉起一个真实有头 Chromium，在已登录页面环境内监听前端自发的
作品列表 XHR（``/aweme/v1/web/aweme/post/``），滚动触发翻页，累积去重全量作品。

背景
----
纯 Python requests 复刻抖音列表接口时，缺少浏览器运行时 secsdk 注入的
``msToken / webid / verifyFp / a_bogus / x-secsdk-web-signature`` 等动态票据，
翻页会被静默降级成空壳。本通道让页面自身 JS 带齐签名发请求，我们只监听响应、
截取 ``aweme_list``，不自己构造翻页请求。

本通道基于 Playwright 同步 API，调用会阻塞，**必须放在 QThread 后台线程里执行，不能占 GUI 主线程**。

对外为纯同步封装，便于 ``ParseAllWorker`` 在线程内直接调用：
- ``F抓取全部作品(user_home) -> dict``
  返回 ``{"ok", "urls", "items", "total", "error", "need_login"}``

会话持久化：首次扫码登录成功后把 ``storage_state`` 落盘，下次直接复用；
state 失效再弹窗扫码。
"""
import time

from 浏览器公共底座 import (
    C会话上下文, F已登录, F安全导航, V扫码超时秒,
)

# 翻页停止条件
_V最大轮次 = 30          # 滚动轮次上限
_V停滞上限 = 3           # 连续多少轮无新增判定到底
_V轮间隔毫秒 = 1500       # 每轮滚动后等待


class C浏览器列表通道:
    """Playwright 浏览器列表抓取通道（同步阻塞，供后台线程调用）。"""

    def __init__(self, cookie_str: str = "", state_path: str = "",
                 状态回调=None, 取消判断=None):
        """
        :param cookie_str: 兜底登录 Cookie 串（state 失效时注入）
        :param state_path: storage_state 持久化文件路径
        :param 状态回调: ``回调(str 文案)``，回传阶段进度/提示
        :param 取消判断: ``回调() -> bool``，返回 True 时主动中止
        """
        self.VCookie串 = (cookie_str or "").lstrip("﻿").strip()
        self.V状态路径 = state_path
        self.V状态回调 = 状态回调
        self.V取消判断 = 取消判断
        self._V捕获: dict[str, dict] = {}
        self._V元信息: dict = {}

    # ---------- 内部工具 ----------

    def _F上报(self, 文案: str):
        if self.V状态回调:
            try:
                self.V状态回调(文案)
            except Exception:
                pass

    def _F已取消(self) -> bool:
        if self.V取消判断:
            try:
                return bool(self.V取消判断())
            except Exception:
                return False
        return False

    @staticmethod
    def _F提取封面(aweme: dict) -> str:
        视频 = aweme.get("video") or {}
        封面 = (视频.get("cover") or {}).get("url_list") or []
        if 封面 and isinstance(封面[0], str):
            return 封面[0]
        图集 = aweme.get("images") or []
        if 图集:
            图 = 图集[0] or {}
            列表 = 图.get("url_list") or []
            if 列表 and isinstance(列表[0], str):
                return 列表[0]
        return ""

    def _F组装条目(self, aweme: dict) -> dict:
        aweme_id = str(aweme.get("aweme_id") or "")
        作者 = aweme.get("author") or {}
        图集 = aweme.get("images") or []
        is_album = bool(图集) or aweme.get("aweme_type") in (2, 68)
        路径 = "note" if is_album else "video"
        url = f"https://www.douyin.com/{路径}/{aweme_id}"
        return {
            "url": url,
            "aweme_id": aweme_id,
            "desc": aweme.get("desc") or "",
            "content_type": "image" if is_album else "video",
            "image_count": len(图集),
            "cover_url": self._F提取封面(aweme),
            "author_nickname": 作者.get("nickname") or "",
            "author_unique_id": 作者.get("unique_id") or 作者.get("short_id") or "",
            "create_time": aweme.get("create_time") or 0,
            # 保留原始媒体 / 作者字段，供上层「列表条目直取」复用提取方法，
            # 绕过被风控的 detail 接口；扁平摘要缺这些字段会导致直取不到无水印地址。
            "author": 作者,
            "video": aweme.get("video") or {},
            "images": 图集,
            "aweme_type": aweme.get("aweme_type") or 0,
        }

    # ---------- 主流程 ----------

    def F抓取全部作品(self, user_home: str) -> dict:
        """打开目标主页，监听并滚动抓完全部作品。

        返回结构见模块文档字符串。
        """
        失败 = {"ok": False, "urls": [], "items": [], "total": 0,
                 "error": "", "need_login": False}
        try:
            import playwright  # noqa: F401  仅探测是否安装
        except Exception as 异常:
            失败["error"] = f"未安装 Playwright：{异常}"
            return 失败

        self._V捕获 = {}
        self._V元信息 = {}

        try:
            with C会话上下文(self.VCookie串, self.V状态路径, "",
                            viewport={"width": 1440, "height": 900},
                            有头=False) as V上下文:
                V页 = V上下文.new_page()
                V页.on("response", self._F响应回调)

                # 1. 先开首页，等待 secsdk 初始化并核对登录态
                self._F上报("正在打开抖音首页…")
                F安全导航(V页, "https://www.douyin.com/")
                V页.wait_for_timeout(2500)

                if not F已登录(V页):
                    失败["need_login"] = True
                    已登 = self._F等待扫码登录(V页)
                    if not 已登:
                        失败["error"] = "等待扫码登录超时或已取消"
                        return 失败
                    # 登录成功：持久化会话
                    try:
                        if self.V状态路径:
                            V上下文.storage_state(path=self.V状态路径)
                    except Exception:
                        pass

                # 2. 进入目标主页，监听前端自发的列表 XHR
                self._F上报("正在加载目标主页作品列表…")
                F安全导航(V页, user_home)
                V页.wait_for_timeout(3000)

                # 3. 滚动触发翻页，直到到底 / 停滞 / 取消
                V页.mouse.move(720, 500)
                上次 = 0
                停滞 = 0
                for 轮 in range(_V最大轮次):
                    if self._F已取消():
                        break
                    V页.mouse.wheel(0, 1400)
                    V页.evaluate("""() => {
                        document.querySelectorAll('div').forEach(d => {
                            const s = getComputedStyle(d);
                            if ((s.overflowY === 'auto' || s.overflowY === 'scroll') &&
                                d.scrollHeight > d.clientHeight + 30) {
                                d.scrollTop = d.scrollHeight;
                            }
                        });
                    }""")
                    V页.wait_for_timeout(_V轮间隔毫秒)
                    if len(self._V捕获) == 上次:
                        停滞 += 1
                    else:
                        停滞 = 0
                    上次 = len(self._V捕获)
                    self._F上报(f"浏览器通道已捕获 {len(self._V捕获)} 条作品")
                    if 停滞 >= _V停滞上限:
                        break
                    if self._V元信息.get("has_more") == 0:
                        break

        except Exception as 异常:
            失败["error"] = f"浏览器通道异常：{异常}"
            return 失败

        条目 = [self._F组装条目(a) for a in self._V捕获.values()]
        urls = [x["url"] for x in 条目]
        return {"ok": bool(urls), "urls": urls, "items": 条目,
                "total": len(urls), "error": "", "need_login": False}

    # ---------- 页面内交互 ----------

    def _F响应回调(self, 响应):
        try:
            url = 响应.url or ""
            if "/aweme/v1/web/aweme/post/" not in url:
                return
            数据 = 响应.json()
        except Exception:
            return
        列表 = 数据.get("aweme_list") or []
        for aweme in 列表:
            aid = aweme.get("aweme_id")
            if aid:
                self._V捕获[str(aid)] = aweme
        self._V元信息["has_more"] = 数据.get("has_more")
        self._V元信息["max_cursor"] = 数据.get("max_cursor")

    def _F等待扫码登录(self, 页) -> bool:
        self._F上报("未检测到登录态，请在弹出的浏览器窗口扫码登录抖音…")
        截止 = time.time() + V扫码超时秒
        while time.time() < 截止:
            if self._F已取消():
                return False
            if F已登录(页):
                self._F上报("登录成功，正在继续加载…")
                return True
            页.wait_for_timeout(1500)
        return False
