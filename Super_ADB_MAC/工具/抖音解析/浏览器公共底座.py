# -*- coding: utf-8 -*-
"""
Playwright 公共底座
==================
登录 / 列表抓取 / 点赞收藏动作三条 Playwright 通道共用的启动、反检测、会话复用
与页面内工具，避免三处重复实现。

约束
----
Playwright 同步 API 的浏览器 / context / page 对象绑定创建线程，不能跨线程复用；
本底座只提供「一次会话」的上下文管理器，由各通道在自己的后台线程内 ``with`` 打开，
结束即关闭浏览器与 Playwright 驱动。

对外：
- 常量：``V默认UA``、``V扫码超时秒``
- 函数：``F清代理环境``、``F解析Cookie``、``F安全导航``、``F已登录``、``F读取self文本``
- 上下文管理器：``C会话上下文``
- 可复用注入脚本：``JS反检测``、``JS抓包Hook``、``JS自检Self``
"""
import os
import shutil
import sys

V默认UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36")

V扫码超时秒 = 270

# 浏览器缺失时的下载引导链接
_VEdge下载 = "https://www.microsoft.com/edge"
_VChrome下载 = "https://www.google.com/chrome/"

# 隐藏 webdriver 标识，降低被自动化检测命中概率
JS反检测 = ("Object.defineProperty(navigator, 'webdriver', "
            "{get: () => undefined});")

# 页面内调 self 接口，返回响应文本（Promise，evaluate 自动 await）
JS自检Self = """
async () => {
  const r = await fetch('/aweme/v1/web/user/profile/self/?aid=6383&device_platform=webapp&platform=PC',
    {credentials:'include', headers:{'accept':'application/json'}});
  return await r.text();
}
"""

# hook fetch / XHR，捕获 digg / collect 响应写入 window.__act_result
JS抓包Hook = """
(function(){
  if (window.__act_hooked) return;
  window.__act_hooked = true;
  window.__act_result = null;
  function 记录(url, status, text, body){
    try {
      if (!/commit\\/item\\/digg|aweme\\/collect/.test(url || '')) return;
      window.__act_result = { url: String(url), status: status, body: String(body || '').slice(0, 400), text: String(text || '').slice(0, 800) };
    } catch(e){}
  }
  var 原始Fetch = window.fetch;
  if (原始Fetch) {
    window.fetch = function(input, init){
      var url = (typeof input === 'string') ? input : (input && input.url);
      var 体 = init && init.body;
      return 原始Fetch.apply(this, arguments).then(function(resp){
        try { resp.clone().text().then(function(t){ 记录(url, resp.status, t, 体); }); } catch(e){}
        return resp;
      });
    };
  }
  var 原始Open = XMLHttpRequest.prototype.open;
  var 原始Send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function(m, u){ this.__u = u; return 原始Open.apply(this, arguments); };
  XMLHttpRequest.prototype.send = function(b){
    var xhr = this;
    this.addEventListener('readystatechange', function(){
      if (xhr.readyState === 4) { try { 记录(xhr.__u, xhr.status, xhr.responseText, b); } catch(e){} }
    });
    return 原始Send.apply(this, arguments);
  };
})();
"""


def F清代理环境():
    """去掉代理环境变量，避免代理污染设备指纹。"""
    for _k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "SOCKS_PROXY",
               "http_proxy", "https_proxy", "all_proxy", "socks_proxy"):
        os.environ.pop(_k, None)


def _F探测浏览器():
    """探测系统可用浏览器，返回 ``(启动方式, 标识, 可执行路径)``；都找不到返回 None。

    启动方式：``channel`` 走 Playwright channel（Edge/Chrome），
    ``path`` 走 ``executable_path``（Linux 下的 Chromium）。
    """
    if sys.platform == "win32":
        程序文件 = os.environ.get("ProgramFiles", r"C:\Program Files")
        程序文件x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        本地 = os.environ.get("LOCALAPPDATA", "")
        候选 = [
            ("channel", "msedge", [
                os.path.join(程序文件x86, r"Microsoft\Edge\Application\msedge.exe"),
                os.path.join(程序文件, r"Microsoft\Edge\Application\msedge.exe"),
            ]),
            ("channel", "chrome", [
                os.path.join(程序文件, r"Google\Chrome\Application\chrome.exe"),
                os.path.join(程序文件x86, r"Google\Chrome\Application\chrome.exe"),
                os.path.join(本地, r"Google\Chrome\Application\chrome.exe"),
            ]),
        ]
    elif sys.platform == "darwin":
        候选 = [
            ("channel", "msedge", ["/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]),
            ("channel", "chrome", ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]),
        ]
    else:
        # Linux 发行版浏览器命名不统一，统一用 executable_path 直连，避免 channel 名解析失败。
        候选 = [
            ("path", "msedge", [shutil.which("microsoft-edge"), shutil.which("microsoft-edge-stable")]),
            ("path", "chrome", [shutil.which("google-chrome"), shutil.which("google-chrome-stable")]),
            ("path", "chromium", [shutil.which("chromium"), shutil.which("chromium-browser")]),
        ]
    for 方式, 标识, 路径表 in 候选:
        for 路径 in 路径表:
            if 路径 and os.path.isfile(路径):
                return 方式, 标识, 路径
    return None


def F检查浏览器环境() -> tuple[bool, str]:
    """启动前检查 Playwright 运行库与系统浏览器是否就位。

    返回 ``(是否就绪, 说明文案)``；就绪时文案为空串。
    """
    try:
        import playwright  # noqa: F401  仅探测运行库是否随包就位
    except Exception as 异常:
        if getattr(sys, "frozen", False):
            # 打包分发场景：最终用户没有 Python/pip，组件应随包携带；
            # 走到这里说明打包漏收，提示重装完整包，不暴露 pip 命令。
            文案 = (f"程序内置浏览器组件缺失（Playwright 运行库未随包打包）：{异常}\n"
                    "请重新下载并安装完整程序包；若仍缺失，请联系发布者核对打包配置。")
        else:
            文案 = (f"未检测到 Playwright 运行库：{异常}\n"
                    "请先执行 pip install playwright 安装依赖后再运行。")
        return False, 文案
    if _F探测浏览器() is None:
        return False, ("未检测到可用的浏览器（Microsoft Edge 或 Google Chrome）。\n"
                       "本程序复用系统浏览器完成登录与点赞/收藏，请先安装其一后重试：\n"
                       f"  · Microsoft Edge（Win10/11 自带）：{_VEdge下载}\n"
                       f"  · Google Chrome：{_VChrome下载}")
    return True, ""


def F启动系统浏览器(VPW, 无头: bool, args: list[str] | None = None):
    """优先拉起探测到的系统浏览器；主方式失败再回退另一通道，都不可用则抛异常。

    方案 B：不随包携带 Playwright 自带 Chromium 内核，复用对方系统浏览器，
    打包体积不增加上百 MB；对方机器需装有 Edge（Win10/11 自带）或 Chrome。
    """
    启动参数 = dict(
        headless=无头,
        args=args or ["--disable-blink-features=AutomationControlled", "--no-sandbox"],
    )
    探测 = _F探测浏览器()
    if 探测 is None:
        raise RuntimeError("未检测到可用的浏览器（Edge/Chrome），请安装后重试。")
    方式, 标识, 路径 = 探测

    尝试表: list[dict] = []
    if 方式 == "path":
        尝试表.append({**启动参数, "executable_path": 路径})
        尝试表.append({**启动参数, "channel": "chrome"})
        尝试表.append({**启动参数, "channel": "msedge"})
    else:
        尝试表.append({**启动参数, "channel": 标识})
        备选 = "chrome" if 标识 == "msedge" else "msedge"
        尝试表.append({**启动参数, "channel": 备选})

    V最后异常 = None
    for 参 in 尝试表:
        try:
            return VPW.chromium.launch(**参)
        except Exception as V异常:
            V最后异常 = V异常
    raise V最后异常


def F解析Cookie(文本: str) -> list[dict]:
    """把 Cookie 串拆成 Playwright add_cookies 需要的结构。"""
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


def F安全导航(页, url: str):
    """导航到目标地址；超时不致命，交由等待 / 监听兜底。"""
    try:
        页.goto(url, wait_until="commit", timeout=45000)
    except Exception:
        pass


def F读取self文本(页) -> str:
    """页面内 fetch self 接口，返回响应文本；异常返回空串。"""
    try:
        return str(页.evaluate(JS自检Self) or "")
    except Exception:
        return ""


def F已登录(页) -> bool:
    """按 self 接口返回判定是否为有效登录态。"""
    try:
        结果 = 页.evaluate(
            "fetch('/aweme/v1/web/user/profile/self/?aid=6383&device_platform=webapp&platform=PC',"
            "{credentials:'include'}).then(r=>r.json())")
        return bool(isinstance(结果, dict) and 结果.get("status_code") == 0
                    and 结果.get("user"))
    except Exception:
        return False


class C会话上下文:
    """一次 Playwright 会话的启动 / 关闭上下文管理器（同步 API，仅在所属线程内使用）。

    用法::

        with C会话上下文(cookie_str=..., state_path=...) as 上下文:
            页 = 上下文.new_page()
            ...
    """

    def __init__(self, cookie_str: str = "", state_path: str = "", ua: str = "",
                 init_脚本: list[str] | None = None, viewport: dict | None = None,
                 有头: bool = True):
        self.VCookie串 = (cookie_str or "").lstrip("﻿").strip()
        self.V状态路径 = state_path
        self.Vua = ua or V默认UA
        self._Vinit脚本 = init_脚本 or []
        self._Vviewport = viewport or {"width": 1280, "height": 860}
        self._V有头 = 有头
        self._VPW = None
        self.V浏览器 = None
        self.V上下文 = None

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        F清代理环境()
        就绪, 检查文案 = F检查浏览器环境()
        if not 就绪:
            raise RuntimeError(检查文案)
        self._VPW = sync_playwright().start()
        self.V浏览器 = F启动系统浏览器(self._VPW, 无头=not self._V有头)
        上下文参数 = dict(
            viewport=self._Vviewport,
            user_agent=self.Vua, locale="zh-CN", timezone_id="Asia/Shanghai",
        )
        # 优先复用持久化会话；文件缺失 / 损坏则回退空上下文 + 手动 Cookie。
        # 注意：仅当本次携带有效 Cookie 时才允许复用旧 state；Cookie 已清空
        # （用户退出登录 / 手动清空配置）时若仍恢复旧 state，会出现页面仍是
        # 登录态的残留问题。
        状态可用 = False
        有凭证 = bool(self.VCookie串.strip())
        if 有凭证 and self.V状态路径 and os.path.exists(self.V状态路径):
            try:
                上下文参数["storage_state"] = self.V状态路径
                状态可用 = True
            except Exception:
                状态可用 = False
        self.V上下文 = self.V浏览器.new_context(**上下文参数)
        self.V上下文.add_init_script(JS反检测)
        for 脚本 in self._Vinit脚本:
            self.V上下文.add_init_script(脚本)
        # 传入 Cookie 始终覆盖注入：即便复用了旧 state，也以本次最新凭证为准，
        # 避免磁盘旧会话盖掉新粘贴 / 新轮换的 Cookie。
        if 有凭证:
            self.V上下文.add_cookies(F解析Cookie(self.VCookie串))
        return self.V上下文

    def __exit__(self,  exc_type, exc, tb):
        try:
            if self.V浏览器 is not None:
                self.V浏览器.close()
        except Exception:
            pass
        try:
            if self._VPW is not None:
                self._VPW.stop()
        except Exception:
            pass
        return False
