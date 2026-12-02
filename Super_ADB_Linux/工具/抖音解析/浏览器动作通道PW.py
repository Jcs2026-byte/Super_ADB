# -*- coding: utf-8 -*-
"""
Playwright 浏览器动作通道
=========================
点赞 / 取消点赞 / 收藏 / 取消收藏的 Playwright 后台线程实现，
基于 Playwright 同步 API，运行在 QThread 后台线程。

约束
----
Playwright 同步 API 的浏览器 / context / page 对象绑定创建线程，不能跨线程复用；
而现有流程是「自检 → 弹确认框（回主线程）→ 批量」跨线程两阶段，因此拆成两个
独立 QThread：

- ``C动作自检Worker``：开首页页面内 fetch self 判定登录态，结束即关浏览器。
- ``C动作批量Worker``：复用持久化会话，逐条打开作品页点击真实按钮，由页面自身 JS
  带齐签名发出 digg / collect 请求，结束即关浏览器。

启动 / 反检测 / 会话复用 / 抓包 hook 均复用 ``浏览器公共底座``。

信号契约与旧通道 / ActionWorker 对齐，便于 qt_app 直接替换接线。
"""
import json
import time

from PySide6.QtCore import QThread, Signal

from 浏览器公共底座 import (
    C会话上下文, JS抓包Hook, F读取self文本, F安全导航,
)

# 动作 → (交互类型, 目标是否为「已应用」态)
_V动作表 = {
    "点赞": ("digg", True),
    "取消点赞": ("digg", False),
    "收藏": ("collect", True),
    "取消收藏": ("collect", False),
}

_JS_READ = """
(kind) => {
  var sel = kind === 'collect'
    ? '[data-e2e="video-player-collect"]'
    : '[data-e2e="video-player-digg"]';
  var btn = document.querySelector(sel);
  if (!btn) return { found: false };
  return { found: true, state: (btn.getAttribute('data-e2e-state') || '').toLowerCase() };
}
"""

_JS_CLICK = """
(kind) => {
  var sel = kind === 'collect'
    ? '[data-e2e="video-player-collect"]'
    : '[data-e2e="video-player-digg"]';
  var btn = document.querySelector(sel);
  if (btn) btn.click();
}
"""


def _F状态是否已应用(kind: str, state: str) -> bool:
    """根据按钮 data-e2e-state 归一化判断是否已处于「已应用」态。"""
    state = (state or "").lower()
    if kind == "collect":
        return "collect" in state and "no-collect" not in state
    return "digged" in state and "no-digged" not in state


class C动作自检Worker(QThread):
    """批量动作前的登录态自检：Playwright 页面内 fetch self。"""

    checked = Signal(bool, str)          # 是否登录有效, 最后失败原因

    def __init__(self, cookie_str: str = "", state_path: str = "", ua: str = ""):
        super().__init__()
        self.VCookie串 = cookie_str
        self.V状态路径 = state_path
        self.Vua = ua

    def run(self):
        try:
            import playwright  # noqa: F401  仅探测是否安装
        except Exception as 异常:
            self.checked.emit(False, f"未安装 Playwright：{异常}")
            return
        try:
            with C会话上下文(self.VCookie串, self.V状态路径, self.Vua,
                            有头=False) as 上下文:
                页 = 上下文.new_page()
                F安全导航(页, "https://www.douyin.com/")
                有效 = False
                错误 = "self 接口一直无响应"
                for 重试 in range(5):
                    页.wait_for_timeout(2000)
                    文本 = F读取self文本(页)
                    if not 文本 or 文本.startswith("ERR"):
                        continue
                    有效 = ('"status_code":0' in 文本 or
                            ('"user"' in 文本 and '"user":null' not in 文本))
                    错误 = "" if 有效 else "self 返回未登录（状态码=8/匿名，写操作被风控拦截）"
                    break
                self.checked.emit(有效, 错误)
        except Exception as 异常:
            self.checked.emit(False, f"自检通道异常：{异常}")


class C动作批量Worker(QThread):
    """逐条执行点赞 / 收藏等写操作的 Playwright 后台线程。"""

    progress = Signal(int, int)             # 已完成, 总数
    done = Signal(int, int, int, str)       # 成功, 失败, 总数, 最后失败原因
    error = Signal(str)

    def __init__(self, cookie_str: str, state_path: str, ua: str,
                 任务: list[tuple[str, int]], 动作: str, 间隔: float = 0.8):
        super().__init__()
        self.VCookie串 = cookie_str
        self.V状态路径 = state_path
        self.Vua = ua
        self.V任务 = 任务 or []
        self.V动作 = 动作
        self._V间隔 = max(0.5, 间隔)
        self._V取消 = False
        配置 = _V动作表.get(动作)
        self._Vkind = 配置[0] if 配置 else "digg"
        self._V目标已应用 = 配置[1] if 配置 else True

    def F取消(self):
        self._V取消 = True

    def is_cancelled(self) -> bool:
        return self._V取消

    # ── 主流程 ──────────────────────────────────────────────────
    def run(self):
        总数 = len(self.V任务)
        if self.V动作 not in _V动作表:
            self.error.emit(f"不支持的动作：{self.V动作}")
            self.done.emit(0, 0, 总数, "不支持的动作")
            return
        try:
            import playwright  # noqa: F401
        except Exception as 异常:
            文案 = f"未安装 Playwright：{异常}"
            self.error.emit(文案)
            self.done.emit(0, 总数, 总数, 文案)
            return

        成功 = 失败 = 0
        最后错误 = ""
        try:
            with C会话上下文(self.VCookie串, self.V状态路径, self.Vua,
                            init_脚本=[JS抓包Hook], 有头=False) as 上下文:
                页 = 上下文.new_page()
                for 索引, (aweme_id, item_type) in enumerate(self.V任务):
                    if self._V取消:
                        break
                    后缀 = "note" if item_type == 1 else "video"
                    地址 = f"https://www.douyin.com/{后缀}/{aweme_id}"
                    单成功, 原因 = self._F处理一条(页, 地址)
                    if 单成功:
                        成功 += 1
                    else:
                        失败 += 1
                        最后错误 = 原因
                    self.progress.emit(索引 + 1, 总数)
                    if not self._V取消 and 索引 + 1 < 总数:
                        time.sleep(self._V间隔)
            self.done.emit(成功, 失败, 总数, 最后错误)
        except Exception as 异常:
            文案 = f"批量通道异常：{异常}"
            self.error.emit(文案)
            self.done.emit(成功, 失败, 总数, 最后错误 or 文案)

    # ── 单条处理 ─────────────────────────────────────────────────
    def _F处理一条(self, 页, 地址: str) -> tuple[bool, str]:
        F安全导航(页, 地址)
        页.wait_for_timeout(800)

        # 轮询定位按钮并读取初始态
        状态 = None
        for 轮次 in range(8):
            状态 = self._F读按钮态(页)
            if 状态 is not None:
                break
            页.wait_for_timeout(600)
        if 状态 is None:
            return False, "未定位到操作按钮（页面未水合或布局变更）"

        if _F状态是否已应用(self._Vkind, 状态) == self._V目标已应用:
            return True, ""

        self._F点击按钮(页)
        # 等待 hook 捕获 digg / collect 响应
        结果 = None
        for 轮次 in range(10):
            结果 = self._F读捕获结果(页)
            if 结果 is not None:
                break
            页.wait_for_timeout(800)
        if 结果 is None:
            return False, "超时未捕获操作响应"

        try:
            数据 = json.loads(结果.get("text", "") or "{}")
        except Exception:
            数据 = {}
        if 数据.get("status_code") == 8:
            return False, "状态码=8 用户未登录（写操作被风控拦截）"

        # 二次确认按钮态翻转
        for 轮次 in range(5):
            状态 = self._F读按钮态(页)
            if 状态 is not None and _F状态是否已应用(self._Vkind, 状态) == self._V目标已应用:
                return True, ""
            if 轮次 == 0:
                try:
                    页.reload(wait_until="commit", timeout=30000)
                except Exception:
                    pass
                页.wait_for_timeout(2500)
            else:
                return False, "受理后状态未翻转（滞后或被静默拦截）"
        return False, "受理后状态未翻转（滞后或被静默拦截）"

    # ── 页面内工具 ───────────────────────────────────────────────
    def _F读按钮态(self, 页):
        try:
            按钮 = 页.evaluate(_JS_READ, self._Vkind)
            if isinstance(按钮, dict) and 按钮.get("found"):
                return 按钮.get("state", "")
        except Exception:
            pass
        return None

    def _F点击按钮(self, 页):
        try:
            页.evaluate(_JS_CLICK, self._Vkind)
        except Exception:
            pass

    @staticmethod
    def _F读捕获结果(页):
        try:
            文本 = 页.evaluate("JSON.stringify(window.__act_result||null)")
            结果 = json.loads(文本 or "null")
            return 结果 if isinstance(结果, dict) else None
        except Exception:
            return None
