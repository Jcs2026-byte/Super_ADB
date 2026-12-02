"""抖音 Web 端接口封装（按抓包样本整理）。

用途：把抖音 Web 站点的常用接口（评论点赞、视频点赞、收藏、收藏列表、
发布评论、分享短链、当前账号信息等）封装成可直接调用的方法，
统一处理公共参数、Cookie 注入与 A-Bogus 签名。

依赖：requests、gmssl（与本目录 abogus.py 配套）。

典型用法：

    from 抖音Web接口 import C抖音Web接口

    接口 = C抖音Web接口()                  # 默认读取 ../../配置/douyin_cookie.txt
    接口 = C抖音Web接口("UIFID=...; sessionid=...")

    接口.F切换账号(另一份cookie)
    信息 = 接口.F获取当前账号()
    结果 = 接口.F点赞视频("7684216847280950591")
    结果 = 接口.F取消点赞视频("7684216847280950591")
    结果 = 接口.F点赞评论(aweme_id="7709461451039182121", cid="7714227794074682148")
    结果 = 接口.F取消点赞评论(aweme_id="7709461451039182121", cid="7714227794074682148")

约定：
    - 所有方法返回接口原始 dict（status_code=0 视为成功），失败返回 None，
      失败原因见 接口.最后错误。
    - 已实测确认的接口：作品点赞 / 取消点赞（业务字段在表单 Body，type=1 点赞、0 取消）；
      评论点赞（业务字段在 Query，digg_type=1）。评论取消、收藏、发布评论等接口
      样本未覆盖全字段，相关表单留了 表单 参数可供按浏览器实际提交值覆盖。
"""

from __future__ import annotations

import json
import os
import time
from urllib.parse import urlencode, quote

import requests

try:  # 兼容两种调用方式：直接运行本文件 / 作为包内模块导入
    from abogus import ABogus
except ImportError:  # pragma: no cover
    from .abogus import ABogus


class C抖音Web接口:
    """抖音 Web 接口客户端（单实例复用 Session）。"""

    # ---- 常量：域名 / 公共参数 / 请求头 ----

    域名 = "https://www.douyin.com"

    用户代理 = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/130.0.0.0 Safari/537.36"
    )

    # 抓包样本中的公共 Query 参数（缺一不可，签名也基于这套值）
    基础参数 = {
        "device_platform": "webapp",
        "aid": "6383",
        "channel": "channel_pc_web",
        "update_version_code": "170400",
        "pc_client_type": "1",
        "pc_libra_divert": "Windows",
        "support_h265": "0",
        "support_dash": "1",
        "cpu_core_num": "16",
        "version_code": "170400",
        "version_name": "17.4.0",
        "cookie_enabled": "true",
        "screen_width": "1600",
        "screen_height": "1000",
        "browser_language": "zh-CN",
        "browser_platform": "Win32",
        "browser_name": "Chrome",
        "browser_version": "130.0.0.0",
        "browser_online": "true",
        "engine_name": "Blink",
        "engine_version": "130.0.0.0",
        "os_name": "Windows",
        "os_version": "10",
        "device_memory": "8",
        "platform": "PC",
        "downlink": "10",
        "effective_type": "4g",
        "round_trip_time": "0",
    }

    请求头模板 = {
        "User-Agent": 用户代理,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Referer": "https://www.douyin.com/",
        "Origin": "https://www.douyin.com",
        "Sec-Fetch-Site": "same-site",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Dest": "empty",
    }

    # ---- 构造 / Cookie ----

    def __init__(self, cookie: str | dict | None = None, 用户代理: str | None = None):
        self._V会话 = requests.Session()
        self._V签名器 = ABogus()
        self._V用户代理 = 用户代理 or self.用户代理
        self._V会话.headers.update({"User-Agent": self._V用户代理})
        self._V原始Cookie = ""
        self._VCookie字典: dict[str, str] = {}
        self.最后错误 = ""

        cookie = cookie or self.F读取本地Cookie()
        if cookie:
            self.F切换账号(cookie)

    # 常用属性
    @property
    def F是否已登录(self) -> bool:
        return bool(self._VCookie字典.get("sessionid") or self._VCookie字典.get("sessionid_ss"))

    @staticmethod
    def F默认Cookie路径() -> str:
        """配置目录下的 douyin_cookie.txt（相对本文件定位，跨平台可用）。"""
        当前目录 = os.path.dirname(os.path.abspath(__file__))
        return os.path.join(当前目录, "..", "配置", "douyin_cookie.txt")

    def F读取本地Cookie(self) -> str:
        """读取配置目录里的 Cookie 文本，读不到返回空串。"""
        路径 = self.F默认Cookie路径()
        try:
            with open(路径, "r", encoding="utf-8-sig") as 文件:
                return 文件.read().strip()
        except OSError:
            return ""

    def F切换账号(self, cookie: str | dict) -> None:
        """切换/设置 Cookie，支持原始字符串或字典。"""
        if isinstance(cookie, dict):
            self._VCookie字典 = {str(k): str(v) for k, v in cookie.items()}
            self._V原始Cookie = "; ".join(f"{k}={v}" for k, v in self._VCookie字典.items())
            return

        self._V原始Cookie = (cookie or "").lstrip("\ufeff").strip()
        self._VCookie字典 = self._F解析Cookie(self._V原始Cookie)

    @staticmethod
    def _F解析Cookie(cookie: str) -> dict[str, str]:
        结果: dict[str, str] = {}
        for 片段 in (cookie or "").split(";"):
            片段 = 片段.strip()
            if not 片段 or "=" not in 片段:
                continue
            名称, 值 = 片段.split("=", 1)
            结果[名称.strip()] = 值.strip()
        return 结果

    # ---- 内部：参数与签名 ----

    def _F合并基础参数(self, 额外参数: dict | None = None) -> dict:
        """基础参数 + Cookie 派生参数（webid / uifid / verifyFp / fp / msToken）。"""
        参数 = self.基础参数.copy()
        ck = self._VCookie字典

        # 这四项与 Cookie 成套出现，缺失会 403 Uifid Not Found / 风控拦截
        for 来源键, 目标键 in (
            ("webid", "webid"),
            ("UIFID", "uifid"),
            ("UIFID_TEMP", "uifid"),
        ):
            值 = ck.get(来源键)
            if 值:
                参数.setdefault(目标键, 值)

        s_v_web_id = ck.get("s_v_web_id") or ck.get("verifyFp") or ""
        if s_v_web_id:
            参数.setdefault("verifyFp", s_v_web_id)
            参数.setdefault("fp", s_v_web_id)

        ms_token = ck.get("msToken") or ""
        if ms_token:
            参数.setdefault("msToken", ms_token)

        # 点赞等写操作 Query 末尾携带的登录用户哈希（32 位 hex），Cookie 里有才带
        uid = ck.get("uid") or ck.get("uid_tt") or ""
        if uid:
            参数.setdefault("uid", uid)

        if 额外参数:
            参数.update({k: ("" if v is None else str(v)) for k, v in 额外参数.items()})
        return 参数

    def _F构造请求头(self, 内容类型: str | None = None, 引用地址: str | None = None) -> dict:
        头 = dict(self.请求头模板)
        头["User-Agent"] = self._V用户代理
        if self._V原始Cookie:
            头["Cookie"] = self._V原始Cookie
        if 内容类型:
            头["Content-Type"] = 内容类型
        if 引用地址:
            头["Referer"] = 引用地址
        # 对齐主解析器：uifid 头 + x-tt-argus，缺风控头易被网关拦截
        uifid = self._VCookie字典.get("UIFID") or self._VCookie字典.get("UIFID_TEMP") or ""
        if uifid:
            头["uifid"] = uifid
        头["x-tt-argus"] = "1"
        # 写操作（点赞/收藏/评论）跨站校验头：取自 passport_csrf_token，
        # 缺失时网关直接 403（空响应），业务层都到不了。
        csrf = (
            self._VCookie字典.get("passport_csrf_token")
            or self._VCookie字典.get("passport_csrf_token_default")
            or ""
        )
        if csrf:
            头["x-csrf-token"] = csrf
        return 头

    def _F生成带签名的地址(self, 接口: str, 参数: dict, 方法: str) -> str:
        """手动拼 URL：a_bogus 只做一次 quote，避免 requests 二次编码。"""
        参数串 = urlencode(参数)
        try:
            签名 = self._V签名器.get_value(参数, 方法)
        except Exception as 错误:  # 签名失败仍然发请求，交给服务端判定
            self.最后错误 = f"签名生成失败: {错误}"
            return f"{self.域名}{接口}?{参数串}"
        return f"{self.域名}{接口}?{参数串}&a_bogus={quote(签名, safe='')}"

    # ---- 内部：通用请求 ----

    def _F请求(
        self,
        接口: str,
        查询参数: dict | None = None,
        表单: dict | None = None,
        方法: str = "GET",
        表单格式: str = "form",
        超时: int = 15,
        引用地址: str | None = None,
    ) -> dict | None:
        """带签名的通用请求：只处理 JSON 返回，status_code=0 视为成功。"""
        方法 = 方法.upper()
        self.最后错误 = ""

        参数 = self._F合并基础参数(查询参数)
        地址 = self._F生成带签名的地址(接口, 参数, 方法)

        try:
            if 方法 == "GET":
                响应 = self._V会话.get(
                    地址, headers=self._F构造请求头(引用地址=引用地址), timeout=超时
                )
            elif 表单格式 == "json":
                响应 = self._V会话.post(
                    地址,
                    json=表单 or {},
                    headers=self._F构造请求头("application/json", 引用地址),
                    timeout=超时,
                )
            else:
                响应 = self._V会话.post(
                    地址,
                    data=表单 or {},
                    headers=self._F构造请求头("application/x-www-form-urlencoded", 引用地址),
                    timeout=超时,
                )
        except requests.RequestException as 错误:
            self.最后错误 = f"请求异常: {错误}"
            return None

        return self._F解析响应(接口, 响应)

    def _F解析响应(self, 接口: str, 响应: requests.Response) -> dict | None:
        if 响应.status_code == 403 and "Uifid" in 响应.text:
            self.最后错误 = "403 Uifid Not Found（Cookie 参数不全或已失效）"
            return None
        if 响应.status_code == 403:
            self.最后错误 = "403 被风控拦截（检查 Cookie / 签名 / 频率）"
            return None
        if 响应.status_code >= 400:
            self.最后错误 = f"HTTP {响应.status_code} {响应.text[:200]}"
            return None

        try:
            数据 = 响应.json()
        except ValueError:
            if "verify" in 响应.text[:2000]:
                self.最后错误 = "触发验证码/滑块，请先在浏览器完成验证并更新 Cookie"
            else:
                self.最后错误 = f"返回非 JSON：{响应.text[:200]}"
            return None

        if not isinstance(数据, dict):
            self.最后错误 = f"返回结构异常：{str(数据)[:200]}"
            return None

        # 抖音 Web 接口成功标记有两种写法：status_code=0 或 code=0
        状态码 = 数据.get("status_code", 数据.get("code", 0))
        if 状态码 != 0:
            self.最后错误 = (
                f"{接口} 失败 状态码={状态码} "
                f"{(数据.get('status_msg') or 数据.get('reason') or 数据.get('message') or '')}"
            )
            return None

        # 少数接口（如 web_shorten）成功码是 0，但 body 里塞了校验失败说明
        if str(数据.get("message") or "").lower() == "error":
            self.最后错误 = f"{接口} 校验未通过：{数据.get('reason')}"
            return None
        return 数据

    # ---- 账号 ----

    def F获取当前账号(self) -> dict | None:
        """GET /aweme/v1/web/user/profile/self/ —— 校验 Cookie 是否有效用这个最方便。"""
        return self._F请求("/aweme/v1/web/user/profile/self/", {"device_platform": "webapp"})

    # ---- 评论 ----

    def F点赞评论(self, aweme_id: str, cid: str) -> dict | None:
        """评论点赞（已实测）。

        POST /aweme/v1/web/comment/digg，业务字段在 Query：
        cid、aweme_id、digg_type=1（点赞）、channel_id=0、app_name=aweme、
        item_type=0、level=1、enter_from/previous_page=discover。
        """
        return self._F请求(
            "/aweme/v1/web/comment/digg/",
            {
                "cid": cid,
                "aweme_id": aweme_id,
                "digg_type": "1",
                "channel_id": "0",
                "app_name": "aweme",
                "item_type": "0",
                "level": "1",
                "enter_from": "discover",
                "previous_page": "discover",
            },
            方法="POST",
        )

    def F取消点赞评论(self, aweme_id: str, cid: str, digg_type: str = "2") -> dict | None:
        """取消评论点赞。

        注意：取消对应的 digg_type 取值本次未抓到对照样本（实测出现过 1/3/4），
        默认传 2 仅供参考；若线上不生效，请在浏览器里抓一次取消动作，
        把真实 digg_type 通过参数传入。
        """
        return self._F请求(
            "/aweme/v1/web/comment/digg/",
            {
                "cid": cid,
                "aweme_id": aweme_id,
                "digg_type": digg_type,
                "channel_id": "0",
                "app_name": "aweme",
                "item_type": "0",
                "level": "1",
                "enter_from": "discover",
                "previous_page": "discover",
            },
            方法="POST",
        )

    def F发布评论(
        self,
        aweme_id: str,
        内容: str,
        回复评论id: str = "0",
        表单: dict | None = None,
        表单格式: str = "form",
    ) -> dict | None:
        """发布评论（或回复评论）。

        抓包：POST comment/publish，aweme_id 与正文都在 body 里，
        样本未记录 body 字段，默认表单为 {aweme_id, text, reply_id}，
        线上若报参数缺失，把浏览器实际提交的表单通过 表单 传进来
        （表单格式 可切 "json"）。
        """
        默认表单 = {
            "aweme_id": aweme_id,
            "text": 内容,
            "reply_id": 回复评论id,
        }
        默认表单.update(表单 or {})
        return self._F请求(
            "/aweme/v1/web/comment/publish/",
            {
                "app_name": "aweme",
                "enter_from": "discover",
                "previous_page": "discover",
            },
            表单=默认表单,
            方法="POST",
            表单格式=表单格式,
        )

    # ---- 作品：点赞 / 收藏 ----

    def F点赞视频(self, aweme_id: str, item_type: int = 0) -> dict | None:
        """作品点赞（已实测）。

        POST /aweme/v1/web/commit/item/digg/
        表单：aweme_id、item_type（0=视频）、type=1（点赞）。
        """
        引用 = f"https://www.douyin.com/video/{aweme_id}"
        return self._F请求(
            "/aweme/v1/web/commit/item/digg/",
            表单={"aweme_id": aweme_id, "item_type": str(item_type), "type": "1"},
            方法="POST",
            引用地址=引用,
        )

    def F取消点赞视频(self, aweme_id: str, item_type: int = 0) -> dict | None:
        """取消作品点赞（已实测）：同一接口，表单 type=0。"""
        引用 = f"https://www.douyin.com/video/{aweme_id}"
        return self._F请求(
            "/aweme/v1/web/commit/item/digg/",
            表单={"aweme_id": aweme_id, "item_type": str(item_type), "type": "0"},
            方法="POST",
            引用地址=引用,
        )

    def F收藏作品(self, aweme_id: str, 表单: dict | None = None, 表单格式: str = "form") -> dict | None:
        """收藏作品。抓包：POST aweme/collect，aweme_id 在 body 里。"""
        默认表单 = {"aweme_id": aweme_id}
        默认表单.update(表单 or {})
        return self._F请求(
            "/aweme/v1/web/aweme/collect/",
            {"device_platform": "webapp"},
            表单=默认表单,
            方法="POST",
            表单格式=表单格式,
        )

    def F取消收藏作品(self, aweme_id: str, 表单: dict | None = None, 表单格式: str = "form") -> dict | None:
        """取消收藏。抓包未记录取消收藏的 body，通常是同一接口带 action/取消标记，
        如默认表单不生效，请用 表单 传入浏览器实际的字段（例如 {"action": "0"}）。"""
        默认表单 = {"aweme_id": aweme_id, "action": "0"}
        默认表单.update(表单 or {})
        return self._F请求(
            "/aweme/v1/web/aweme/collect/",
            {"device_platform": "webapp"},
            表单=默认表单,
            方法="POST",
            表单格式=表单格式,
        )

    def F获取收藏列表(self, 游标: int = 0, 数量: int = 20, 表单: dict | None = None) -> dict | None:
        """收藏列表。抓包：GET collects/list，带 cursor/count/timestamp/x-secsdk-web-signature。

        x-secsdk-web-signature 由前端 secsdk 生成，纯算法复现拿不到，
        实测缺少该参数会 403；如需稳定使用，建议带上浏览器会话或走浏览器抓取。
        """
        return self._F请求(
            "/aweme/v1/web/collects/list/",
            {
                "cursor": 游标,
                "count": 数量,
                "timestamp": int(time.time()),
            },
            表单=表单,
        )

    # ---- 分享 ----

    def F生成分享短链(self, 分享地址: str, 持久: bool = True) -> dict | None:
        """把 iesdouyin 分享链接转成抖音短链（GET web_shorten）。

        备注：抓包里 target 只保留了 base 地址，mid / u_code / titleType / from
        是平级的独立参数，所以这里按抓包同样拆分；实测该接口仍返回
        “Bad request: check failed”，说明前端还有额外校验（secsdk 签名等），
        需要时把额外参数/请求头补进 请求头模板 再试。
        """
        return self._F请求(
            "/aweme/v1/web/web_shorten/",
            {
                "target": quote(分享地址, safe=""),
                "titleType": "title",
                "from": "web_code_link",
                "belong": "aweme",
                "persist": "1" if 持久 else "0",
            },
        )

    def F生成作品二维码(self, aweme_id: str, 表单: dict | None = None, 表单格式: str = "form") -> dict | None:
        """作品分享二维码。抓包：POST fancy/qrcode/info，样本未记录 body。

        实测只传 aweme_id 会返回 3001211 schema_type_not_register_or_object_is_nil，
        说明 body 结构不完整，需要用 表单 传入浏览器实际的字段（如 schema_type 等）。
        """
        默认表单 = {"aweme_id": aweme_id}
        默认表单.update(表单 or {})
        return self._F请求(
            "/aweme/v1/web/fancy/qrcode/info/",
            {"app_name": "aweme"},
            表单=默认表单,
            方法="POST",
            表单格式=表单格式,
        )

    # ---- 兜底：任意接口 ----

    def F调用接口(
        self,
        接口路径: str,
        查询参数: dict | None = None,
        表单: dict | None = None,
        方法: str = "GET",
        表单格式: str = "form",
        引用地址: str | None = None,
    ) -> dict | None:
        """抓包里其它接口（或以后新抓到的接口）直接用这个调用，自带公共参数与签名。

        例：接口.F调用接口("/aweme/v1/web/aweme/detail/", {"aweme_id": "xxx"})
        """
        return self._F请求(接口路径, 查询参数, 表单, 方法, 表单格式, 引用地址=引用地址)


def F可用接口列表() -> list[str]:
    """列出封装好的公开方法，便于快速查看。"""
    return [名称 for 名称 in dir(C抖音Web接口) if 名称.startswith("F") and not 名称.startswith("F_")]


if __name__ == "__main__":
    客户端 = C抖音Web接口()
    print("已加载 Cookie:", "是" if 客户端.F是否已登录 else "否", "|", 客户端.F默认Cookie路径())
    print("可用接口:")
    for 名称 in F可用接口列表():
        print("  -", 名称)
    print("\n示例:")
    print("  客户端 = C抖音Web接口()")
    print("  客户端.F获取当前账号()")
    print('  客户端.F点赞视频("7684216847280950591")')
    print('  客户端.F点赞评论(aweme_id="7709461451039182121", cid="7714227794074682148")')
