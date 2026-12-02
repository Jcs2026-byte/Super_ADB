# -*- coding: utf-8 -*-
"""
抖音视频发布通道（Playwright 同步 API）
======================================
后台线程驱动已登录的 Chromium 操作抖音创作者中心
（https://creator.douyin.com/creator-micro/content/upload），把本地视频连同
标题 / 正文 / 话题 / 封面 / 定时时间发布或存草稿。

三个对外类
----------
- ``C抖音发布Worker``：单条发布 / 存草稿（「视频发布」页用）
- ``C批量克隆Worker``：把解析列表里的作品逐条「先下载、再发布」（「主页/视频解析」页用）
- ``C创作者中心Worker``：打开创作者后台供人工查看 / 处置验证码

设计要点
--------
- 会话复用 ``douyin_storage_state.json``（与网页登录、动作通道同一份），
  发布成功后回写；状态文件缺失时回退用 Cookie 串注入。
- 抖音发布页是 Semi Design 自绘组件，普通 click 常「不报错也不生效」，
  统一用「原生指针事件序列」模拟真人点击。
- 成功判定只认 URL 跳转（进入 ``content/manage``），不靠文案 / toast 猜。
- Playwright 对象绑定创建线程，全部逻辑集中在 ``run()`` 内，不跨线程复用。
"""
import os
import random
import re
import shutil
import tempfile
import time

import requests
from PySide6.QtCore import QThread, Signal

from 浏览器公共底座 import F启动系统浏览器

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36")

_V上传页 = "https://creator.douyin.com/creator-micro/content/upload"
_V创作者首页 = "https://creator.douyin.com/"

_JS_原生事件 = """
({x, y}) => {
    const el = document.elementFromPoint(x, y);
    if (!el) return;
    const opts = {bubbles:true, cancelable:true, composed:true,
                  clientX:x, clientY:y, view:window,
                  pointerId:1, pointerType:'mouse', isPrimary:true,
                  button:0, buttons:1};
    for (const t of ['pointerover','pointerenter','pointerdown','mousedown',
                     'pointerup','mouseup','click']) {
        const C = t.startsWith('pointer') ? PointerEvent : MouseEvent;
        try { el.dispatchEvent(new C(t, opts)); }
        catch (e) { try { el.dispatchEvent(new MouseEvent(t, opts)); } catch (_) {} }
    }
}
"""

_JS_清浮层 = """
() => {
    if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
    document.querySelectorAll('.shepherd-element,.shepherd-modal-overlay-container')
        .forEach(e => e.remove());
    document.querySelectorAll('[class*="mention-wrapper"]').forEach(e => {
        const p = e.closest('.semi-portal'); (p || e).remove();
    });
    document.querySelectorAll('.semi-portal').forEach(e => {
        if (!e.querySelector('.semi-modal, .semi-modal-content')) e.remove();
    });
}
"""

_JS_清引导层 = """
() => document.querySelectorAll('.shepherd-element,.shepherd-modal-overlay-container')
    .forEach(e => e.remove())
"""

# 反检测脚本取自参考实现 social-auto-upload/utils/stealth.min.js（patchright 同源指纹抹平）
_V脚本目录 = os.path.dirname(os.path.abspath(__file__))
_Vstealth路径 = os.path.join(_V脚本目录, "stealth.min.js")


def _F清代理环境():
    """清掉本机代理变量：Playwright 会把系统代理转给 Chromium，抖音登录易被拦。"""
    for _k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "SOCKS_PROXY",
               "http_proxy", "https_proxy", "all_proxy", "socks_proxy"):
        os.environ.pop(_k, None)


def _F解析Cookie(文本: str) -> list[dict]:
    结果 = []
    for 片段 in (文本 or "").split(";"):
        片段 = 片段.strip()
        if not 片段 or "=" not in 片段:
            continue
        名, 值 = 片段.split("=", 1)
        结果.append({
            "name": 名.strip(), "value": 值.strip(),
            "domain": ".douyin.com", "path": "/",
            "secure": True, "sameSite": "Lax",
        })
    return 结果


def _F注入反检测(上下文):
    """注入 webdriver 抹除 + stealth 指纹脚本；stealth 文件缺失时只保留前者。"""
    上下文.add_init_script(
        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
    try:
        if os.path.exists(_Vstealth路径):
            上下文.add_init_script(path=_Vstealth路径)
    except Exception:
        pass


def _F拆话题(文本: str) -> list[str]:
    """把「话题1,话题2 #话题3」统一拆成纯词条列表（去 #、去空）。"""
    词条 = [t.strip().lstrip('#') for t in re.split(r"[,，;；\s]+", 文本 or "")]
    return [t for t in 词条 if t]


def _F由文案拆标题话题(文案: str, 最多话题: int = 5) -> tuple[str, list[str]]:
    """从作品文案里提取话题，去掉话题后的正文当标题（抖音标题上限 30 字）。"""
    原文 = 文案 or ""
    话题 = re.findall(r"#([^\s#]+)", 原文)
    纯文本 = re.sub(r"#([^\s#]+)", "", 原文)
    纯文本 = re.sub(r"\s+", " ", 纯文本).strip()
    标题 = (纯文本 or "作品")[:30]
    return 标题, 话题[:最多话题]


class _C发布页操作:
    """发布页步骤的公共实现，供单条 / 批量两个 Worker 复用。

    子类需提供：``状态`` / ``日志`` 信号（批量模式下另有 ``进度``），
    以及 ``_V取消`` 标志。
    """

    # ── 子类可覆盖的钩子 ───────────────────────────────────────
    def _F日志(self, 文本: str):
        try:
            self.日志.emit(文本)
        except Exception:
            pass

    def _F细分进度(self, 百分比: int):
        """单条实现映射到进度条；批量实现改用状态文案，避免覆盖条目进度。"""

    def _F已取消(self) -> bool:
        return bool(getattr(self, "_V取消", False))

    # ── 页面级步骤 ───────────────────────────────────────────────
    def _F发布单条(self, 页, 视频路径: str, 标题: str, 正文: str = "", 话题=None,
                 竖封面: str = "", 横封面: str = "", 定时时间: str = "",
                 声明: str = "", 动作: str = "发布") -> tuple[bool, str]:
        """完整跑一条：打开上传页 → 投喂文件 → 填文案 → 等转码 → 声明/封面/定时 → 提交。"""
        if not self._F打开上传页(页):
            return False, "登录态已失效：请先点右上角「网页登录」重新扫码"

        self._F细分进度(15)
        if not self._F选择视频文件(页, 视频路径):
            return False, "未找到上传入口（页面结构可能改版）"

        if not self._F等待进入发布页(页, 超时秒=240):
            return False, "视频未在预期时间内进入发布页（可能上传超时或被审核卡住）"
        self._F日志("已进入发布页")
        self._F细分进度(35)

        if not self._F填写文案(页, 标题, 正文, 话题):
            return False, "填写标题失败（发布表单未渲染或结构改版）"
        self._F细分进度(50)

        if not self._F等待上传完成(页, 超时秒=600, 视频路径=视频路径):
            return False, "视频上传未完成（超时或失败）"
        self._F日志("视频已上传完成")
        self._F细分进度(65)

        if 声明:
            self._F设置自主声明(页, 声明)

        if 竖封面 or 横封面:
            self._F日志("正在设置封面…")
            if not self._F设置封面(页, 竖封面, 横封面):
                self._F日志("封面未设置成功，交给抖音推荐封面兜底")
        self._F细分进度(80)

        if 定时时间:
            self._F日志(f"正在设置定时发布：{定时时间}")
            if not self._F设置定时(页, 定时时间):
                return False, "定时发布设置失败"

        self._F细分进度(90)
        成功, 说明 = self._F提交(页, 动作)
        self._F细分进度(100)
        return 成功, 说明

    def _F打开上传页(self, 页) -> bool:
        self._F安全导航(页, _V上传页, 90000)
        # 创作者中心是 SPA，落地后还要等前端把上传页渲染出来
        截止 = time.time() + 60
        while (time.time() < 截止 and not self._F已取消()
               and "content/upload" not in (页.url or "")):
            页.wait_for_timeout(1000)
        return "content/upload" in (页.url or "")

    def _C选择器候选(self) -> list[str]:
        """上传入口选择器，顺序对齐参考实现 get_upload_input。"""
        return [
            "input[type='file'][accept*='video']",
            "input.upload-btn-input",
            "div[class^='container'] input[accept]",
            "div.progress-div [class^='upload-btn-input']",
            "div[class^='container'] input[type='file']",
            "div[class^='container'] input.upload-input",
        ]

    def _F选择视频文件(self, 页, 视频路径: str) -> bool:
        for 轮次 in range(10):
            for 选择器 in self._C选择器候选():
                定位 = 页.locator(选择器).first
                try:
                    if not 定位.count():
                        continue
                    定位.set_input_files(视频路径)
                    return True
                except Exception:
                    continue
            if 轮次 < 9:
                self._F日志(f"未找到上传输入框，第 {轮次 + 1} 次重试…")
                页.wait_for_timeout(2000)
        # 最后兜底：全页任意 file input（登录页没有 file input，不会误投）
        try:
            兜底 = 页.locator("input[type='file']").first
            if 兜底.count():
                兜底.set_input_files(视频路径)
                return True
        except Exception:
            pass
        return False

    def _F等待进入发布页(self, 页, 超时秒: int = 240) -> bool:
        截止 = time.time() + 超时秒
        while time.time() < 截止 and not self._F已取消():
            for 图 in ("**/creator-micro/content/publish**",
                       "**/creator-micro/content/post/video**"):
                try:
                    页.wait_for_url(图, timeout=2000)
                    return True
                except Exception:
                    continue
        return False

    def _F填写文案(self, 页, 标题: str, 正文: str, 话题) -> bool:
        # 标题：优先 placeholder；改版时回退到「作品标题」文本右侧相邻 input（参考实现同款相对定位）
        标题框 = 页.locator('input[placeholder*="填写作品标题"]').first
        标题已填 = False
        if 标题框.count():
            try:
                标题框.wait_for(state="visible", timeout=120000)
                标题框.fill(标题[:30])
                标题已填 = True
            except Exception:
                标题已填 = False
        if not 标题已填:
            try:
                相对 = (页.get_by_text("作品标题").locator("..")
                        .locator("xpath=following-sibling::div[1]").locator("input").first)
                if 相对.count():
                    相对.fill(标题[:30])
                    标题已填 = True
            except Exception:
                pass
        if not 标题已填:
            try:
                兜底 = 页.locator(".notranslate").first
                兜底.click()
                页.keyboard.press("Backspace")
                页.keyboard.press("Control+KeyA")
                页.keyboard.press("Delete")
                页.keyboard.insert_text(标题[:30])
                页.keyboard.press("Enter")
                标题已填 = True
            except Exception:
                return False

        try:
            正文框 = 页.locator('div.zone-container[contenteditable="true"]').first
            正文框.wait_for(state="visible", timeout=120000)
            正文框.click()
            页.keyboard.press("Control+A")
            页.keyboard.press("Delete")
            if (正文 or "").strip():
                # insert_text 支持中文直插，比 type 逐字敲稳定
                页.keyboard.insert_text(正文.strip())
            for 标签 in (话题 or []):
                if self._F已取消():
                    break
                页.keyboard.insert_text(" #" + 标签)
                页.keyboard.press("Space")
            页.keyboard.press("Escape")   # 收起话题联想下拉，避免遮挡后续点击
        except Exception:
            pass
        return True

    def _F等待上传完成(self, 页, 超时秒: int = 600, 视频路径: str = "") -> bool:
        """「重新上传」按钮出现即视为传完；出现「上传失败」就重投一次文件。"""
        截止 = time.time() + 超时秒
        重试次数 = 0
        while time.time() < 截止 and not self._F已取消():
            try:
                if 页.locator('[class^="long-card"] div:has-text("重新上传")').count() > 0:
                    return True
                if 页.locator('div.progress-div > div:has-text("上传失败")').count():
                    if 重试次数 >= 2 or not 视频路径:
                        return False
                    重试次数 += 1
                    self._F日志(f"检测到上传失败，重新投喂第 {重试次数} 次")
                    self._F选择视频文件(页, 视频路径)
            except Exception:
                pass
            页.wait_for_timeout(2000)
        return False

    def _F设置自主声明(self, 页, 声明: str) -> bool:
        """「自主声明」弹窗：单选后确定，失败不阻断发布。"""
        try:
            页.keyboard.press("Escape")
            页.evaluate(_JS_清浮层)
            入口 = None
            for 文案 in ("请选择自主声明", "请选择声明类型", "添加自主声明", "自主声明", "作品声明"):
                候选 = 页.get_by_text(文案).first
                if 候选.count():
                    入口 = 候选
                    break
            # 旧版入口：发文助手面板里的「修改声明 / 添加声明」（参考实现同款）
            if 入口 is None:
                for 文案 in ("修改声明", "添加声明"):
                    候选 = 页.get_by_text(文案).first
                    if 候选.count():
                        入口 = 候选
                        break
            if 入口 is None:
                self._F日志("未找到自主声明入口，跳过")
                return False
            self._F原生点击(页, 入口)
            页.wait_for_timeout(1200)

            弹窗 = 页.locator(".semi-modal-content").filter(has_text="请选择声明类型").first
            if not 弹窗.count():
                弹窗 = 页.locator(".semi-modal-body").filter(has_text="请选择声明类型").first
            if not 弹窗.count():
                self._F日志("自主声明弹窗未打开，跳过")
                return False

            选项 = 弹窗.locator("label.semi-radio").filter(
                has=页.locator(f'.semi-radio-addon:text-is("{声明}")')).first
            if not 选项.count():
                选项 = 弹窗.locator("label.semi-radio").filter(has_text=声明).first
            if not 选项.count():
                选项 = 弹窗.locator(f'[role="radio"]:has-text("{声明}")').first
            if not 选项.count():
                选项 = 页.get_by_text(声明, exact=True).first
            if not 选项.count():
                self._F日志(f"未找到声明选项「{声明}」，跳过")
                return False
            if not self._F原生点击(页, 选项):
                try:
                    选项.click(timeout=5000)
                except Exception:
                    pass
            页.wait_for_timeout(500)

            确定 = 弹窗.locator("button.semi-button-primary").filter(has_text="确定").first
            if not 确定.count():
                确定 = 弹窗.get_by_role("button", name="确定", exact=True).first
            if not 确定.count():
                确定 = 页.get_by_role("button", name="确定", exact=True).first
            if not 确定.count():
                确定 = 页.locator('button:has-text("确定")').last
            self._F原生点击(页, 确定)
            self._F日志(f"已选择自主声明「{声明}」")
            return True
        except Exception as 异常:
            self._F日志(f"自主声明设置异常（跳过）：{异常}")
            return False

    def _F设置封面(self, 页, 竖封面: str = "", 横封面: str = "") -> bool:
        """封面弹窗有两个 hidden input：第一个是 AI 参考图槽，必须选带 main-text 的那个。"""
        try:
            页.evaluate(_JS_清引导层)
            封面区 = 页.locator('[class*="cover-"]').filter(has=页.locator("img")).first
            if not 封面区.count():
                封面区 = 页.locator('[class*="cover"]').first
            弹窗选择器 = "div.dy-creator-content-modal"
            弹窗 = 页.locator(弹窗选择器).first
            try:
                封面区.wait_for(state="visible", timeout=8000)
            except Exception:
                pass
            页.wait_for_timeout(1500)

            已打开 = False
            for 轮次 in range(5):
                if self._F已取消():
                    return False
                触发 = None
                for _ in range(3):
                    try:
                        封面区.hover(force=True)
                        页.wait_for_timeout(600)
                    except Exception:
                        pass
                    for 文案 in ("编辑封面", "选择封面", "设置封面"):
                        文本 = 页.get_by_text(文案, exact=True).first
                        if 文本.count() and 文本.is_visible():
                            触发 = 文本
                            break
                    if 触发 is not None:
                        break
                if 触发 is None:
                    触发 = 封面区
                self._F原生点击(页, 触发)
                try:
                    页.wait_for_selector(弹窗选择器, timeout=5000)
                    已打开 = True
                    break
                except Exception:
                    self._F日志(f"封面弹窗未打开，重试第 {轮次 + 1} 次")
            if not 已打开:
                return False
            页.wait_for_timeout(1500)

            上传框 = 弹窗.locator(
                '.semi-upload:has(.semi-upload-drag-area-main-text) input.semi-upload-hidden-input').first
            if not 上传框.count():
                上传框 = 弹窗.locator("input.semi-upload-hidden-input").last

            if 竖封面:
                try:
                    弹窗.get_by_text("设置竖封面", exact=True).first.click(timeout=3000)
                    页.wait_for_timeout(800)
                except Exception:
                    pass
                上传框.set_input_files(竖封面)
                页.wait_for_timeout(3000)
                self._F日志("竖版封面已上传到预览")
            elif 横封面:
                try:
                    弹窗.get_by_text("设置横封面", exact=True).first.click(timeout=3000)
                    页.wait_for_timeout(800)
                except Exception:
                    pass
                上传框.set_input_files(横封面)
                页.wait_for_timeout(3000)
                self._F日志("横版封面已上传到预览")

            # 图片处理完前「完成」是 disabled，点了无效
            for _ in range(30):
                按钮 = 弹窗.get_by_role("button", name="完成", exact=True).first
                if 按钮.count():
                    try:
                        if "semi-button-disabled" not in (按钮.get_attribute("class") or ""):
                            break
                    except Exception:
                        pass
                页.wait_for_timeout(500)

            for _轮次 in range(4):
                if self._F已取消():
                    return False
                按钮 = 弹窗.get_by_role("button", name="完成", exact=True).first
                if 按钮.count():
                    try:
                        按钮.click(timeout=4000)
                    except Exception:
                        pass
                    页.wait_for_timeout(1500)
                    if not 弹窗.count():
                        self._F日志("封面设置完成，弹窗已关闭")
                        return True
                    self._F原生点击(页, 按钮)
                    页.wait_for_timeout(1500)
                    if not 弹窗.count():
                        self._F日志("封面设置完成，弹窗已关闭")
                        return True
                for 确认 in ("确定", "确认", "仍然完成", "仍要完成"):
                    候选 = 页.locator(".semi-modal-content").get_by_role(
                        "button", name=确认, exact=True).first
                    if 候选.count() and 候选.is_visible():
                        self._F原生点击(页, 候选)
                        页.wait_for_timeout(1500)
                        break
                if not 弹窗.count():
                    return True
                页.keyboard.press("Escape")
                页.wait_for_timeout(1000)
                if not 弹窗.count():
                    return True
            return False
        except Exception as 异常:
            self._F日志(f"封面设置异常（跳过）：{异常}")
            return False

    def _F设置定时(self, 页, 时间文本: str) -> bool:
        try:
            单选 = 页.locator("[class^='radio']:has-text('定时发布')")
            单选.click()
            页.wait_for_timeout(1000)
            输入 = 页.locator('.semi-input[placeholder="日期和时间"]').first
            输入.click()
            页.wait_for_timeout(500)
            # 参考实现用 fill 直接设值：Semi 日期组件只认受控赋值，逐字 type 常丢失
            try:
                输入.fill(时间文本)
            except Exception:
                页.keyboard.press("Control+A")
                页.keyboard.type(时间文本)
            页.wait_for_timeout(500)
            页.keyboard.press("Enter")
            页.wait_for_timeout(1000)
            return True
        except Exception as 异常:
            self._F日志(f"定时设置异常：{异常}")
            return False

    def _F提交(self, 页, 动作: str = "发布") -> tuple[bool, str]:
        按钮文案 = "发布" if 动作 == "发布" else "存草稿"
        截止 = time.time() + (300 if 按钮文案 == "发布" else 60)
        已点击 = False
        已提示验证码 = False
        while time.time() < 截止 and not self._F已取消():
            try:
                页.evaluate(_JS_清浮层)
            except Exception:
                pass

            # 短信 / 身份验证：弹出即提示人工处理，继续等跳转
            验证框 = 页.locator(
                'input[placeholder*="验证码"], input[type="tel"], input[placeholder*="短信"], '
                'input[placeholder*="手机号"]').first
            try:
                if 验证框.count() and 验证框.is_visible() and not 已提示验证码:
                    self._F日志("检测到短信/身份验证，请在浏览器窗口手动完成")
                    已提示验证码 = True
            except Exception:
                pass

            try:
                按钮 = 页.get_by_role("button", name=按钮文案, exact=True).first
                if 按钮.count():
                    按钮.click(force=True)
                    已点击 = True
            except Exception:
                pass

            try:
                页.wait_for_url("**/creator-micro/content/manage**", timeout=3000)
                if 按钮文案 == "发布":
                    return True, "视频发布成功，已进入作品管理页"
                return True, "草稿已保存，已进入作品管理页"
            except Exception:
                pass

            if not 已点击:
                self._F兜底推荐封面(页)
            页.wait_for_timeout(800)

        if self._F已取消():
            return False, "已取消"
        if 已点击 and 按钮文案 == "存草稿":
            return True, "已点击存草稿，请到创作者中心确认"
        return False, "提交超时：未观察到作品管理页跳转（可能在人工审核或被风控拦截）"

    def _F兜底推荐封面(self, 页):
        """发布被「请设置封面后再发布」卡住时，点第一个推荐封面并确认。"""
        try:
            if not 页.get_by_text("请设置封面后再发布").first.is_visible():
                return
            推荐 = 页.locator('[class^="recommendCover-"]').first
            if not 推荐.count():
                return
            推荐.click()
            页.wait_for_timeout(1000)
            确定 = 页.get_by_role("button", name="确定").first
            if 确定.count() and 确定.is_visible():
                确定.click()
                self._F日志("已应用抖音推荐封面")
        except Exception:
            pass

    # ── 通用工具 ─────────────────────────────────────────────────
    def _F安全导航(self, 页, url: str, 超时毫秒: int = 45000):
        try:
            页.goto(url, wait_until="domcontentloaded", timeout=超时毫秒)
        except Exception:
            pass

    def _F原生点击(self, 页, 定位器) -> bool:
        """真实鼠标坐标点击 + 完整 pointer/mouse 事件序列，抖音自绘组件只认这一套。"""
        try:
            定位器.scroll_into_view_if_needed(timeout=5000)
        except Exception:
            pass
        try:
            框 = 定位器.bounding_box()
        except Exception:
            框 = None
        if not 框:
            try:
                定位器.click(timeout=8000)
                return True
            except Exception:
                return False
        x = 框["x"] + 框["width"] / 2
        y = 框["y"] + 框["height"] / 2
        try:
            页.mouse.move(x, y)
            time.sleep(0.15)
            页.mouse.click(x, y)
            time.sleep(0.2)
            页.evaluate(_JS_原生事件, {"x": x, "y": y})
            return True
        except Exception:
            return False


class C抖音发布Worker(_C发布页操作, QThread):
    """单条视频发布 / 存草稿后台线程。"""

    状态 = Signal(str)
    进度 = Signal(int, int)
    日志 = Signal(str)
    完成 = Signal(bool, str)

    def __init__(self, 视频路径: str, 标题: str, 正文: str = "", 话题=None,
                 竖封面: str = "", 横封面: str = "", 定时时间: str = "",
                 动作: str = "发布", 声明: str = "", 无头: bool = False,
                 状态路径: str = "", ua: str = "", cookie串: str = ""):
        QThread.__init__(self)
        self.V视频路径 = (视频路径 or "").strip()
        self.V标题 = (标题 or "").strip()[:30]
        self.V正文 = 正文 or ""
        self.V话题 = list(话题 or [])
        self.V竖封面 = (竖封面 or "").strip()
        self.V横封面 = (横封面 or "").strip()
        self.V定时时间 = (定时时间 or "").strip()
        self.V动作 = 动作 if 动作 in ("发布", "存草稿") else "发布"
        self.V声明 = (声明 or "").strip()
        self.V无头 = 无头
        self.V状态路径 = 状态路径
        self.Vua = ua or _UA
        self.VCookie串 = (cookie串 or "").lstrip("﻿").strip()
        self._V取消 = False

    def F取消(self):
        self._V取消 = True

    def cancel(self):
        """兼容旧收尾逻辑（对话框统一按 cancel 名调用）。"""
        self.F取消()

    def is_cancelled(self) -> bool:
        return self._V取消

    def _F细分进度(self, 百分比: int):
        self.进度.emit(百分比, 100)

    # ── 主流程 ──────────────────────────────────────────────────
    def run(self):
        try:
            import playwright  # noqa: F401  仅探测是否安装
        except Exception as 异常:
            self.完成.emit(False, f"未安装 Playwright：{异常}")
            return

        if not self.V视频路径 or not os.path.isfile(self.V视频路径):
            self.完成.emit(False, f"视频文件不存在：{self.V视频路径}")
            return
        if not self.V标题:
            self.完成.emit(False, "标题不能为空（抖音要求必填）")
            return

        _F清代理环境()
        try:
            from playwright.sync_api import sync_playwright
        except Exception as 异常:
            self.完成.emit(False, f"Playwright 导入失败：{异常}")
            return

        self.状态.emit("正在启动浏览器…")
        self.进度.emit(5, 100)
        try:
            with sync_playwright() as VPW:
                V浏览器 = F启动系统浏览器(VPW, 无头=self.V无头)
                上下文参数 = dict(
                    viewport={"width": 1280, "height": 900},
                    user_agent=self.Vua, locale="zh-CN", timezone_id="Asia/Shanghai",
                )
                状态可用 = False
                if self.V状态路径 and os.path.exists(self.V状态路径):
                    try:
                        上下文参数["storage_state"] = self.V状态路径
                        状态可用 = True
                    except Exception:
                        状态可用 = False
                V上下文 = V浏览器.new_context(**上下文参数)
                _F注入反检测(V上下文)
                if not 状态可用:
                    V上下文.add_cookies(_F解析Cookie(self.VCookie串))
                V页 = V上下文.new_page()
                try:
                    self.状态.emit("正在打开创作者中心上传页…")
                    成功, 说明 = self._F发布单条(
                        V页, self.V视频路径, self.V标题, self.V正文, self.V话题,
                        竖封面=self.V竖封面, 横封面=self.V横封面,
                        定时时间=self.V定时时间, 声明=self.V声明, 动作=self.V动作)
                    self.进度.emit(100, 100)
                    self.完成.emit(成功, 说明)
                finally:
                    try:
                        if self.V状态路径:
                            V上下文.storage_state(path=self.V状态路径)
                    except Exception:
                        pass
                    try:
                        V上下文.close()
                    except Exception:
                        pass
                    try:
                        V浏览器.close()
                    except Exception:
                        pass
        except Exception as 异常:
            self.完成.emit(False, f"发布通道异常：{异常}")


class C批量克隆Worker(_C发布页操作, QThread):
    """把解析列表中的作品逐条「下载 → 发布」到当前登录的抖音账号。

    参数
    ----
    任务列表：list[dict]，每项含 ``nwm_url``（无水印直链）、``desc``（文案）、
              ``aweme_id``、``author_nickname``；图集条目请调用方预先剔除。
    间隔秒：两条之间的等待秒数（再叠加 0~2s 随机抖动），降低连续投稿被风控的概率。
    """

    状态 = Signal(str)
    进度 = Signal(int, int)              # 已完成条数, 总数
    日志 = Signal(str)
    完成 = Signal(int, int, int, str)     # 成功, 失败, 总数, 最后失败原因

    def __init__(self, 任务列表: list, 声明: str = "", 无头: bool = False,
                 状态路径: str = "", ua: str = "", cookie串: str = "", 间隔秒: float = 8):
        QThread.__init__(self)
        self.V任务列表 = list(任务列表 or [])
        self.V声明 = (声明 or "").strip()
        self.V无头 = 无头
        self.V状态路径 = 状态路径
        self.Vua = ua or _UA
        self.VCookie串 = (cookie串 or "").lstrip("﻿").strip()
        self._V间隔 = max(3.0, float(间隔秒 or 8.0))
        self._V取消 = False
        self._V当前序号 = 0

    def F取消(self):
        self._V取消 = True

    def cancel(self):
        self.F取消()

    def is_cancelled(self) -> bool:
        return self._V取消

    def _F细分进度(self, 百分比: int):
        # 批量模式下进度条按「条数」走，这里把阶段百分比转成状态文案
        self.状态.emit(f"{self._V当前序号}/{len(self.V任务列表)} 条处理中（{百分比}%）")

    # ── 下载 ────────────────────────────────────────────────────
    def _F下载视频(self, 地址: str, 目标路径: str) -> bool:
        if not 地址:
            return False
        try:
            头 = {"User-Agent": self.Vua, "Referer": "https://www.douyin.com/"}
            with requests.get(地址, headers=头, timeout=90, stream=True) as 响应:
                if 响应.status_code != 200:
                    return False
                with open(目标路径, "wb") as 文件:
                    for 块 in 响应.iter_content(chunk_size=1 << 16):
                        if self._V取消:
                            return False
                        if 块:
                            文件.write(块)
            return os.path.getsize(目标路径) > 1024
        except Exception as 异常:
            self._F日志(f"下载异常：{异常}")
            return False

    # ── 主流程 ──────────────────────────────────────────────────
    def run(self):
        总数 = len(self.V任务列表)
        if 总数 == 0:
            self.完成.emit(0, 0, 0, "任务列表为空")
            return
        try:
            import playwright  # noqa: F401
        except Exception as 异常:
            self.完成.emit(0, 总数, 总数, f"未安装 Playwright：{异常}")
            return
        try:
            from playwright.sync_api import sync_playwright
        except Exception as 异常:
            self.完成.emit(0, 总数, 总数, f"Playwright 导入失败：{异常}")
            return

        _F清代理环境()
        临时目录 = tempfile.mkdtemp(prefix="douyin_clone_")
        成功 = 失败 = 0
        最后错误 = ""
        try:
            with sync_playwright() as VPW:
                V浏览器 = F启动系统浏览器(VPW, 无头=self.V无头)
                上下文参数 = dict(
                    viewport={"width": 1280, "height": 900},
                    user_agent=self.Vua, locale="zh-CN", timezone_id="Asia/Shanghai",
                )
                状态可用 = False
                if self.V状态路径 and os.path.exists(self.V状态路径):
                    try:
                        上下文参数["storage_state"] = self.V状态路径
                        状态可用 = True
                    except Exception:
                        状态可用 = False
                V上下文 = V浏览器.new_context(**上下文参数)
                _F注入反检测(V上下文)
                if not 状态可用:
                    V上下文.add_cookies(_F解析Cookie(self.VCookie串))
                V页 = V上下文.new_page()
                try:
                    for 序号, 条目 in enumerate(self.V任务列表, start=1):
                        if self._V取消:
                            break
                        self._V当前序号 = 序号
                        self.进度.emit(序号 - 1, 总数)
                        文案 = 条目.get("desc") or ""
                        标题, 话题 = _F由文案拆标题话题(文案)
                        # 正文去掉话题词，话题统一由发布页的 # 输入补在末尾，避免重复堆叠
                        正文 = re.sub(r"\s+", " ", re.sub(r"#([^\s#]+)", "", 文案)).strip()
                        地址 = 条目.get("nwm_url") or ""
                        self.状态.emit(f"第 {序号}/{总数} 条：{标题}")
                        self._F日志(f"[{序号}/{总数}] 开始：{标题}")

                        本地文件 = os.path.join(临时目录, f"clone_{序号}.mp4")
                        if not self._F下载视频(地址, 本地文件):
                            if self._V取消:
                                break
                            失败 += 1
                            最后错误 = "视频下载失败（直链可能已过期）"
                            self._F日志(f"第 {序号} 条跳过：{最后错误}")
                            self.进度.emit(序号, 总数)
                            continue

                        成功本条, 说明 = self._F发布单条(
                            V页, 本地文件, 标题, 正文, 话题, 声明=self.V声明, 动作="发布")
                        try:
                            os.remove(本地文件)
                        except Exception:
                            pass

                        if 成功本条:
                            成功 += 1
                            self._F日志(f"第 {序号} 条发布成功")
                        else:
                            失败 += 1
                            最后错误 = 说明
                            self._F日志(f"第 {序号} 条失败：{说明}")
                            if "登录态已失效" in 说明:
                                self.进度.emit(序号, 总数)
                                break
                        self.进度.emit(序号, 总数)

                        if 序号 < 总数 and not self._V取消:
                            time.sleep(self._V间隔 + random.uniform(0, 2))
                finally:
                    try:
                        if self.V状态路径:
                            V上下文.storage_state(path=self.V状态路径)
                    except Exception:
                        pass
                    try:
                        V上下文.close()
                    except Exception:
                        pass
                    try:
                        V浏览器.close()
                    except Exception:
                        pass
        except Exception as 异常:
            最后错误 = 最后错误 or f"批量通道异常：{异常}"
            self._F日志(f"批量通道异常：{异常}")
        finally:
            shutil.rmtree(临时目录, ignore_errors=True)
        self.完成.emit(成功, 失败, 总数, 最后错误)


def _F由文件名拆文案(文件名: str, 前缀: str = "", 后缀: str = "",
                     最多话题: int = 6) -> tuple[str, str, list[str]]:
    """按文件名生成文案：去扩展名 → 去前缀/后缀 → 拆出话题，正文去掉话题词。

    例：``阿炜燃剪_阿诺绝境反杀，泥巴骗过热成像 #铁血战士 #阿诺_1080p.mp4``
    → 标题《阿诺绝境反杀，泥巴骗过热成像》，正文同文本，话题 ['铁血战士','阿诺']
    """
    主名 = os.path.splitext(文件名 or "")[0]
    前缀 = (前缀 or "").strip()
    后缀 = (后缀 or "").strip()
    if 前缀 and 主名.startswith(前缀):
        主名 = 主名[len(前缀):]
    if 后缀 and 主名.endswith(后缀):
        主名 = 主名[: -len(后缀)]
    主名 = 主名.strip(" _-")
    话题 = re.findall(r"#([^\s#]+)", 主名)
    纯文本 = re.sub(r"#([^\s#]+)", "", 主名)
    纯文本 = re.sub(r"_+", " ", 纯文本)
    纯文本 = re.sub(r"\s+", " ", 纯文本).strip(" ，,、-—")
    标题 = (纯文本 or 主名 or "作品")[:30]
    return 标题, 纯文本, 话题[:最多话题]


def _F规范路径(路径: str) -> str:
    """统一成 ``/`` 分隔的绝对路径，跨写法比对同一条视频。"""
    规范 = os.path.normpath(os.path.abspath(路径 or ""))
    if os.sep != "/":
        规范 = 规范.replace(os.sep, "/")
    return 规范


def _F已发布键(路径: str) -> str:
    """「跳过已发布」的记录键：规范化路径 + 文件大小。

    文件被替换（大小变了）会自动重新入队。
    """
    try:
        return f"{_F规范路径(路径)}|{os.path.getsize(路径)}"
    except Exception:
        return _F规范路径(路径)


def _F规范化记录(记录: dict) -> dict:
    """把历史记录里的键统一成新格式：``路径|大小`` → ``规范路径|大小``。

    老版本用的是 ``os.path.join`` 拼出来的混合分隔符（``C:/a\\b``），
    不迁移会全部判成「未发布」，重跑就重复投稿。
    """
    结果: dict = {}
    for 键, 值 in (记录 or {}).items():
        路径, 分隔, 大小 = 键.rpartition("|")
        if not 路径 or not 分隔:
            结果[键] = 值
            continue
        结果[f"{_F规范路径(路径)}|{大小}"] = 值
    return 结果


_V记录文件名 = "发布记录.json"


def _F记录文件(目录: str) -> str:
    """发布记录跟着视频走：放在所选视频文件夹里，换机器/拷贝文件夹也带着。"""
    return os.path.join(目录, _V记录文件名)


def _F加载目录记录(目录: str, 旧记录路径: str = "") -> dict:
    """读目录内的 ``发布记录.json``；没有则从旧版全局记录里迁移本目录的条目。

    迁移是一次性的：把属于本目录的键搬到 ``<目录>/发布记录.json``，
    再从旧文件里删掉（旧文件空了就删除），避免重复投稿。
    """
    import json
    目标 = _F记录文件(目录)
    记录: dict = {}
    try:
        if os.path.isfile(目标):
            with open(目标, "r", encoding="utf-8") as 文件:
                return _F规范化记录(json.load(文件) or {})
    except Exception:
        return {}

    if not (旧记录路径 and os.path.isfile(旧记录路径)):
        return 记录
    try:
        旧 = _F规范化记录(json.load(open(旧记录路径, "r", encoding="utf-8")) or {})
    except Exception:
        return 记录
    本目录前缀 = _F规范路径(目录).rstrip("/") + "/"
    迁移 = {键: 值 for 键, 值 in 旧.items() if 键.split("|")[0].startswith(本目录前缀)}
    if not 迁移:
        return 记录
    try:
        with open(目标, "w", encoding="utf-8") as 文件:
            json.dump(迁移, 文件, ensure_ascii=False, indent=2)
    except Exception:
        return 记录
    剩余 = {键: 值 for 键, 值 in 旧.items() if 键 not in 迁移}
    try:
        if 剩余:
            with open(旧记录路径, "w", encoding="utf-8") as 文件:
                json.dump(剩余, 文件, ensure_ascii=False, indent=2)
        else:
            os.remove(旧记录路径)
    except Exception:
        pass
    return 迁移


def _F记录状态(记录: dict, 键: str) -> str:
    """读一条记录的状态：兼容旧版（值直接是时间字符串）→ 都当「成功」。

    返回值：``成功`` / ``进行中`` / ``失败`` / 空字符串（无记录）。
    """
    值 = (记录 or {}).get(键)
    if isinstance(值, str):
        return "成功"
    if isinstance(值, dict):
        return 值.get("状态") or "成功"
    return ""


def _F查找同名封面(视频路径: str) -> str:
    """找同目录里与视频同名、后缀带「_封面」的图片（如 ``xxx_1080p_封面.jpg``）。

    依次尝试：``主名_封面`` → 去掉清晰度后缀的 ``主名_封面`` → 目录内大小写不敏感兜底。
    找不到返回空串，发布时按抖音推荐封面走。
    """
    目录 = os.path.dirname(os.path.abspath(视频路径 or ""))
    主名 = os.path.splitext(os.path.basename(视频路径 or ""))[0]
    if not 目录 or not 主名:
        return ""
    去后缀 = re.sub(r"[_\- ]?(1080p|720p|2160p|4k|2k|540p|480p|360p)$", "", 主名,
                    flags=re.IGNORECASE)
    基础名 = [主名, 去后缀] if 去后缀 and 去后缀 != 主名 else [主名]
    后缀样式 = ["_封面", "_封面图", "-封面", "_cover"]
    扩展名 = (".jpg", ".jpeg", ".png", ".webp")
    for 名 in 基础名:
        for 样式 in 后缀样式:
            for 扩展 in 扩展名:
                路径 = os.path.join(目录, 名 + 样式 + 扩展)
                if os.path.isfile(路径):
                    return 路径
    # 兜底：目录内大小写不敏感比对（Windows 一般不需要，跨平台兜一层）
    try:
        目标 = { (名 + 样式).lower() for 名 in 基础名 for 样式 in 后缀样式 }
        for 项 in os.scandir(目录):
            if not 项.is_file():
                continue
            规格 = os.path.splitext(项.name)
            if 规格[1].lower() in 扩展名 and 规格[0].lower() in 目标:
                return 项.path
    except Exception:
        pass
    return ""


class C文件夹批量发布Worker(_C发布页操作, QThread):
    """把本地文件夹里准备好的视频按文件名做文案，逐条发布到抖音。

    与「克隆勾选」的区别：源是本地文件，不需要下载，文案来自文件名。
    支持「跳过已发布」——记录写在 ``记录路径`` 指向的 JSON 里（键=路径+大小），
    中断后重跑不会重复投稿。
    """

    状态 = Signal(str)
    进度 = Signal(int, int)              # 已处理条数, 总数
    条目状态 = Signal(int, str)          # 行索引, 状态文案
    日志 = Signal(str)
    完成 = Signal(int, int, int, str)     # 成功, 跳过, 失败, 最后失败原因

    def __init__(self, 任务列表: list, 间隔秒: float = 8, 声明: str = "",
                 无头: bool = False, 状态路径: str = "", ua: str = "",
                 cookie串: str = "", 跳过已发布: bool = True, 记录路径: str = ""):
        QThread.__init__(self)
        self.V任务列表 = list(任务列表 or [])
        self.V声明 = (声明 or "").strip()
        self.V无头 = 无头
        self.V状态路径 = 状态路径
        self.Vua = ua or _UA
        self.VCookie串 = (cookie串 or "").lstrip("﻿").strip()
        self.V跳过已发布 = 跳过已发布
        self.V记录路径 = 记录路径
        self._V间隔 = max(3.0, float(间隔秒 or 8.0))
        self._V取消 = False
        self._V当前序号 = 0
        self._V记录: dict = {}

    def F取消(self):
        self._V取消 = True

    def cancel(self):
        self.F取消()

    def is_cancelled(self) -> bool:
        return self._V取消

    def _F细分进度(self, 百分比: int):
        self.状态.emit(f"{self._V当前序号}/{len(self.V任务列表)} 条处理中（{百分比}%）")

    # ── 已发布记录 ───────────────────────────────────────────────
    def _F读记录(self) -> dict:
        try:
            import json
            if self.V记录路径 and os.path.exists(self.V记录路径):
                with open(self.V记录路径, "r", encoding="utf-8") as 文件:
                    return _F规范化记录(json.load(文件) or {})
        except Exception:
            pass
        return {}

    def _F写记录(self):
        """每条发布前后各落一次盘：成功就记「成功」，提交前先记「进行中」。"""
        if not self.V记录路径:
            return
        try:
            import json
            目录 = os.path.dirname(self.V记录路径)
            if 目录:
                os.makedirs(目录, exist_ok=True)
            with open(self.V记录路径, "w", encoding="utf-8") as 文件:
                json.dump(self._V记录, 文件, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _F记录键(self, 路径: str) -> str:
        return _F已发布键(路径)

    def _F本条状态(self, 键: str) -> str:
        return _F记录状态(self._V记录, 键)

    def _F准备封面(self, 封面路径: str, 临时目录: str) -> str:
        """小尺寸封面（如 323x430）抖音容易判「尺寸不足」，上传前等比放大到长边 1440。"""
        try:
            from PIL import Image
            图 = Image.open(封面路径)
            宽, 高 = 图.size
            if max(宽, 高) >= 1440 or not 临时目录:
                return 封面路径
            比例 = 1440 / max(宽, 高)
            新尺寸 = (max(720, int(宽 * 比例)), max(720, int(高 * 比例)))
            输出 = os.path.join(临时目录, f"cover_{abs(hash(封面路径))}.jpg")
            图.convert("RGB").resize(新尺寸, Image.LANCZOS).save(输出, quality=92)
            self._F日志(f"封面放大：{宽}x{高} → {新尺寸[0]}x{新尺寸[1]}")
            return 输出
        except Exception:
            return 封面路径

    # ── 主流程 ──────────────────────────────────────────────────
    def run(self):
        总数 = len(self.V任务列表)
        if 总数 == 0:
            self.完成.emit(0, 0, 0, "任务列表为空")
            return
        try:
            import playwright  # noqa: F401
        except Exception as 异常:
            self.完成.emit(0, 0, 总数, f"未安装 Playwright：{异常}")
            return
        try:
            from playwright.sync_api import sync_playwright
        except Exception as 异常:
            self.完成.emit(0, 0, 总数, f"Playwright 导入失败：{异常}")
            return

        _F清代理环境()
        self._V记录 = self._F读记录()
        成功 = 跳过 = 失败 = 0
        最后错误 = ""
        临时目录 = tempfile.mkdtemp(prefix="douyin_cover_")
        try:
            with sync_playwright() as VPW:
                V浏览器 = F启动系统浏览器(VPW, 无头=self.V无头)
                上下文参数 = dict(
                    viewport={"width": 1280, "height": 900},
                    user_agent=self.Vua, locale="zh-CN", timezone_id="Asia/Shanghai",
                )
                状态可用 = False
                if self.V状态路径 and os.path.exists(self.V状态路径):
                    try:
                        上下文参数["storage_state"] = self.V状态路径
                        状态可用 = True
                    except Exception:
                        状态可用 = False
                V上下文 = V浏览器.new_context(**上下文参数)
                _F注入反检测(V上下文)
                if not 状态可用:
                    V上下文.add_cookies(_F解析Cookie(self.VCookie串))
                V页 = V上下文.new_page()
                try:
                    for 序号, 条目 in enumerate(self.V任务列表, start=1):
                        if self._V取消:
                            break
                        self._V当前序号 = 序号
                        self.进度.emit(序号 - 1, 总数)
                        行 = 条目.get("index", 序号 - 1)
                        路径 = 条目.get("path") or ""
                        标题 = 条目.get("title") or ""
                        正文 = 条目.get("body") or ""
                        话题 = 条目.get("tags") or []
                        封面 = 条目.get("cover") or ""
                        if not 封面:
                            封面 = _F查找同名封面(路径)
                        self.状态.emit(f"第 {序号}/{总数} 条：{标题}")
                        self._F日志(f"[{序号}/{总数}] {os.path.basename(路径)}")
                        if 封面:
                            self._F日志(f"          封面：{os.path.basename(封面)}")

                        if not os.path.isfile(路径):
                            失败 += 1
                            最后错误 = "文件不存在"
                            self.条目状态.emit(行, "❌ 文件不存在")
                            self._F日志(f"第 {序号} 条跳过：{最后错误}")
                            self.进度.emit(序号, 总数)
                            continue

                        键 = self._F记录键(路径)
                        if self.V跳过已发布 and self._F本条状态(键) == "成功":
                            跳过 += 1
                            self.条目状态.emit(行, "⏭ 已发布过")
                            self._F日志(f"第 {序号} 条已发布过，跳过")
                            self.进度.emit(序号, 总数)
                            continue

                        # 提交前先落一条「进行中」：万一此刻关软件 / 断电 / 浏览器崩，
                        # 下次扫描能认出这条「结果未知」，不会闷头重复投稿
                        self._V记录[键] = {
                            "状态": "进行中",
                            "时间": time.strftime("%Y-%m-%d %H:%M:%S"),
                            "文件": 路径,
                        }
                        self._F写记录()

                        self.条目状态.emit(行, "⏳ 发布中")
                        封面上传 = self._F准备封面(封面, 临时目录) if 封面 else ""
                        封面是横图 = False
                        if 封面上传:
                            try:
                                from PIL import Image
                                宽, 高 = Image.open(封面上传).size
                                封面是横图 = 宽 > 高
                            except Exception:
                                封面是横图 = False
                        if 封面是横图:
                            成功本条, 说明 = self._F发布单条(
                                V页, 路径, 标题, 正文, 话题, 横封面=封面上传,
                                声明=self.V声明, 动作="发布")
                        else:
                            成功本条, 说明 = self._F发布单条(
                                V页, 路径, 标题, 正文, 话题, 竖封面=封面上传,
                                声明=self.V声明, 动作="发布")
                        if 成功本条:
                            成功 += 1
                            self.条目状态.emit(行, "✅ 已发布")
                            self._F日志(f"第 {序号} 条发布成功")
                            self._V记录[键] = {
                                "状态": "成功",
                                "时间": time.strftime("%Y-%m-%d %H:%M:%S"),
                                "文件": 路径,
                            }
                            self._F写记录()
                        else:
                            失败 += 1
                            最后错误 = 说明
                            self.条目状态.emit(行, f"❌ {说明[:20]}")
                            self._F日志(f"第 {序号} 条失败：{说明}")
                            # 提交超时 / 中途取消 = 结果未知，保留「进行中」待人工确认；
                            # 其它失败（上传失败、未进发布页等）确认没发出去，删记录留待重试
                            if "超时" not in 说明 and "已取消" not in 说明:
                                self._V记录.pop(键, None)
                                self._F写记录()
                            if "登录态已失效" in 说明:
                                self.进度.emit(序号, 总数)
                                break
                        self.进度.emit(序号, 总数)

                        if 序号 < 总数 and not self._V取消:
                            time.sleep(self._V间隔 + random.uniform(0, 2))
                finally:
                    try:
                        if self.V状态路径:
                            V上下文.storage_state(path=self.V状态路径)
                    except Exception:
                        pass
                    try:
                        V上下文.close()
                    except Exception:
                        pass
                    try:
                        V浏览器.close()
                    except Exception:
                        pass
        except Exception as 异常:
            最后错误 = 最后错误 or f"批量通道异常：{异常}"
            self._F日志(f"批量通道异常：{异常}")
        finally:
            shutil.rmtree(临时目录, ignore_errors=True)
        self.完成.emit(成功, 跳过, 失败, 最后错误)


class C创作者中心Worker(QThread):
    """打开创作者中心供人工查看 / 处置：保持窗口直到用户关闭或点取消。"""

    状态 = Signal(str)
    失败 = Signal(str)

    def __init__(self, 状态路径: str = "", ua: str = "", cookie串: str = ""):
        super().__init__()
        self.V状态路径 = 状态路径
        self.Vua = ua or _UA
        self.VCookie串 = (cookie串 or "").lstrip("﻿").strip()
        self._V取消 = False

    def F取消(self):
        self._V取消 = True

    def cancel(self):
        self.F取消()

    def run(self):
        try:
            from playwright.sync_api import sync_playwright
        except Exception as 异常:
            self.失败.emit(f"未安装 Playwright：{异常}")
            return
        _F清代理环境()
        try:
            with sync_playwright() as VPW:
                V浏览器 = F启动系统浏览器(VPW, 无头=False)
                上下文参数 = dict(
                    viewport={"width": 1360, "height": 900},
                    user_agent=self.Vua, locale="zh-CN", timezone_id="Asia/Shanghai",
                )
                状态可用 = False
                if self.V状态路径 and os.path.exists(self.V状态路径):
                    try:
                        上下文参数["storage_state"] = self.V状态路径
                        状态可用 = True
                    except Exception:
                        状态可用 = False
                V上下文 = V浏览器.new_context(**上下文参数)
                _F注入反检测(V上下文)
                if not 状态可用:
                    V上下文.add_cookies(_F解析Cookie(self.VCookie串))
                V页 = V上下文.new_page()
                try:
                    V页.goto(_V创作者首页, wait_until="domcontentloaded", timeout=60000)
                except Exception:
                    pass
                self.状态.emit("创作者中心已打开，处置完请关闭浏览器窗口或点「停止」")
                while not self._V取消:
                    time.sleep(1)
                    try:
                        V页.title()
                    except Exception:
                        break   # 用户手动关窗，跳出等待
                try:
                    if self.V状态路径:
                        V上下文.storage_state(path=self.V状态路径)
                except Exception:
                    pass
                try:
                    V上下文.close()
                except Exception:
                    pass
                try:
                    V浏览器.close()
                except Exception:
                    pass
        except Exception as 异常:
            self.失败.emit(f"打开创作者中心失败：{异常}")
