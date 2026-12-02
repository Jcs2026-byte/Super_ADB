"""
Douyin Video Downloader - Qt6 GUI Application
"""
import csv
import json
import os
import re
import sys
import threading
import time
import weakref
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

import requests
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
    QPlainTextEdit,
    QProgressBar,
    QHeaderView,
    QFileDialog,
    QDialog,
    QDialogButtonBox,
    QRadioButton,
    QButtonGroup,
    QGroupBox,
    QScrollArea,
    QCheckBox,
)

from douyin_video_parser import DouyinVideoParser
from 抖音Web接口 import C抖音Web接口

def _F配置根目录() -> str:
    """与主项目一致的可写配置根目录（三端规则对齐 ADB工具._config_path）。

    - macOS 冻结版：~/Library/Application Support/Super_ADB
    - 其他冻结版：可执行文件所在目录
    - 源码模式：项目根（本文件位于 工具/抖音解析/ 下，上两级）
    """
    if sys.platform == "darwin" and getattr(sys, "frozen", False):
        return os.path.expanduser("~/Library/Application Support/Super_ADB")
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


_V配置根 = _F配置根目录()
CONFIG_DIR = os.path.join(_V配置根, "配置")
os.makedirs(CONFIG_DIR, exist_ok=True)
CONFIG_PATH = os.path.join(CONFIG_DIR, "抖音解析配置.json")
COOKIE_PATH = os.path.join(CONFIG_DIR, "douyin_cookie.txt")
STATE_PATH = os.path.join(CONFIG_DIR, "douyin_storage_state.json")
DEFAULT_SAVE_DIR = os.path.join(_V配置根, "downloads")


def safe_filename(text: str, fallback: str) -> str:
    text = text or ""
    text = re.sub(r"[\\/:*?\"<>|]", "_", text).strip()
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return fallback
    return text[:60]


def format_time(ts: int | None) -> str:
    if not ts:
        return ""
    try:
        return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return ""


def load_config() -> dict:
    data = {
        "cookie": "",
        "save_dir": DEFAULT_SAVE_DIR,
    }
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data.update(json.load(f))
        except Exception:
            pass

    if os.path.exists(COOKIE_PATH):
        try:
            with open(COOKIE_PATH, "r", encoding="utf-8") as f:
                data["cookie"] = f.read().lstrip("\ufeff").strip()
        except Exception:
            pass
    return data


def F清除持久化会话():
    """删除本地留存的 Cookie 文本与 Playwright 持久化会话（storage_state）。

    清登录态时必须一并删掉 state 文件：否则下次拉起 Playwright 上下文会
    用旧 storage_state 整份恢复会话，出现「Cookie 已清空却仍是登录态」。
    """
    for 路径 in (COOKIE_PATH, STATE_PATH):
        try:
            if os.path.exists(路径):
                os.remove(路径)
        except Exception:
            # 单个文件删除失败不阻断其余清理
            pass


def save_config(cookie: str, save_dir: str):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    干净cookie = (cookie or "").strip()
    data = {"cookie": 干净cookie, "save_dir": save_dir}
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    with open(COOKIE_PATH, "w", encoding="utf-8") as f:
        f.write(干净cookie)
    # Cookie 已清空：持久化会话随之作废，避免下次网页登录恢复旧登录态
    if not 干净cookie:
        F清除持久化会话()


DOUYIN_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0.0.0 Safari/537.36"
)

class QualitySelectionDialog(QDialog):
    """Modern quality selection dialog"""
    def __init__(self, qualities: list[dict], parent=None):
        super().__init__(parent)
        # Deduplicate qualities by ratio and bit_rate
        self.qualities = self._deduplicate_qualities(qualities)
        self.selected_quality = None
        self.setWindowTitle("选择视频质量")
        self.setMinimumWidth(500)
        self.setMaximumHeight(600)  # Limit maximum height
        self.setup_ui()
        self._apply_style()
    
    def _deduplicate_qualities(self, qualities: list[dict]) -> list[dict]:
        """Remove duplicate qualities based on ratio and bit_rate"""
        seen = set()
        unique_qualities = []
        for quality in qualities:
            ratio = quality.get("ratio", "")
            bit_rate = quality.get("bit_rate", 0)
            # Create a unique key
            key = (ratio, bit_rate)
            if key not in seen:
                seen.add(key)
                unique_qualities.append(quality)
        return unique_qualities
    
    def setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.setContentsMargins(15, 15, 15, 15)
        
        title = QLabel("请选择要下载的视频质量：")
        title.setStyleSheet("font-size: 16px; font-weight: bold; padding: 10px;")
        layout.addWidget(title)
        
        # Create scroll area for quality options
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setMinimumHeight(200)
        scroll_area.setMaximumHeight(400)  # Limit scroll area height
        scroll_area.setStyleSheet("""
            QScrollArea {
                border: 1px solid #2b3142;
                border-radius: 8px;
                background: #1b1f2a;
            }
            QScrollBar:vertical {
                background: #1b1f2a;
                width: 12px;
                border-radius: 6px;
            }
            QScrollBar::handle:vertical {
                background: #3b82f6;
                border-radius: 6px;
                min-height: 30px;
            }
            QScrollBar::handle:vertical:hover {
                background: #2563eb;
            }
        """)
        
        group = QGroupBox()
        group_layout = QVBoxLayout(group)
        group_layout.setSpacing(8)
        self.button_group = QButtonGroup(self)
        
        if not self.qualities:
            no_quality = QLabel("未找到可用的视频质量选项")
            no_quality.setStyleSheet("color: #999; padding: 20px;")
            group_layout.addWidget(no_quality)
        else:
            for idx, quality in enumerate(self.qualities):
                ratio = quality.get("ratio", "未知")
                bit_rate = quality.get("bit_rate", 0)
                quality_label = quality.get("quality_label", ratio)
                
                # Create quality description
                desc = f"{quality_label}"
                if bit_rate > 0 and f"{bit_rate // 1000}Kbps" not in quality_label:
                    desc += f" - {bit_rate // 1000}Kbps"
                
                radio = QRadioButton(desc)
                radio.setProperty("quality", quality)
                if idx == 0:  # Select highest quality by default
                    radio.setChecked(True)
                    self.selected_quality = quality
                self.button_group.addButton(radio, idx)
                group_layout.addWidget(radio)
                
                # Connect signal to update selection
                radio.toggled.connect(lambda checked, q=quality: self._on_quality_selected(checked, q))
        
        group_layout.addStretch()  # Add stretch at the end
        scroll_area.setWidget(group)
        layout.addWidget(scroll_area)
        
        # Buttons
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
    
    def _on_quality_selected(self, checked: bool, quality: dict):
        if checked:
            self.selected_quality = quality
    
    def _apply_style(self):
        self.setStyleSheet("""
            QDialog { background: #0f1115; color: #e6e6e6; }
            QGroupBox { 
                border: 2px solid #2b3142; 
                border-radius: 8px; 
                margin-top: 10px; 
                padding-top: 15px;
                background: #1b1f2a;
            }
            QGroupBox::title { 
                subcontrol-origin: margin; 
                left: 10px; 
                padding: 0 5px;
            }
            QRadioButton {
                padding: 12px;
                font-size: 14px;
                border-radius: 6px;
                margin: 4px;
            }
            QRadioButton:hover {
                background: #2b3142;
            }
            QRadioButton::indicator {
                width: 20px;
                height: 20px;
                border-radius: 10px;
                border: 2px solid #3b82f6;
            }
            QRadioButton::indicator:checked {
                background: #3b82f6;
            }
            QDialogButtonBox QPushButton {
                min-width: 80px;
                padding: 8px 16px;
            }
        """)
    
    def get_selected_quality(self) -> dict | None:
        return self.selected_quality


def download_file(url: str, path: str, progress_cb=None, should_cancel=None) -> bool:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/130.0.0.0 Safari/537.36"
        ),
        "Referer": "https://www.douyin.com/",
        "Origin": "https://www.douyin.com",
        "Accept": "*/*",
        "Range": "bytes=0-",
    }
    try:
        with requests.get(url, headers=headers, stream=True, timeout=30) as resp:
            if resp.status_code not in (200, 206):
                return False
            total = int(resp.headers.get("content-length", 0))
            downloaded = 0
            with open(path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=8192):
                    if should_cancel and should_cancel():
                        return False
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        if progress_cb and total > 0:
                            progress_cb(int(downloaded * 100 / total))
        if progress_cb:
            progress_cb(100)
        return True
    except Exception:
        return False


class ParseSingleWorker(QThread):
    result = Signal(dict)
    error = Signal(str)

    def __init__(self, parser: DouyinVideoParser, url: str):
        super().__init__()
        self.parser = parser
        self.url = url

    def run(self):
        try:
            info = self.parser.parse_video(self.url)
            if not info:
                # Try to get more debug info
                try:
                    video_id = self.parser.get_video_id(self.url)
                    if video_id:
                        data = self.parser.get_aweme_detail(video_id)
                        if data:
                            aweme = data.get("aweme_detail") or {}
                            aweme_type = aweme.get("aweme_type", "unknown")
                            has_images = bool(aweme.get("images"))
                            self.error.emit(f"解析失败：aweme_type={aweme_type}, 是否有images={has_images}")
                        else:
                            self.error.emit("解析失败：无法获取API数据，请检查Cookie是否有效")
                    else:
                        # Try to get the redirected URL for debugging
                        try:
                            resp = self.parser._session.get(
                                self.url, allow_redirects=True, timeout=10,
                                headers={"Referer": "https://www.douyin.com/"})
                            real_url = resp.url
                            self.error.emit(f"解析失败：无法提取视频ID\n访问URL: {real_url}\n请确认链接是否为有效的抖音视频/图集链接")
                        except Exception:
                            self.error.emit("解析失败：无法提取视频ID，请确认链接格式正确")
                except Exception as e:
                    self.error.emit(f"解析失败：{str(e)}")
                return
            self.result.emit(info)
        except Exception as e:
            self.error.emit(f"解析失败：{str(e)}")


class ParseListWorker(QThread):
    result = Signal(dict)
    done = Signal()
    error = Signal(str)

    def __init__(self, parser: DouyinVideoParser, urls: list[str],
                 items: dict[str, dict] | None = None):
        super().__init__()
        self.parser = parser
        self.urls = urls
        self._V条目 = items or {}

    @staticmethod
    def _F提取aid(url: str) -> str:
        m = re.search(r"/(?:video|note|aweme/detail)/(\d+)", url or "")
        return m.group(1) if m else ""

    def run(self):
        if not self.urls:
            self.error.emit("列表为空")
            return
        for url in self.urls:
            aid = self._F提取aid(url)
            aweme = self._V条目.get(aid)
            # 优先用列表原始条目直取（绕过被风控的 detail 接口），失败再回退 detail
            info = self.parser.F解析列表条目(aweme) if aweme is not None else None
            if not info:
                info = self.parser.parse_video(url)
            if not info:
                # 直取与 detail 都失败：有列表缓存时保留占位条目，避免整屏静默丢失
                if aweme is None:
                    continue
                作者 = aweme.get("author") or {}
                占位 = {
                    "url": url,
                    "aweme_id": aid,
                    "desc": aweme.get("desc") or "（解析失败）",
                    "content_type": "image" if (aweme.get("images") or
                                                 aweme.get("aweme_type") in (2, 68)) else "video",
                    "image_count": len(aweme.get("images") or []),
                    "cover_url": self._F提取封面(aweme),
                    "author_nickname": 作者.get("nickname") or "",
                    "author_unique_id": 作者.get("unique_id") or 作者.get("short_id") or "",
                    "create_time": aweme.get("create_time") or 0,
                    "nwm_url": "", "qualities": [],
                    "_parse_failed": True,
                    "_fail_reason": getattr(self.parser, "last_detail_error", "") or "详情解析失败",
                }
                self.result.emit(占位)
                continue
            payload = {"url": url, **info}
            self.result.emit(payload)
        self.done.emit()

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


class ParseAllWorker(QThread):
    """循环游标拉完剩余所有作品，再用线程池并发解析详情，按原始序号回传。"""
    result = Signal(dict)        # {"index": int, "payload": dict}
    progress = Signal(int, int)  # 已完成, 总数
    done = Signal(int, int, int)  # 成功, 失败, 拉取总数
    error = Signal(str)
    status = Signal(str)         # 浏览器通道阶段提示文案

    def __init__(self, parser: DouyinVideoParser, user_home: str, start_cursor,
                 count: int, existing_urls: set = None, concurrency: int = 2,
                 state_path: str = STATE_PATH, items: dict[str, dict] | None = None):
        super().__init__()
        self.parser = parser
        self.user_home = user_home
        self.start_cursor = start_cursor
        self.count = count
        self.existing_urls = existing_urls or set()
        self.concurrency = max(1, concurrency)
        self.V状态路径 = state_path
        self._cancelled = False
        self._完整结束 = False      # 是否正常翻到接口末尾
        self._拉取失败 = False      # 是否因接口失败/风控中断
        self._拉取原因 = ""         # 中断时的可读原因
        self._V通道条目: dict[str, dict] = dict(items or {})  # 列表/浏览器通道带回的原始条目兜底

    def cancel(self):
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    def _F经浏览器通道(self, urls: list, seen: set) -> str:
        """优先走 Playwright 浏览器通道抓全量作品；返回可读错误原因。"""
        try:
            from 浏览器列表通道 import C浏览器列表通道
        except Exception as 异常:
            return f"浏览器通道不可用：{异常}"
        try:
            通道 = C浏览器列表通道(
                cookie_str=getattr(self.parser, "cookie", ""),
                state_path=self.V状态路径,
                状态回调=lambda 文案: self.status.emit(文案),
                取消判断=self.is_cancelled,
            )
            结果 = 通道.F抓取全部作品(self.user_home)
        except Exception as 异常:
            return f"浏览器通道异常：{异常}"
        if not 结果.get("ok"):
            return 结果.get("error") or "浏览器通道未取到作品"
        for 条目 in 结果.get("items") or []:
            aid = 条目.get("aweme_id")
            if aid:
                self._V通道条目[aid] = 条目
        for u in 结果.get("urls") or []:
            if u not in seen:
                seen.add(u)
                urls.append(u)
        return ""

    def run(self):
        urls = []
        seen = set(self.existing_urls)

        # 1. 优先浏览器通道：真实页面环境，secsdk 票据由前端自动补齐
        通道错误 = self._F经浏览器通道(urls, seen)
        if urls:
            # 浏览器通道抓完为止，视为完整结束
            self._完整结束 = True

        # 2. 浏览器通道未取到：回退纯 requests 游标循环（接口翻页串行，避免触发风控）
        if not urls:
            连续失败 = 0
            cursor = self.start_cursor
            while not self._cancelled:
                页 = self.parser.fetch_user_page(self.user_home, cursor, self.count)
                if not 页.get("ok"):
                    # 接口临时失败/风控：重试，不直接当成“没有下一页”而终止
                    连续失败 += 1
                    if 连续失败 >= 3:
                        self._拉取失败 = True
                        self._拉取原因 = "作品列表接口连续请求失败（Cookie 失效或被风控拦截）"
                        break
                    time.sleep(1)
                    continue
                连续失败 = 0
                self._V通道条目.update(页.get("items") or {})
                for u in 页["urls"]:
                    if u not in seen:
                        seen.add(u)
                        urls.append(u)
                # 静默拦截：空壳响应被风控降级，不是真正到底，保留游标以便重试
                if 页.get("blocked"):
                    self._拉取失败 = True
                    self._拉取原因 = "作品列表接口被风控静默拦截（签名/会话票据失效，可稍后重试）"
                    break
                if not 页["has_more"]:
                    self._完整结束 = True
                    break
                cursor = 页["next_cursor"]
                if not cursor:
                    self._完整结束 = True
                    break

        if self._cancelled:
            self.done.emit(0, 0, 0)
            return
        if not urls:
            if not self._拉取失败:
                self._拉取失败 = True
                self._拉取原因 = 通道错误 or "未拉取到新作品（列表接口被拦截或 Cookie 已失效）"
            self.done.emit(0, 0, 0)
            return

        总数 = len(urls)
        完成 = 0
        成功 = 0
        失败 = 0

        def _F解析(索引: int, url: str):
            if self._cancelled:
                return 索引, None, False
            m = re.search(r"/(?:video|note|aweme/detail)/(\d+)", url)
            vid = m.group(1) if m else ""
            兜底 = self._V通道条目.get(vid, {})
            # 优先用列表原始条目直取（绕过被风控的 detail 接口），失败再回退 detail
            info = self.parser.F解析列表条目(兜底) if 兜底 else None
            if not info:
                for _ in range(2):
                    info = self.parser.parse_video(url)
                    if info:
                        break
                    time.sleep(0.5)
            if info:
                return 索引, {"url": url, **info}, False
            # 详情解析失败：保留占位条目，便于核对缺失项，不静默丢弃
            原因 = getattr(self.parser, "last_detail_error", "") or "详情解析失败"
            是图集 = bool(兜底.get("images")) or 兜底.get("aweme_type") in (2, 68)
            占位 = {
                "url": url,
                "aweme_id": vid,
                "desc": 兜底.get("desc") or "（解析失败）",
                "content_type": 兜底.get("content_type") or ("image" if 是图集 else "video"),
                "image_count": 兜底.get("image_count", len(兜底.get("images") or [])),
                "cover_url": 兜底.get("cover_url", ""),
                "author_nickname": 兜底.get("author_nickname", ""),
                "author_unique_id": 兜底.get("author_unique_id", ""),
                "create_time": 兜底.get("create_time", 0),
                "nwm_url": "",
                "qualities": [],
                "_parse_failed": True, "_fail_reason": 原因,
            }
            return 索引, 占位, True

        # 2. 线程池并发解析详情
        with ThreadPoolExecutor(max_workers=self.concurrency) as 池:
            futures = [池.submit(_F解析, i, u) for i, u in enumerate(urls)]
            for fut in as_completed(futures):
                if self._cancelled:
                    break
                索引, payload, 失败标记 = fut.result()
                完成 += 1
                self.progress.emit(完成, 总数)
                if payload is None:
                    continue
                if 失败标记:
                    失败 += 1
                else:
                    成功 += 1
                self.result.emit({"index": 索引, "payload": payload})

        self.done.emit(成功, 失败, 总数)


class RetryWorker(QThread):
    """仅对已标记失败的条目重新并发解析，按原始索引回传。"""
    result = Signal(dict)        # {"index": int, "payload": dict, "ok": bool}
    progress = Signal(int, int)  # 已完成, 总数
    done = Signal(int, int)      # 成功, 仍失败
    error = Signal(str)

    def __init__(self, parser: DouyinVideoParser, 任务: list, concurrency: int = 2,
                 items: dict[str, dict] | None = None):
        super().__init__()
        self.parser = parser
        self.tasks = 任务  # [(索引, url), ...]
        self.concurrency = max(1, concurrency)
        self._V条目 = items or {}
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    def run(self):
        总数 = len(self.tasks)
        完成 = 0
        成功 = 0
        失败 = 0

        def _F重试(索引: int, url: str):
            if self._cancelled:
                return 索引, None, False
            m = re.search(r"/(?:video|note|aweme/detail)/(\d+)", url)
            vid = m.group(1) if m else ""
            兜底 = self._V条目.get(vid)
            # 优先用列表原始条目直取，失败再回退 detail 接口
            info = self.parser.F解析列表条目(兜底) if 兜底 else None
            if not info:
                for _ in range(2):
                    info = self.parser.parse_video(url)
                    if info:
                        break
                    time.sleep(0.5)
            if info:
                return 索引, {"url": url, **info}, True
            原因 = getattr(self.parser, "last_detail_error", "") or "详情解析失败"
            是图集 = bool(兜底.get("images")) or 兜底.get("aweme_type") in (2, 68) if 兜底 else False
            占位 = {"url": url, "aweme_id": vid,
                    "desc": (兜底 or {}).get("desc") or "（解析失败）",
                    "content_type": "image" if 是图集 else "video",
                    "cover_url": (兜底 or {}).get("cover_url", ""),
                    "author_nickname": (兜底 or {}).get("author_nickname", ""),
                    "nwm_url": "", "qualities": [],
                    "_parse_failed": True, "_fail_reason": 原因}
            return 索引, 占位, False

        with ThreadPoolExecutor(max_workers=self.concurrency) as 池:
            futures = [池.submit(_F重试, i, u) for i, u in self.tasks]
            for fut in as_completed(futures):
                if self._cancelled:
                    break
                索引, payload, 标记 = fut.result()
                完成 += 1
                self.progress.emit(完成, 总数)
                if payload is None:
                    continue
                if 标记:
                    成功 += 1
                else:
                    失败 += 1
                self.result.emit({"index": 索引, "payload": payload, "ok": 标记})

        self.done.emit(成功, 失败)


class ActionWorker(QThread):
    """对已加载作品批量执行点赞 / 取消点赞 / 收藏 / 取消收藏（串行限速，防风控）。"""

    progress = Signal(int, int)    # 已完成, 总数
    done = Signal(int, int, int, str)  # 成功, 失败, 总数, 最后一条失败原因
    error = Signal(str)

    # 动作 → Web 接口方法名
    _V动作方法 = {
        "点赞": "F点赞视频",
        "取消点赞": "F取消点赞视频",
        "收藏": "F收藏作品",
        "取消收藏": "F取消收藏作品",
    }

    def __init__(self, web: C抖音Web接口, 任务: list, 动作: str, 间隔: float = 1.0):
        super().__init__()
        self._Vweb = web
        self.tasks = 任务          # [(aweme_id, item_type), ...]
        self._V动作 = 动作
        self._V间隔 = max(0.5, 间隔)
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    def run(self):
        总数 = len(self.tasks)
        完成 = 成功 = 失败 = 0
        最后错误 = ""
        方法名 = self._V动作方法.get(self._V动作)
        调用 = getattr(self._Vweb, 方法名, None) if 方法名 else None
        if 调用 is None:
            self.error.emit("对应接口方法缺失")
            return

        是点赞类 = self._V动作 in ("点赞", "取消点赞")
        for aweme_id, item_type in self.tasks:
            if self._cancelled:
                break
            try:
                结果 = 调用(aweme_id, item_type) if 是点赞类 else 调用(aweme_id)
            except Exception as 错误:
                结果 = None
                self._Vweb.最后错误 = str(错误)
            完成 += 1
            if 结果 is not None:
                成功 += 1
            else:
                失败 += 1
                最后错误 = getattr(self._Vweb, "最后错误", "") or 最后错误
            self.progress.emit(完成, 总数)
            if not self._cancelled and 完成 < 总数:
                time.sleep(self._V间隔)

        self.done.emit(成功, 失败, 总数, 最后错误)


class ActionCheckWorker(QThread):
    """批量动作前的登录态自检：把强登录接口校验挪到后台线程，避免阻塞 UI。"""

    checked = Signal(bool, str)  # 是否登录有效, 最后一条失败原因

    def __init__(self, web: C抖音Web接口):
        super().__init__()
        self._Vweb = web

    def run(self):
        账号 = self._Vweb.F获取当前账号()
        if 账号 is None:
            self.checked.emit(False, getattr(self._Vweb, "最后错误", ""))
        else:
            self.checked.emit(True, "")


class ParseUserWorker(QThread):
    result = Signal(list, str, int, object, bool)
    error = Signal(str)

    def __init__(self, parser: DouyinVideoParser, url: str, max_cursor=0, count: int = 20):
        super().__init__()
        self.parser = parser
        self.url = url
        self.max_cursor = max_cursor
        self.count = count

    def run(self):
        def _F带详情(基础: str) -> str:
            详情 = getattr(self.parser, "last_error", "") or ""
            return f"{基础}\n详情：{详情}" if 详情 else 基础

        def _F空结果文案(页: dict, 基础: str) -> str:
            if 页.get("blocked"):
                return _F带详情("列表接口被风控静默拦截（签名/会话票据失效，可稍后重试）")
            return _F带详情(基础)

        land, kind = self.parser.resolve_share_link(self.url)

        # 主页分享链接（短链落地 /user/ 或带 sec_uid）：直接按主页拉取作品列表
        if kind == "user":
            页 = self.parser.fetch_user_page(land, self.max_cursor, self.count)
            urls = 页["urls"]
            if not urls:
                self.error.emit(_F空结果文案(页, "未获取到该主页作品列表（Cookie 可能失效或被风控拦截）"))
                return
            self.result.emit(urls, land, 页["total"], 页["next_cursor"], 页["has_more"])
            return

        # 视频 / 图集：先反查作者主页 sec_uid，再拉取其作品列表
        user_home = self.parser.get_user_home_from_video_url(self.url)
        if not user_home and kind == "unknown":
            user_home = land
        if not user_home:
            self.error.emit("无法从链接解析出作者主页")
            return
        页 = self.parser.fetch_user_page(user_home, self.max_cursor, self.count)
        urls = 页["urls"]
        if not urls:
            self.error.emit(_F空结果文案(页, "未获取到主页作品列表（Cookie 可能失效或被风控拦截）"))
            return
        self.result.emit(urls, user_home, 页["total"], 页["next_cursor"], 页["has_more"])


class DownloadWorker(QThread):
    """并发下载：线程池按条目分派，进度按“已完成条目 + 在跑条目百分比”折算总体。"""

    progress = Signal(int)   # 总体进度 0-100
    status = Signal(str)
    done = Signal(int, int)

    _V默认并发 = 4
    _V最大并发 = 16

    def __init__(self, parser: DouyinVideoParser, video_infos: list[dict], save_dir: str,
                 selected_ratio: str = None, concurrency: int = 4):
        super().__init__()
        self.parser = parser
        self.video_infos = video_infos  # List of dicts with url, qualities, etc.
        self.save_dir = save_dir
        self.selected_ratio = selected_ratio  # Optional: filter by ratio
        self.concurrency = max(1, min(self._V最大并发, int(concurrency or self._V默认并发)))
        self._cancelled = False
        self._V锁 = threading.Lock()
        self._V总数 = len(video_infos)
        self._V完成 = 0
        self._V成功 = 0
        self._V逐条进度: dict[int, int] = {}   # 在跑条目的百分比，完成后移除

    def cancel(self):
        """请求中止下载：排队条目直接跳过，在跑条目在下一个分块检查点退出。"""
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    def _F计算总进度(self) -> int:
        """已完成条目 + 在跑条目百分比，折算为总体百分比（调用方须持锁）。"""
        在跑 = sum(self._V逐条进度.values()) / 100.0
        return min(100, int((self._V完成 + 在跑) * 100 / max(1, self._V总数)))

    def _F上报单条(self, 索引: int, 百分比: int):
        百分比 = max(0, min(100, int(百分比)))
        with self._V锁:
            if 百分比 <= self._V逐条进度.get(索引, 0):
                return
            self._V逐条进度[索引] = 百分比
            总百分比 = self._F计算总进度()
        self.progress.emit(总百分比)

    def _F记完成(self, 索引: int, 成功: bool):
        with self._V锁:
            self._V完成 += 1
            if 成功:
                self._V成功 += 1
            self._V逐条进度.pop(索引, None)
            总百分比 = self._F计算总进度()
            已完成 = self._V完成
        self.progress.emit(总百分比)
        self.status.emit(f"并发下载 {self.concurrency} 线程 · 完成 {已完成}/{self._V总数}")

    def _F作者名(self, info: dict) -> str:
        """作者目录 / 文件前缀名：昵称优先，回退抖音号，再回退默认名。"""
        昵称 = (info.get("author_nickname") or "").strip()
        抖音号 = (info.get("author_unique_id") or "").strip()
        return safe_filename(昵称 or 抖音号, "未知作者")

    def _F作者目录(self, info: dict) -> str:
        """在保存目录下按作者名加一层子文件夹，并返回其路径。"""
        目录 = os.path.join(self.save_dir, self._F作者名(info))
        os.makedirs(目录, exist_ok=True)
        return 目录

    def run(self):
        os.makedirs(self.save_dir, exist_ok=True)
        if not self.video_infos:
            self.done.emit(0, 0)
            return
        self.status.emit(f"开始并发下载 {self._V总数} 项（{self.concurrency} 线程）")

        def _F下载(索引: int, info: dict):
            if self._cancelled:
                return
            content_type = info.get("content_type", "video")
            ok = False
            if content_type == "video":
                ok = self._download_video(info, 索引, self._V总数)
            elif content_type == "image":
                ok = self._download_album(info, 索引, self._V总数)
            # 取消时不计入完成，避免进度条走满造成“已下载完”的误判
            if self._cancelled and not ok:
                return
            self._F记完成(索引, ok)

        with ThreadPoolExecutor(max_workers=self.concurrency) as 池:
            futures = [池.submit(_F下载, 索引, info)
                       for 索引, info in enumerate(self.video_infos, start=1)]
            for _fut in as_completed(futures):
                if self._cancelled:
                    for 待取 in futures:
                        待取.cancel()

        with self._V锁:
            成功 = self._V成功
        if not self._cancelled:
            self.progress.emit(100)
        self.done.emit(成功, self._V总数)

    def _download_video(self, info: dict, idx: int, total: int) -> bool:
        """Download a single video（并发执行，状态汇总由 DownloadWorker 统一汇报）"""

        # 选定地址：调用方显式指定的 download_url → 清晰度档位 → 无水印直链
        download_url = (info.get("download_url") or "").strip()
        qualities = info.get("qualities", [])

        if not download_url and qualities:
            if self.selected_ratio:
                # Find quality matching selected ratio
                for q in qualities:
                    if q.get("ratio") == self.selected_ratio:
                        download_url = q.get("url")
                        break
            # If no match or no ratio specified, use highest quality
            if not download_url and qualities:
                download_url = qualities[0].get("url")

        # Fallback to nwm_url
        if not download_url:
            download_url = info.get("nwm_url")

        if not download_url:
            return False

        desc = info.get("desc") or ""
        aweme_id = info.get("aweme_id") or "douyin"

        # Add quality suffix to filename
        quality_suffix = ""
        if self.selected_ratio:
            quality_suffix = f"_{self.selected_ratio}"
        elif qualities:
            quality_suffix = f"_{qualities[0].get('ratio', '')}"

        # 按作者名分一层目录；文件名不带作者名前缀，仅用文案 / ID 命名，追加清晰度后缀
        作品目录 = self._F作者目录(info)
        文案名 = safe_filename(desc, aweme_id)
        前缀名 = f"{文案名}" + quality_suffix
        name = 前缀名 + ".mp4"
        path = os.path.join(作品目录, name)

        def _cb(p):
            self._F上报单条(idx, p)

        ok = download_file(download_url, path, progress_cb=_cb,
                            should_cancel=self.is_cancelled)
        # 视频同目录附带保存封面图；封面失败不影响视频本身的成功判定
        if ok:
            self._F下载封面(info, 作品目录, 前缀名)
        return ok

    def _F下载封面(self, info: dict, 目录: str, 前缀名: str):
        """把作品封面图保存到视频同目录，文件名与视频前缀配对。"""
        封面地址 = (info.get("cover_url") or "").strip()
        if not 封面地址 or self._cancelled:
            return
        低 = 封面地址.lower()
        后缀 = ".jpg"
        for 标记, 映射 in ((".jpeg", ".jpg"), (".jpg", ".jpg"),
                           (".webp", ".webp"), (".png", ".png"), (".gif", ".gif")):
            if 标记 in 低:
                后缀 = 映射
                break
        封面路径 = os.path.join(目录, f"{前缀名}_封面{后缀}")
        try:
            with requests.get(封面地址, timeout=30, stream=True,
                              headers={"User-Agent": self.parser.user_agent,
                                       "Referer": "https://www.douyin.com/"}) as resp:
                if resp.status_code == 200 and resp.content:
                    with open(封面路径, "wb") as f:
                        for chunk in resp.iter_content(chunk_size=8192):
                            if chunk:
                                f.write(chunk)
        except Exception:
            pass

    def _download_album(self, info: dict, idx: int, total: int) -> bool:
        """Download an album (multiple images)"""

        image_data = info.get("image_data", {})
        image_urls = image_data.get("image_urls", [])

        if not image_urls:
            return False

        desc = info.get("desc") or ""
        aweme_id = info.get("aweme_id") or "douyin"

        # 图集归入作者目录，内部再按文案 / ID 分文件夹
        作品目录 = self._F作者目录(info)
        folder_name = safe_filename(desc, aweme_id)
        album_dir = os.path.join(作品目录, folder_name)
        os.makedirs(album_dir, exist_ok=True)

        # Check if these are live images
        is_live = image_data.get("is_live", False)

        success_count = 0
        for img_idx, img_url in enumerate(image_urls, start=1):
            if self._cancelled:
                break
            try:
                # Determine file extension first
                url_lower = img_url.lower()
                if is_live:
                    # Live images are videos, save as mp4
                    ext = ".mp4"
                elif ("gif" in url_lower or url_lower.endswith(".gif") or ".gif?" in url_lower):
                    ext = ".gif"
                elif ("webp" in url_lower or url_lower.endswith(".webp") or ".webp?" in url_lower):
                    ext = ".webp"
                elif ("png" in url_lower or url_lower.endswith(".png") or ".png?" in url_lower):
                    ext = ".png"
                else:
                    ext = ".jpg"  # Default to jpg

                img_name = f"{img_idx:03d}{ext}"
                img_path = os.path.join(album_dir, img_name)

                # For live images (MP4 videos), use download_file function for better support
                if is_live:
                    ok = download_file(img_url, img_path, should_cancel=self.is_cancelled)
                    if ok:
                        success_count += 1
                else:
                    # For static images, use simple download
                    with requests.get(img_url, timeout=30, stream=True,
                                      headers={"User-Agent": self.parser.user_agent}) as resp:
                        if resp.status_code == 200 and resp.content:
                            with open(img_path, "wb") as f:
                                for chunk in resp.iter_content(chunk_size=8192):
                                    if chunk:
                                        f.write(chunk)
                            success_count += 1
            except Exception:
                pass
            # 图集按“已处理张数”折算单条进度
            self._F上报单条(idx, int(img_idx * 100 / len(image_urls)))

        # Consider successful if at least one image downloaded
        return success_count > 0


class CoverWorker(QThread):
    """后台加载封面图字节，回主线程再贴到 QLabel，避免列表逐条同步请求卡住 UI。"""
    loaded = Signal(object, int, int, bytes)  # (weakref.ref[QLabel], 宽, 高, 图片字节)

    def __init__(self, label, url: str, w: int, h: int):
        super().__init__()
        self._ref = weakref.ref(label)
        self._url = url
        self._w = w
        self._h = h

    def run(self):
        try:
            resp = requests.get(self._url, timeout=10)
            if resp.status_code == 200 and resp.content:
                self.loaded.emit(self._ref, self._w, self._h, resp.content)
        except Exception:
            pass


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.parser = DouyinVideoParser()
        self.config = load_config()
        self.parser.set_cookie(self.config.get("cookie"))
        self.save_dir = os.path.normpath(self.config.get("save_dir", DEFAULT_SAVE_DIR))
        self._cover_workers: list[CoverWorker] = []
        # 封面加载队列：限制并发，避免一次渲染数百条时爆发大量下载线程
        self._V封面队列: list = []          # (weakref[QLabel], url, w, h)
        self._V封面在载 = 0                 # 当前正在下载的封面数
        self._V封面并发上限 = 6

        # 主页作品分页状态
        self._all_infos: list[dict] = []      # 已加载的全部详情
        self._V条目缓存: dict[str, dict] = {}  # 列表接口原始 aweme 条目（按 aweme_id），供直取绕过 detail
        self._page_index: int = 0             # 当前页（0 基）
        self._page_size: int = 20             # 每页条数，默认 20
        self._next_cursor = 0                 # 下一页游标
        self._has_more: bool = False          # 接口是否还有下一页
        self._user_home: str = ""             # 已解析出的作者主页链接
        self._user_total: int = -1            # 作品总数
        self._append_mode: bool = False       # 本次拉取是否追加到已加载列表
        self._pending_page_index: int = 0     # 追加拉取完成后应落到的页码
        self._loading_page: bool = False      # 后台是否正在拉取一页
        self._pending_map: dict[int, dict] = {}  # 加载全部期间按序号暂存详情
        self._V全部已归位: int = 0               # 本次加载全部已归位到列表的连续前缀计数
        self._action_worker = None              # 批量点赞/收藏后台线程（旧 requests 通道，保留回退）
        self._action_check_worker = None        # 批量动作前登录态自检后台线程
        self._V动作自检Worker = None            # Playwright 登录态自检后台线程
        self._V动作批量Worker = None            # Playwright 批量写操作后台线程
        self._V动作忙碌 = False                 # 自检/批量进行中标志，避免重复点击重复建通道自检
        self._V环境缺失文案 = ""                # Playwright 环境缺失时的可读原因
        self._V待动作为 = ""                    # 自检通过后待执行的动作名
        self._V待操作任务: list = []            # 自检通过后待执行的任务清单
        self._V待操作Web = None                 # 自检通过后复用的 Web 接口实例
        self._V发布Worker = None                # 视频发布后台线程
        self._V创作者Worker = None              # 打开创作者中心后台线程
        self._V克隆Worker = None                # 全部克隆（下载+逐条发布）后台线程
        self._V文件夹Worker = None              # 批量发布（按文件夹）后台线程
        self._V批量任务: list[dict] = []         # 扫描出的批量发布任务

        tabs = QTabWidget()
        tabs.addTab(self._build_single_tab(), "单视频下载")
        tabs.addTab(self._build_user_tab(), "主页/视频解析")
        tabs.addTab(self._build_config_tab(), "配置")
        tabs.addTab(self._build_publish_tab(), "视频发布")
        self.setCentralWidget(tabs)

    def _F停止旧Worker(self, 属性名: str):
        """启动新后台线程前，停掉同属性上仍在运行的旧线程，避免旧结果回写已刷新的界面。"""
        worker = getattr(self, 属性名, None)
        if worker is None:
            return
        try:
            if hasattr(worker, "cancel"):
                worker.cancel()
            if worker.isRunning():
                worker.quit()
                worker.wait(2000)
        except Exception:
            pass

    def _build_single_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)

        row = QHBoxLayout()
        self.single_input = QLineEdit()
        self.single_input.setPlaceholderText("输入单个视频分享链接")
        self.single_parse_btn = QPushButton("解析")
        self.single_download_btn = QPushButton("下载到默认目录")
        self.single_download_btn.setEnabled(False)
        self.single_origin_check = QCheckBox("原画质")
        self.single_origin_check.setToolTip(
            "勾选后不弹清晰度选择框，直接取该作品可用的最高码率原档下载"
            "（码率相同时按 1080p > 720p > 540p 排序）")
        row.addWidget(self.single_input)
        row.addWidget(self.single_parse_btn)
        row.addWidget(self.single_download_btn)
        row.addWidget(self.single_origin_check)

        self.single_cover = QLabel("封面预览")
        self.single_cover.setFixedSize(520, 300)
        self.single_cover.setAlignment(Qt.AlignCenter)

        self.single_info = QLabel()
        self.single_info.setWordWrap(True)

        info_row = QHBoxLayout()
        info_row.addWidget(self.single_cover, 2)
        info_row.addWidget(self.single_info, 3)

        self.single_loading = QProgressBar()
        self.single_loading.setRange(0, 0)
        self.single_loading.setVisible(False)

        self.single_progress = QProgressBar()
        self.single_progress.setRange(0, 100)
        self.single_progress.setVisible(False)

        layout.addLayout(row)
        layout.addLayout(info_row)
        layout.addWidget(self.single_loading)
        layout.addWidget(self.single_progress)
        layout.addStretch(1)

        self.single_parse_btn.clicked.connect(self._on_single_parse)
        self.single_download_btn.clicked.connect(self._on_single_download)
        return widget

    def _build_user_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)

        row = QHBoxLayout()
        self.user_input = QLineEdit()
        self.user_input.setPlaceholderText("输入用户主页或视频链接")
        self.user_page_size = QComboBox()
        self.user_page_size.addItems(["20", "30", "50", "全部"])
        self.user_page_size.setCurrentText("20")
        self.user_parse_btn = QPushButton("解析")
        self.user_select_all_btn = QPushButton("全选")
        self.user_clear_all_btn = QPushButton("全不选")
        self.user_download_btn = QPushButton("下载勾选(默认目录)")
        self.user_download_btn.setEnabled(False)
        self.user_origin_check = QCheckBox("原画质")
        self.user_origin_check.setToolTip(
            "勾选后批量下载不弹清晰度选择框，每条都取自己可用的最高码率原档")

        row.addWidget(self.user_input)
        row.addWidget(self.user_parse_btn)
        row.addWidget(self.user_select_all_btn)
        row.addWidget(self.user_clear_all_btn)
        row.addWidget(self.user_download_btn)
        row.addWidget(self.user_origin_check)

        # 分页导航行
        nav_row = QHBoxLayout()
        self.user_prev_btn = QPushButton("上一页")
        self.user_page_label = QLabel("第 1/1 页")
        self.user_next_btn = QPushButton("下一页")
        self.user_export_btn = QPushButton("📄 导出 Excel")
        self.user_export_btn.setToolTip("将当前已加载的全部作品列表导出为 Excel 表格")
        self.user_retry_btn = QPushButton("重试失败")
        self.user_retry_btn.setToolTip("对解析失败的条目再次解析")
        self.user_retry_btn.setEnabled(False)
        self.user_digg_btn = QPushButton("点赞")
        self.user_digg_btn.setToolTip("对勾选的作品批量点赞")
        self.user_digg_btn.setEnabled(False)
        self.user_undigg_btn = QPushButton("取消点赞")
        self.user_undigg_btn.setToolTip("对勾选的作品取消点赞")
        self.user_undigg_btn.setEnabled(False)
        self.user_collect_btn = QPushButton("收藏")
        self.user_collect_btn.setToolTip("对勾选的作品批量收藏")
        self.user_collect_btn.setEnabled(False)
        self.user_uncollect_btn = QPushButton("取消收藏")
        self.user_uncollect_btn.setToolTip("对勾选的作品取消收藏")
        self.user_uncollect_btn.setEnabled(False)
        self.user_clone_btn = QPushButton("🚀 克隆勾选")
        self.user_clone_btn.setToolTip(
            "把勾选的视频逐条下载后发布到当前登录的抖音账号（真实投稿）")
        self.user_clone_btn.setEnabled(False)
        nav_row.addWidget(self.user_prev_btn)
        nav_row.addWidget(self.user_page_label)
        nav_row.addWidget(self.user_next_btn)
        nav_row.addStretch(1)
        nav_row.addWidget(self.user_clone_btn)
        nav_row.addWidget(self.user_digg_btn)
        nav_row.addWidget(self.user_undigg_btn)
        nav_row.addWidget(self.user_collect_btn)
        nav_row.addWidget(self.user_uncollect_btn)
        nav_row.addWidget(self.user_retry_btn)
        nav_row.addWidget(QLabel("每页"))
        nav_row.addWidget(self.user_page_size)
        nav_row.addWidget(self.user_export_btn)

        self.user_table = self._build_table()
        self.user_count_label = QLabel("")
        self.user_thread_combo = QComboBox()
        self.user_thread_combo.addItems(["2", "4", "6", "8"])
        self.user_thread_combo.setCurrentText("4")
        self.user_thread_combo.setToolTip("并发下载线程数：越大越快，过高可能触发限速")
        self.user_thread_label = QLabel("线程")
        self.user_load_all_btn = QPushButton("加载全部")
        self.user_load_all_btn.setToolTip("多线程拉取并解析该主页剩余全部作品")
        self.user_load_all_btn.setEnabled(False)
        self.user_loading = QProgressBar()
        self.user_loading.setRange(0, 0)
        self.user_loading.setVisible(False)
        self.user_progress = QProgressBar()
        self.user_progress.setRange(0, 100)
        self.user_progress.setVisible(False)
        self.user_status_label = QLabel("")

        count_row = QHBoxLayout()
        count_row.addWidget(self.user_count_label, 1)
        count_row.addWidget(self.user_thread_label)
        count_row.addWidget(self.user_thread_combo)
        count_row.addWidget(self.user_load_all_btn)

        layout.addLayout(row)
        layout.addLayout(count_row)
        layout.addWidget(self.user_table)
        layout.addLayout(nav_row)
        layout.addWidget(self.user_loading)
        layout.addWidget(self.user_progress)
        layout.addWidget(self.user_status_label)

        self.user_parse_btn.clicked.connect(self._on_user_parse)
        self.user_download_btn.clicked.connect(self._on_user_download)
        self.user_select_all_btn.clicked.connect(lambda: self._toggle_all(self.user_table, True))
        self.user_clear_all_btn.clicked.connect(lambda: self._toggle_all(self.user_table, False))
        self.user_table.itemChanged.connect(self._F更新动作按钮态)
        self.user_page_size.currentTextChanged.connect(self._on_page_size_changed)
        self.user_prev_btn.clicked.connect(self._on_prev_page)
        self.user_next_btn.clicked.connect(self._on_next_page)
        self.user_export_btn.clicked.connect(self._F导出Excel)
        self.user_load_all_btn.clicked.connect(self._on_load_all)
        self.user_retry_btn.clicked.connect(self._on_retry_failed)
        self.user_digg_btn.clicked.connect(lambda: self._on_batch_action("点赞"))
        self.user_undigg_btn.clicked.connect(lambda: self._on_batch_action("取消点赞"))
        self.user_collect_btn.clicked.connect(lambda: self._on_batch_action("收藏"))
        self.user_uncollect_btn.clicked.connect(lambda: self._on_batch_action("取消收藏"))
        self.user_clone_btn.clicked.connect(self._on_clone_checked)
        return widget

    def _build_config_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)

        self.cookie_editor = QPlainTextEdit()
        self.cookie_editor.setPlaceholderText("粘贴抖音 Cookie")
        self.cookie_editor.setPlainText(self.config.get("cookie", ""))

        path_row = QHBoxLayout()
        self.save_path_input = QLineEdit()
        self.save_path_input.setText(os.path.normpath(self.save_dir))
        browse_btn = QPushButton("选择目录")
        save_btn = QPushButton("保存配置")
        path_row.addWidget(self.save_path_input)
        path_row.addWidget(browse_btn)
        path_row.addWidget(save_btn)

        layout.addWidget(QLabel("Cookie"))
        layout.addWidget(self.cookie_editor)
        layout.addWidget(QLabel("保存路径"))
        layout.addLayout(path_row)
        layout.addStretch(1)

        browse_btn.clicked.connect(self._on_browse_dir)
        save_btn.clicked.connect(self._on_save_config)
        return widget

    # ── 视频发布页 ──────────────────────────────────────────────
    def _build_publish_tab(self):
        """视频发布页外壳：内部分「单条发布」与「批量发布（按文件夹）」两个子页签。"""
        子页签 = QTabWidget()
        子页签.addTab(self._build_publish_single_tab(), "单条发布")
        子页签.addTab(self._build_publish_batch_tab(), "批量发布")
        return 子页签

    def _build_publish_single_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)

        文件行 = QHBoxLayout()
        self.publish_file_input = QLineEdit()
        self.publish_file_input.setPlaceholderText("选择本地视频文件（mp4 / mov / m4v），发布走创作者中心")
        self.publish_file_btn = QPushButton("选择视频")
        self.publish_file_btn.setToolTip("选择要发布的本地视频文件")
        文件行.addWidget(self.publish_file_input, 1)
        文件行.addWidget(self.publish_file_btn)

        标题行 = QHBoxLayout()
        self.publish_title_input = QLineEdit()
        self.publish_title_input.setPlaceholderText("作品标题（抖音上限 30 字，硬限制）")
        self.publish_title_input.setMaxLength(30)
        self.publish_title_count = QLabel("0/30")
        self.publish_title_count.setMinimumWidth(56)
        标题行.addWidget(QLabel("标题"))
        标题行.addWidget(self.publish_title_input, 1)
        标题行.addWidget(self.publish_title_count)

        self.publish_desc_editor = QPlainTextEdit()
        self.publish_desc_editor.setPlaceholderText("作品正文（可空，会填在标题下方的描述区）")
        self.publish_desc_editor.setFixedHeight(88)

        话题行 = QHBoxLayout()
        self.publish_tags_input = QLineEdit()
        self.publish_tags_input.setPlaceholderText("话题，逗号分隔；如：影视剪辑,电影解说")
        话题行.addWidget(QLabel("话题"))
        话题行.addWidget(self.publish_tags_input, 1)

        封面行 = QHBoxLayout()
        self.publish_cover_v_input = QLineEdit()
        self.publish_cover_v_input.setPlaceholderText("竖版封面 3:4（可空）")
        self.publish_cover_v_btn = QPushButton("选择")
        self.publish_cover_h_input = QLineEdit()
        self.publish_cover_h_input.setPlaceholderText("横版封面 4:3（可空）")
        self.publish_cover_h_btn = QPushButton("选择")
        封面行.addWidget(QLabel("封面"))
        封面行.addWidget(self.publish_cover_v_input, 1)
        封面行.addWidget(self.publish_cover_v_btn)
        封面行.addWidget(self.publish_cover_h_input, 1)
        封面行.addWidget(self.publish_cover_h_btn)

        选项行 = QHBoxLayout()
        self.publish_schedule_check = QCheckBox("定时发布")
        self.publish_schedule_input = QLineEdit()
        self.publish_schedule_input.setPlaceholderText("2026-12-01 20:00")
        self.publish_schedule_input.setFixedWidth(170)
        self.publish_schedule_input.setEnabled(False)
        self.publish_ai_check = QCheckBox("内容由AI生成（自主声明）")
        self.publish_ai_check.setToolTip("勾选后发布前会在「自主声明」里选「内容由AI生成」")
        self.publish_headless_check = QCheckBox("无头运行")
        self.publish_headless_check.setToolTip("不弹浏览器窗口；遇到短信验证无法人工处理，建议保持不勾选")
        self.publish_open_btn = QPushButton("🖥 打开创作者中心")
        self.publish_open_btn.setToolTip("复用已保存登录态打开创作者中心，处置完关窗即可")
        选项行.addWidget(self.publish_schedule_check)
        选项行.addWidget(self.publish_schedule_input)
        选项行.addStretch(1)
        选项行.addWidget(self.publish_ai_check)
        选项行.addWidget(self.publish_headless_check)
        选项行.addWidget(self.publish_open_btn)

        按钮行 = QHBoxLayout()
        self.publish_status_label = QLabel("就绪：登录后填入视频与标题即可发布")
        self.publish_status_label.setWordWrap(True)
        self.publish_draft_btn = QPushButton("存草稿")
        self.publish_now_btn = QPushButton("🚀 立即发布")
        按钮行.addWidget(self.publish_status_label, 1)
        按钮行.addWidget(self.publish_draft_btn)
        按钮行.addWidget(self.publish_now_btn)

        self.publish_progress = QProgressBar()
        self.publish_progress.setRange(0, 100)
        self.publish_progress.setVisible(False)

        self.publish_log = QPlainTextEdit()
        self.publish_log.setReadOnly(True)
        self.publish_log.setFixedHeight(120)
        self.publish_log.setPlaceholderText("发布日志")
        self.publish_log.setMaximumBlockCount(300)

        layout.addLayout(文件行)
        layout.addLayout(标题行)
        layout.addWidget(self.publish_desc_editor)
        layout.addLayout(话题行)
        layout.addLayout(封面行)
        layout.addLayout(选项行)
        layout.addStretch(1)
        layout.addLayout(按钮行)
        layout.addWidget(self.publish_progress)
        layout.addWidget(self.publish_log)

        self.publish_file_btn.clicked.connect(self._on_publish_choose_video)
        self.publish_title_input.textChanged.connect(self._F刷新发布标题字数)
        self.publish_cover_v_btn.clicked.connect(lambda: self._on_publish_choose_cover("竖"))
        self.publish_cover_h_btn.clicked.connect(lambda: self._on_publish_choose_cover("横"))
        self.publish_schedule_check.toggled.connect(self.publish_schedule_input.setEnabled)
        self.publish_open_btn.clicked.connect(self._on_publish_open_creator)
        self.publish_now_btn.clicked.connect(lambda: self._on_publish_start("发布"))
        self.publish_draft_btn.clicked.connect(lambda: self._on_publish_start("存草稿"))
        return widget

    # ── 批量发布（按文件夹，文案取文件名） ──────────────────────
    def _build_publish_batch_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)

        目录行 = QHBoxLayout()
        self.batch_dir_input = QLineEdit()
        self.batch_dir_input.setPlaceholderText("选择准备好的视频文件夹（文件名即文案）")
        self.batch_dir_btn = QPushButton("选择文件夹")
        self.batch_scan_btn = QPushButton("扫描")
        目录行.addWidget(self.batch_dir_input, 1)
        目录行.addWidget(self.batch_dir_btn)
        目录行.addWidget(self.batch_scan_btn)

        规则行 = QHBoxLayout()
        self.batch_prefix_input = QLineEdit("阿炜燃剪_")
        self.batch_prefix_input.setFixedWidth(150)
        self.batch_prefix_input.setToolTip("文件名开头要剔除的部分，清空则保留原名")
        self.batch_suffix_input = QLineEdit("_1080p")
        self.batch_suffix_input.setFixedWidth(130)
        self.batch_suffix_input.setToolTip("文件名结尾要剔除的清晰度后缀")
        self.batch_interval_input = QLineEdit("8")
        self.batch_interval_input.setFixedWidth(56)
        self.batch_interval_input.setToolTip("两条之间的等待秒数，实际会再叠加 0~2 秒随机抖动")
        规则行.addWidget(QLabel("剔除前缀"))
        规则行.addWidget(self.batch_prefix_input)
        规则行.addWidget(QLabel("剔除后缀"))
        规则行.addWidget(self.batch_suffix_input)
        规则行.addWidget(QLabel("间隔(秒)"))
        规则行.addWidget(self.batch_interval_input)
        规则行.addStretch(1)

        选项行 = QHBoxLayout()
        self.batch_skip_check = QCheckBox("跳过已发布过的")
        self.batch_skip_check.setChecked(True)
        self.batch_skip_check.setToolTip("按「路径+大小」记录在配置目录，中断后重跑不会重复投稿")
        self.batch_ai_check = QCheckBox("内容由AI生成（自主声明）")
        self.batch_headless_check = QCheckBox("无头运行")
        self.batch_history_btn = QPushButton("📄 发布记录")
        self.batch_history_btn.setToolTip(
            "发布记录写在所选视频文件夹里的「发布记录.json」，跟着文件夹走；点此定位该文件")
        选项行.addWidget(self.batch_skip_check)
        选项行.addWidget(self.batch_history_btn)
        选项行.addStretch(1)
        选项行.addWidget(self.batch_ai_check)
        选项行.addWidget(self.batch_headless_check)

        self.batch_table = QTableWidget(0, 6)
        self.batch_table.setHorizontalHeaderLabels(["序号", "文件名", "标题", "话题", "封面", "状态"])
        self.batch_table.verticalHeader().setVisible(False)
        self.batch_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.batch_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.batch_table.setWordWrap(False)
        表头 = self.batch_table.horizontalHeader()
        表头.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        表头.setSectionResizeMode(1, QHeaderView.Stretch)
        表头.setSectionResizeMode(2, QHeaderView.Stretch)
        表头.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        表头.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        表头.setSectionResizeMode(5, QHeaderView.ResizeToContents)

        底部行 = QHBoxLayout()
        self.batch_status_label = QLabel("选择文件夹后点「扫描」，文件名会自动转成文案")
        self.batch_status_label.setWordWrap(True)
        self.batch_stop_btn = QPushButton("停止")
        self.batch_stop_btn.setEnabled(False)
        self.batch_start_btn = QPushButton("🚀 开始批量发布")
        self.batch_start_btn.setEnabled(False)
        底部行.addWidget(self.batch_status_label, 1)
        底部行.addWidget(self.batch_stop_btn)
        底部行.addWidget(self.batch_start_btn)

        self.batch_progress = QProgressBar()
        self.batch_progress.setRange(0, 100)
        self.batch_progress.setVisible(False)

        self.batch_log = QPlainTextEdit()
        self.batch_log.setReadOnly(True)
        self.batch_log.setFixedHeight(88)
        self.batch_log.setMaximumBlockCount(400)
        self.batch_log.setPlaceholderText("批量发布日志")

        layout.addLayout(目录行)
        layout.addLayout(规则行)
        layout.addLayout(选项行)
        layout.addWidget(self.batch_table, 1)
        layout.addWidget(self.batch_progress)
        layout.addLayout(底部行)
        layout.addWidget(self.batch_log)

        self.batch_dir_btn.clicked.connect(self._on_batch_choose_dir)
        self.batch_scan_btn.clicked.connect(self._F批量扫描)
        self.batch_start_btn.clicked.connect(self._on_batch_start)
        self.batch_stop_btn.clicked.connect(self._on_batch_stop)
        self.batch_history_btn.clicked.connect(self._on_open_history)
        self.batch_dir_input.returnPressed.connect(self._F批量扫描)
        self.batch_prefix_input.editingFinished.connect(self._F批量扫描)
        self.batch_suffix_input.editingFinished.connect(self._F批量扫描)
        return widget

    def _F批量日志(self, 文本: str):
        self.batch_log.appendPlainText(文本)

    def _F批量视频列表(self, 目录: str) -> list[str]:
        """扫描目录下的视频文件，按「自然序」排列（01、02…、10 不会排到 1 前面）。"""
        扩展名 = {".mp4", ".mov", ".m4v", ".flv", ".webm"}
        try:
            文件 = [e.path for e in os.scandir(目录)
                    if e.is_file() and os.path.splitext(e.name)[1].lower() in 扩展名]
        except Exception:
            return []
        return sorted(文件, key=lambda 路径: [
            int(片段) if 片段.isdigit() else 片段.lower()
            for 片段 in re.split(r"(\d+)", os.path.basename(路径))])

    def _on_batch_choose_dir(self):
        起始 = self.batch_dir_input.text().strip()
        if not (起始 and os.path.isdir(起始)):
            起始 = os.path.join(os.path.expanduser("~"), "Desktop")
        目录 = QFileDialog.getExistingDirectory(self, "选择视频文件夹", 起始)
        if 目录:
            self.batch_dir_input.setText(目录)
            # 前缀默认取文件夹名 + 下划线（阿炜燃剪_ / 小盒崽儿_ 都是这个规律）
            名称前缀 = os.path.basename(os.path.normpath(目录)) + "_"
            self.batch_prefix_input.setText(名称前缀)
            self._F批量扫描()

    def _F批量扫描(self):
        目录 = self.batch_dir_input.text().strip()
        if not 目录 or not os.path.isdir(目录):
            self.batch_status_label.setText("请先选择有效的视频文件夹")
            self.batch_start_btn.setEnabled(False)
            return
        文件 = self._F批量视频列表(目录)
        self.batch_table.setRowCount(0)
        self._V批量任务 = []
        if not 文件:
            self.batch_status_label.setText("该文件夹下没有找到视频文件（mp4 / mov / m4v / flv / webm）")
            self._F更新批量按钮态()
            return

        try:
            from 抖音发布通道 import (_F由文件名拆文案, _F已发布键, _F记录状态,
                                   _F查找同名封面, _F加载目录记录)
        except Exception:
            from 工具.抖音解析.抖音发布通道 import (_F由文件名拆文案, _F已发布键,
                                               _F记录状态, _F查找同名封面,
                                               _F加载目录记录)

        前缀 = self.batch_prefix_input.text().strip()
        后缀 = self.batch_suffix_input.text().strip()
        # 预读发布记录（在所选视频文件夹里），把「已经发过」的条目在扫描阶段就标出来
        已发布记录 = {}
        if self.batch_skip_check.isChecked():
            try:
                已发布记录 = _F加载目录记录(目录, self._F旧发布记录路径())
            except Exception:
                已发布记录 = {}
        已发布数 = 0
        未确认数 = 0
        有封面数 = 0
        self.batch_table.setRowCount(len(文件))
        for 行, 路径 in enumerate(文件):
            标题, 正文, 话题 = _F由文件名拆文案(os.path.basename(路径), 前缀, 后缀)
            封面 = _F查找同名封面(路径)
            if 封面:
                有封面数 += 1
            self._V批量任务.append({
                "index": 行, "path": 路径, "title": 标题, "body": 正文, "tags": 话题,
                "cover": 封面,
            })
            记录状态 = _F记录状态(已发布记录, _F已发布键(路径))
            if 记录状态 == "成功":
                已发过 = True
                已发布数 += 1
                状态文案 = "⏭ 已发布过"
            elif 记录状态 == "进行中":
                已发过 = False
                未确认数 += 1
                状态文案 = "⚠ 上次未确认"
            else:
                已发过 = False
                状态文案 = "待发布"
            序号项 = QTableWidgetItem(str(行 + 1))
            序号项.setTextAlignment(Qt.AlignCenter)
            self.batch_table.setItem(行, 0, 序号项)
            self.batch_table.setItem(行, 1, QTableWidgetItem(os.path.basename(路径)))
            self.batch_table.setItem(行, 2, QTableWidgetItem(标题))
            self.batch_table.setItem(行, 3, QTableWidgetItem(" ".join("#" + t for t in 话题)))
            封面项 = QTableWidgetItem("✅" if 封面 else "—")
            封面项.setTextAlignment(Qt.AlignCenter)
            封面项.setToolTip(封面 or "同目录没有找到「_封面.jpg/png」，将用抖音推荐封面")
            self.batch_table.setItem(行, 4, 封面项)
            self.batch_table.setItem(行, 5, QTableWidgetItem(状态文案))
        提示 = f"扫描到 {len(文件)} 条，文案取文件名；发布记录共 {len(已发布记录)} 条"
        if 有封面数:
            提示 += f"，{有封面数} 条带同名封面"
        if 已发布数:
            提示 += f"；{已发布数} 条已发布过将跳过"
        if 未确认数:
            提示 += f"，{未确认数} 条上次中断未确认"
        self.batch_status_label.setText(提示)
        self._F批量日志(
            f"扫描：{目录} → {len(文件)} 条（带封面 {有封面数} / 已发布 {已发布数}"
            f" / 未确认 {未确认数}）")
        self._F更新批量按钮态()

    def _F发布记录路径(self, 目录: str = "") -> str:
        """发布记录跟着视频走：``<所选文件夹>/发布记录.json``。"""
        目录 = (目录 or self.batch_dir_input.text().strip())
        return os.path.join(目录, "发布记录.json") if 目录 else ""

    def _F旧发布记录路径(self) -> str:
        """旧版记录（放在配置目录），仅用于一次性迁移。"""
        return os.path.join(os.path.dirname(STATE_PATH), "douyin_publish_history.json")

    def _on_open_history(self):
        目录 = self.batch_dir_input.text().strip()
        if not 目录 or not os.path.isdir(目录):
            QMessageBox.information(
                self, "发布记录", "请先选择视频文件夹，发布记录就存在该文件夹里的「发布记录.json」。")
            return
        路径 = self._F发布记录路径(目录)
        try:
            if os.path.isfile(路径):
                import subprocess
                subprocess.Popen(f'explorer /select,"{路径}"')
            else:
                os.startfile(目录)
        except Exception:
            QMessageBox.information(self, "发布记录", f"记录文件：\n{路径}")

    def _F批量线程活性(self) -> bool:
        return self._V文件夹Worker is not None and self._V文件夹Worker.isRunning()

    def _F更新批量按钮态(self):
        跑着 = self._F批量线程活性()
        self.batch_start_btn.setEnabled(bool(self._V批量任务) and not 跑着)
        self.batch_stop_btn.setEnabled(跑着)
        for 控件 in (self.batch_dir_btn, self.batch_scan_btn, self.batch_prefix_input,
                    self.batch_suffix_input, self.batch_dir_input, self.batch_skip_check,
                    self.batch_ai_check, self.batch_headless_check):
            控件.setEnabled(not 跑着)

    def _on_batch_start(self):
        if self._F批量线程活性():
            return
        if self._F发布线程活性():
            QMessageBox.warning(self, "批量发布", "单条发布正在进行，请等它结束后再批量发布。")
            return
        if not self._V批量任务:
            QMessageBox.warning(self, "批量发布", "请先选择文件夹并点「扫描」。")
            return
        try:
            间隔 = max(3.0, float(self.batch_interval_input.text().strip() or 8))
        except ValueError:
            QMessageBox.warning(self, "批量发布", "间隔秒数需为数字（≥3）。")
            return

        任务 = self._V批量任务
        预计分钟 = int(len(任务) * (间隔 + 120) / 60)
        确认 = QMessageBox.question(
            self, "批量发布",
            f"将把 {len(任务)} 条视频逐条发布到当前登录的抖音账号，文案取文件名。\n"
            f"每条之间等待约 {间隔:.0f} 秒，按每条约 2 分钟估算，全程约 {预计分钟} 分钟。\n\n是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if 确认 != QMessageBox.StandardButton.Yes:
            return

        try:
            from 抖音发布通道 import C文件夹批量发布Worker
        except Exception:
            from 工具.抖音解析.抖音发布通道 import C文件夹批量发布Worker

        self.batch_log.clear()
        self.batch_progress.setVisible(True)
        self.batch_progress.setRange(0, len(任务))
        self.batch_progress.setValue(0)
        self.batch_status_label.setText(f"批量发布开始：共 {len(任务)} 条…")
        self._F批量日志(f"批量发布开始：共 {len(任务)} 条 ← {self.batch_dir_input.text().strip()}")

        self._V文件夹Worker = C文件夹批量发布Worker(
            任务列表=任务,
            间隔秒=间隔,
            声明=("内容由AI生成" if self.batch_ai_check.isChecked() else ""),
            无头=self.batch_headless_check.isChecked(),
            状态路径=STATE_PATH,
            ua=DOUYIN_UA,
            cookie串=getattr(self.parser, "cookie", "") or "",
            跳过已发布=self.batch_skip_check.isChecked(),
            记录路径=self._F发布记录路径(self.batch_dir_input.text().strip()),
        )
        self._V文件夹Worker.状态.connect(self.batch_status_label.setText)
        self._V文件夹Worker.进度.connect(self._F批量进度)
        self._V文件夹Worker.条目状态.connect(self._F批量条目状态)
        self._V文件夹Worker.日志.connect(self._F批量日志)
        self._V文件夹Worker.完成.connect(self._on_batch_done)
        self._V文件夹Worker.finished.connect(self._F批量线程结束)
        self._F更新批量按钮态()
        self._V文件夹Worker.start()

    def _F批量条目状态(self, 行: int, 文本: str):
        if 0 <= 行 < self.batch_table.rowCount():
            项 = self.batch_table.item(行, 5)
            if 项 is None:
                项 = QTableWidgetItem("")
                self.batch_table.setItem(行, 5, 项)
            项.setText(文本)
            if 文本.startswith("⏳"):
                self.batch_table.scrollToItem(项)

    def _F批量进度(self, 完成: int, 总数: int):
        self.batch_progress.setRange(0, max(1, 总数))
        self.batch_progress.setValue(完成)
        self.batch_status_label.setText(f"批量发布中… {完成}/{总数} 已处理")

    def _F批量线程结束(self):
        worker = self._V文件夹Worker
        self._V文件夹Worker = None
        if worker is not None:
            try:
                worker.deleteLater()
            except Exception:
                pass
        self._F更新批量按钮态()

    def _on_batch_stop(self):
        if self._F批量线程活性():
            self._V文件夹Worker.F取消()
            self.batch_status_label.setText("正在停止：当前这条发完就收工…")
            self.batch_stop_btn.setEnabled(False)

    def _on_batch_done(self, 成功: int, 跳过: int, 失败: int, 最后错误: str):
        self.batch_progress.setVisible(False)
        self.batch_stop_btn.setEnabled(False)
        文案 = f"批量发布结束：成功 {成功} 条"
        if 跳过:
            文案 += f"，跳过 {跳过} 条"
        if 失败:
            文案 += f"，失败 {失败} 条"
        self.batch_status_label.setText(文案)
        self._F批量日志(文案)
        if 失败 and 最后错误:
            QMessageBox.warning(self, "批量发布部分失败", f"{文案}\n\n失败原因：{最后错误}")
        elif 成功:
            QMessageBox.information(self, "批量发布", 文案)
        self._F更新批量按钮态()

    def _F刷新发布标题字数(self, 文本: str):
        self.publish_title_count.setText(f"{len(文本 or '')}/30")

    def _on_publish_choose_video(self):
        路径, _ = QFileDialog.getOpenFileName(
            self, "选择要发布的视频", self.save_dir or "",
            "视频文件 (*.mp4 *.mov *.m4v *.flv *.webm);;所有文件 (*)")
        if 路径:
            self.publish_file_input.setText(路径)
            # 同目录有「_封面.jpg」就顺手带上（可手工改/清空）
            try:
                from 抖音发布通道 import _F查找同名封面
            except Exception:
                from 工具.抖音解析.抖音发布通道 import _F查找同名封面
            同名封面 = _F查找同名封面(路径)
            if 同名封面 and not self.publish_cover_v_input.text().strip():
                self.publish_cover_v_input.setText(同名封面)

    def _on_publish_choose_cover(self, 方向: str):
        路径, _ = QFileDialog.getOpenFileName(
            self, f"选择{方向}版封面", self.save_dir or "",
            "图片文件 (*.png *.jpg *.jpeg *.webp);;所有文件 (*)")
        if not 路径:
            return
        if 方向 == "竖":
            self.publish_cover_v_input.setText(路径)
        else:
            self.publish_cover_h_input.setText(路径)

    def _F追加发布日志(self, 文本: str):
        self.publish_log.appendPlainText(文本)

    def _F发布进度(self, 当前: int, 总数: int):
        self.publish_progress.setRange(0, max(1, 总数))
        self.publish_progress.setValue(当前)

    def _F发布线程活性(self) -> bool:
        return self._V发布Worker is not None and self._V发布Worker.isRunning()

    def _F切发布按钮态(self, 可用: bool):
        self.publish_now_btn.setEnabled(可用)
        self.publish_draft_btn.setEnabled(可用)
        self.publish_open_btn.setEnabled(可用)

    def _on_publish_start(self, 动作: str):
        if self._F发布线程活性():
            self.publish_status_label.setText("发布任务进行中，请等本轮结束后再试")
            return
        if self._V创作者Worker is not None and self._V创作者Worker.isRunning():
            self.publish_status_label.setText("请先关闭「创作者中心」窗口再发布")
            return

        视频 = self.publish_file_input.text().strip()
        if not 视频 or not os.path.isfile(视频):
            QMessageBox.warning(self, "视频发布", "请先选择一个存在的视频文件。")
            return
        标题 = self.publish_title_input.text().strip()
        if not 标题:
            QMessageBox.warning(self, "视频发布", "标题不能为空（抖音要求必填）。")
            return

        定时 = ""
        if self.publish_schedule_check.isChecked():
            定时 = self.publish_schedule_input.text().strip()
            try:
                import datetime as _dt
                时间 = _dt.datetime.strptime(定时, "%Y-%m-%d %H:%M")
            except ValueError:
                QMessageBox.warning(self, "视频发布", "定时时间格式应为 YYYY-MM-DD HH:MM，例如 2026-12-01 20:00。")
                return
            if (时间 - _dt.datetime.now()).total_seconds() < 7200:
                QMessageBox.warning(self, "视频发布", "抖音定时发布需提前 2 小时以上，请调整时间。")
                return

        话题 = [t.lstrip('#') for t in re.split(r"[,，;；\s]+", self.publish_tags_input.text()) if t.strip()]
        声明 = "内容由AI生成" if self.publish_ai_check.isChecked() else ""

        try:
            from 抖音发布通道 import C抖音发布Worker
        except Exception:
            from 工具.抖音解析.抖音发布通道 import C抖音发布Worker

        self.publish_log.clear()
        self._F追加发布日志(f"开始{动作}：{os.path.basename(视频)}")
        self.publish_progress.setVisible(True)
        self._F发布进度(0, 100)
        self._F切发布按钮态(False)
        self.publish_status_label.setText("正在准备发布…")

        self._V发布Worker = C抖音发布Worker(
            视频路径=视频,
            标题=标题,
            正文=self.publish_desc_editor.toPlainText(),
            话题=话题,
            竖封面=self.publish_cover_v_input.text().strip(),
            横封面=self.publish_cover_h_input.text().strip(),
            定时时间=定时,
            动作=动作,
            声明=声明,
            无头=self.publish_headless_check.isChecked(),
            状态路径=STATE_PATH,
            ua=DOUYIN_UA,
            cookie串=getattr(self.parser, "cookie", "") or "",
        )
        self._V发布Worker.状态.connect(self.publish_status_label.setText)
        self._V发布Worker.进度.connect(self._F发布进度)
        self._V发布Worker.日志.connect(self._F追加发布日志)
        self._V发布Worker.完成.connect(self._on_publish_done)
        self._V发布Worker.finished.connect(self._F发布线程结束)
        self._V发布Worker.start()

    def _on_publish_done(self, 成功: bool, 说明: str):
        self.publish_status_label.setText(("✅ " if 成功 else "❌ ") + 说明)
        self._F追加发布日志(说明)
        self.publish_progress.setVisible(False)
        self._F切发布按钮态(True)

    def _F发布线程结束(self):
        worker = self._V发布Worker
        self._V发布Worker = None
        if worker is not None:
            try:
                worker.deleteLater()
            except Exception:
                pass

    def _on_publish_open_creator(self):
        if self._F发布线程活性():
            self.publish_status_label.setText("发布进行中，暂不能同时打开创作者中心")
            return
        if self._V创作者Worker is not None and self._V创作者Worker.isRunning():
            self.publish_status_label.setText("创作者中心窗口已打开，处置完关窗即可")
            return
        try:
            from 抖音发布通道 import C创作者中心Worker
        except Exception:
            from 工具.抖音解析.抖音发布通道 import C创作者中心Worker

        self._V创作者Worker = C创作者中心Worker(
            状态路径=STATE_PATH,
            ua=DOUYIN_UA,
            cookie串=getattr(self.parser, "cookie", "") or "",
        )
        self._V创作者Worker.状态.connect(self.publish_status_label.setText)
        self._V创作者Worker.失败.connect(lambda t: self.publish_status_label.setText(f"❌ {t}"))
        self._V创作者Worker.finished.connect(self._F创作者线程结束)
        self._F切发布按钮态(False)
        self.publish_status_label.setText("正在打开创作者中心…")
        self._V创作者Worker.start()

    def _F创作者线程结束(self):
        worker = self._V创作者Worker
        self._V创作者Worker = None
        self._F切发布按钮态(True)
        self.publish_status_label.setText("创作者中心已关闭，可以开始发布")
        if worker is not None:
            try:
                worker.deleteLater()
            except Exception:
                pass

    def _build_table(self):
        table = QTableWidget(0, 9)
        table.setHorizontalHeaderLabels(["选择", "封面", "类型", "文案", "作者", "抖音号", "视频ID", "无水印地址", "时间"])
        table.setColumnWidth(0, 60)
        table.setColumnWidth(1, 180)
        table.setColumnWidth(2, 100)
        table.setColumnWidth(3, 280)
        table.setColumnWidth(4, 120)
        table.setColumnWidth(5, 140)
        table.setColumnWidth(6, 170)
        table.setColumnWidth(7, 240)
        table.setColumnWidth(8, 160)
        table.verticalHeader().setVisible(False)
        table.setAlternatingRowColors(True)
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        return table

    def _on_single_parse(self):
        url = self.single_input.text().strip()
        if not url:
            return
        self._F停止旧Worker("single_worker")
        self.single_parse_btn.setEnabled(False)
        self.single_download_btn.setEnabled(False)
        self.single_loading.setVisible(True)
        self.single_info.setText("解析中...")

        self.single_worker = ParseSingleWorker(self.parser, url)
        self.single_worker.result.connect(self._single_result)
        self.single_worker.error.connect(self._single_error)
        self.single_worker.finished.connect(self._single_parse_done)
        self.single_worker.start()

    def _single_parse_done(self):
        self.single_loading.setVisible(False)
        self.single_parse_btn.setEnabled(True)

    def _single_result(self, info: dict):
        content_type = info.get("content_type", "video")
        
        info_text = (
            f"ID: {info.get('aweme_id')}\n"
            f"类型: {'图集' if content_type == 'image' else '视频'}\n"
            f"时间: {format_time(info.get('create_time'))}\n"
            f"作者: {info.get('author_nickname')}\n"
            f"文案: {info.get('desc')}\n"
            f"封面: {info.get('cover_url')}\n"
        )
        
        if content_type == "video":
            qualities = info.get("qualities", [])
            qualities_text = ""
            if qualities:
                qualities_text = "\n可用质量: " + ", ".join([q.get("quality_label", q.get("ratio", "未知")) for q in qualities[:3]])
                原档 = self._F原画质(qualities)
                if 原档:
                    qualities_text += f"\n原画质: {原档.get('quality_label') or 原档.get('ratio')}"
            info_text += f"无水印: {info.get('nwm_url')}" + qualities_text
            self.single_download_btn.setEnabled(bool(info.get("nwm_url") or qualities))
            self.single_download_btn.setProperty("nwm_url", info.get("nwm_url"))
            self.single_download_btn.setProperty("qualities", qualities)
        elif content_type == "image":
            image_count = info.get("image_count", 0)
            image_data = info.get("image_data", {})
            image_urls = image_data.get("image_urls", []) if image_data else []
            info_text += f"图片数量: {image_count}张"
            self.single_download_btn.setEnabled(bool(image_urls))
            self.single_download_btn.setProperty("image_data", image_data)
        
        self.single_info.setText(info_text)
        self.single_download_btn.setProperty("content_type", content_type)
        self.single_download_btn.setProperty("desc", info.get("desc"))
        self.single_download_btn.setProperty("aweme_id", info.get("aweme_id"))
        cover_url = info.get("cover_url")
        if cover_url:
            self._set_cover(self.single_cover, cover_url, 520, 300)

    def _single_error(self, msg: str):
        self.single_info.setText(msg)

    def _on_single_download(self):
        content_type = self.single_download_btn.property("content_type") or "video"
        desc = self.single_download_btn.property("desc") or ""
        aweme_id = self.single_download_btn.property("aweme_id") or "douyin"
        selected_ratio = None

        if content_type == "video":
            qualities = self.single_download_btn.property("qualities") or []
            url = self.single_download_btn.property("nwm_url")

            if self.single_origin_check.isChecked():
                # 原画质：跳过清晰度弹窗，直接取码率最高的一档
                原档 = self._F原画质(qualities)
                if 原档:
                    url = 原档.get("url")
                    selected_ratio = 原档.get("ratio")
            # 多清晰度时弹窗选择（主线程交互），选定后交由后台线程下载
            elif qualities and len(qualities) > 1:
                dialog = QualitySelectionDialog(qualities, self)
                if dialog.exec() != QDialog.Accepted:
                    return
                selected_quality = dialog.get_selected_quality()
                if selected_quality:
                    url = selected_quality.get("url")
                    selected_ratio = selected_quality.get("ratio")
            elif not url and qualities:
                url = qualities[0].get("url")

            if not url:
                QMessageBox.warning(self, "错误", "未找到可用的视频地址")
                return

            info = {
                "content_type": "video",
                "desc": desc,
                "aweme_id": aweme_id,
                "qualities": qualities,
                "nwm_url": url,
                "download_url": url,
            }
        elif content_type == "image":
            image_data = self.single_download_btn.property("image_data") or {}
            image_urls = image_data.get("image_urls", [])
            if not image_urls:
                QMessageBox.warning(self, "错误", "未找到可用的图片地址")
                return
            info = {
                "content_type": "image",
                "desc": desc,
                "aweme_id": aweme_id,
                "image_data": image_data,
            }
        else:
            return

        self._F停止旧Worker("single_download_worker")
        self.single_progress.setVisible(True)
        self.single_progress.setValue(0)
        self.single_download_btn.setEnabled(False)

        self.single_download_worker = DownloadWorker(self.parser, [info], self.save_dir, selected_ratio)
        self.single_download_worker.progress.connect(self.single_progress.setValue)
        self.single_download_worker.done.connect(self._single_download_done)
        self.single_download_worker.start()

    def _single_download_done(self, success: int, total: int):
        self.single_progress.setVisible(False)
        self.single_download_btn.setEnabled(True)
        QMessageBox.information(self, "下载", "完成" if success > 0 else "失败")

    def _F读取每页条数(self):
        文本 = self.user_page_size.currentText()
        return None if 文本 == "全部" else int(文本)

    def _on_user_parse(self):
        url = self.user_input.text().strip()
        if not url:
            return
        self._page_size = self._F读取每页条数()
        # 重置分页状态
        self._all_infos = []
        self._page_index = 0
        self._next_cursor = 0
        self._has_more = False
        self._user_home = ""
        self._user_total = -1
        self._append_mode = False
        self._pending_page_index = 0
        # 清空上次解析缓存的作者信息，避免串号
        self.parser.current_author = {"nickname": "", "unique_id": ""}

        self._F停止旧Worker("user_worker")
        self._F停止旧Worker("list_worker")
        self._F停止旧Worker("all_worker")
        self._F停止旧Worker("retry_worker")
        self._F停止旧Worker("action_worker")
        self._F清理动作后台()
        self.user_parse_btn.setEnabled(False)
        self.user_download_btn.setEnabled(False)
        self.user_load_all_btn.setEnabled(False)
        self.user_retry_btn.setEnabled(False)
        self._F设置动作按钮态(False)
        self.user_status_label.setText("")
        self._F清空封面队列()
        self.user_table.setRowCount(0)
        self.user_count_label.setText("解析中…")
        self.user_loading.setVisible(True)

        self._F启动用户Worker(url, max_cursor=0)

    def _F启动用户Worker(self, url: str, max_cursor):
        self._loading_page = True
        self.user_worker = ParseUserWorker(
            self.parser, url, max_cursor, self._page_size
        )
        self.user_worker.result.connect(self._user_list_result)
        self.user_worker.error.connect(self._user_error)
        self.user_worker.finished.connect(self._user_parse_done)
        self.user_worker.start()

    def _user_parse_done(self):
        self.user_parse_btn.setEnabled(True)

    def _user_list_result(self, urls: list, user_home: str, total: int,
                           next_cursor, has_more: bool):
        self.user_download_btn.setEnabled(True)
        self._user_home = user_home
        # 翻页接口不重复查总数（返回 -1），不能用它覆盖首页已拿到的总数
        if total >= 0:
            self._user_total = total
        self._next_cursor = next_cursor
        self._has_more = has_more
        self.user_load_all_btn.setEnabled(bool(has_more))
        # 总数一拿到就先展示，不等逐条详情解析完成
        self._F刷新计数标签()
        if not self._append_mode:
            self._all_infos = []
            self._page_index = 0
        else:
            self._page_index = self._pending_page_index

        # 合并本页列表原始条目，供直取绕过 detail 接口
        self._V条目缓存.update(getattr(self.parser, "list_items", {}) or {})
        self._F停止旧Worker("list_worker")
        self.list_worker = ParseListWorker(self.parser, urls, self._V条目缓存)
        self.list_worker.result.connect(self._F收集详情)
        self.list_worker.error.connect(self._user_error)
        self.list_worker.done.connect(self._on_user_list_done)
        self.user_loading.setVisible(True)
        self.list_worker.start()

    def _F回填作者信息(self, info: dict):
        """详情接口缺 author 字段时，用主页列表缓存的昵称 / 抖音号兜底补齐。"""
        V作者 = getattr(self.parser, "current_author", None) or {}
        V昵称 = V作者.get("nickname") or ""
        V抖音号 = V作者.get("unique_id") or ""
        if not info.get("author_nickname") and V昵称:
            info["author_nickname"] = V昵称
        if not info.get("author_unique_id") and V抖音号:
            info["author_unique_id"] = V抖音号

    def _F按分页追加行(self, info: dict):
        """新条目已追加到 _all_infos 后，按当前分页规则决定是否实时追加一行。"""
        索引 = len(self._all_infos) - 1
        if self._page_size is None:
            # 全部模式：所有条目都在当前可见页
            self._append_row(self.user_table, info)
        else:
            起始 = self._page_index * self._page_size
            结束 = 起始 + self._page_size
            # 完成一条出一条：仅当新条目落在当前可见页时实时追加一行
            if 起始 <= 索引 < 结束:
                self._append_row(self.user_table, info)

    def _F收集详情(self, info: dict):
        self._F回填作者信息(info)
        self._all_infos.append(info)
        self._F按分页追加行(info)
        self._F刷新计数标签()

    def _on_user_list_done(self):
        self.user_loading.setVisible(False)
        self._loading_page = False
        self._F刷新分页显示()

    def _F刷新计数标签(self):
        总数 = self._user_total
        已加载 = len(self._all_infos)
        if 总数 >= 0:
            self.user_count_label.setText(f"共 {总数} 条作品 · 已加载 {已加载} 条")
        else:
            self.user_count_label.setText(f"已加载 {已加载} 条")

    def _F总页数(self) -> int:
        if not self._all_infos:
            return 1
        if self._page_size is None:
            return 1
        return (len(self._all_infos) + self._page_size - 1) // self._page_size

    def _F刷新分页显示(self):
        self._F清空封面队列()
        # 批量填充期间暂停视图刷新，避免逐行 insertRow 反复重排界面
        self.user_table.setUpdatesEnabled(False)
        self.user_table.setRowCount(0)
        总页数 = self._F总页数()
        if self._page_index >= 总页数:
            self._page_index = 总页数 - 1
        if self._page_index < 0:
            self._page_index = 0

        if self._page_size is None:
            切片 = self._all_infos
        else:
            起始 = self._page_index * self._page_size
            结束 = 起始 + self._page_size
            切片 = self._all_infos[起始:结束]
        for info in 切片:
            self._append_row(self.user_table, info)
        self.user_table.setUpdatesEnabled(True)

        self._F刷新计数标签()

        self.user_page_label.setText(f"第 {self._page_index + 1}/{总页数} 页")
        self.user_prev_btn.setEnabled(self._page_index > 0)
        self.user_next_btn.setEnabled(self._page_index + 1 < 总页数 or self._has_more)
        self._F更新重试按钮态()
        self._F更新动作按钮态()

    def _on_prev_page(self):
        if self._page_index > 0:
            self._page_index -= 1
            self._F刷新分页显示()

    def _on_next_page(self):
        if self._loading_page:
            return
        总页数 = self._F总页数()
        if self._page_index + 1 < 总页数:
            self._page_index += 1
            self._F刷新分页显示()
            return
        # 已到本地末尾且接口还有下一页：带游标后台拉取
        if self._has_more and self._user_home:
            self._pending_page_index = 总页数
            self._append_mode = True
            self._F停止旧Worker("user_worker")
            self.user_loading.setVisible(True)
            self._F启动用户Worker(self._user_home, self._next_cursor)

    def _on_page_size_changed(self, 文本: str):
        if 文本 == "全部":
            self._page_size = None
        else:
            try:
                self._page_size = int(文本)
            except (TypeError, ValueError):
                return
        self._page_index = 0
        self._F刷新分页显示()

    def _on_load_all(self):
        if self._loading_page:
            return
        if not self._user_home:
            QMessageBox.information(self, "提示", "请先解析一个主页链接")
            return
        已有 = {info.get("url") for info in self._all_infos if info.get("url")}
        self._pending_map = {}
        self._V全部已归位 = 0
        self._F停止旧Worker("all_worker")
        self._F停止旧Worker("user_worker")
        self._F停止旧Worker("list_worker")
        self.user_load_all_btn.setEnabled(False)
        self.user_loading.setVisible(True)
        self.user_status_label.setText("正在加载全部作品…")
        self._loading_page = True

        每页 = self._page_size if isinstance(self._page_size, int) else 20
        self.all_worker = ParseAllWorker(
            self.parser, self._user_home, self._next_cursor,
            每页, existing_urls=已有, concurrency=2,
            items=self._V条目缓存)
        self.all_worker.result.connect(self._F收集全部详情)
        self.all_worker.progress.connect(self._F全部进度)
        self.all_worker.status.connect(self._F全部状态)
        self.all_worker.error.connect(self._user_error)
        self.all_worker.done.connect(self._on_all_done)
        self.all_worker.start()

    def _F归位全部详情(self):
        """并发乱序回传：按原始序号把连续就绪的前缀归位到列表并实时上屏。"""
        while self._V全部已归位 in self._pending_map:
            payload = self._pending_map.pop(self._V全部已归位)
            self._F回填作者信息(payload)
            self._all_infos.append(payload)
            self._F按分页追加行(payload)
            self._V全部已归位 += 1
        self._F刷新计数标签()

    def _F收集全部详情(self, 包: dict):
        self._pending_map[包["index"]] = 包["payload"]
        self._F归位全部详情()

    def _F全部进度(self, 完成: int, 总数: int):
        self.user_status_label.setText(f"加载全部：{完成}/{总数}")

    def _F全部状态(self, 文案: str):
        if 文案:
            self.user_status_label.setText(文案)

    def _on_all_done(self, 成功: int, 失败: int, 总数: int):
        self._loading_page = False
        self.user_loading.setVisible(False)
        # 按原始序号归位合并，避免并发返回乱序
        for 索引 in sorted(self._pending_map):
            self._all_infos.append(self._pending_map[索引])
        self._pending_map = {}
        self._V全部已归位 = 0
        拉取失败 = getattr(self.all_worker, "_拉取失败", False)
        完整结束 = getattr(self.all_worker, "_完整结束", False)
        拉取原因 = getattr(self.all_worker, "_拉取原因", "")

        if 总数 > 0 and 完整结束 and not 拉取失败:
            # 正常翻到接口末尾：全部加载完毕，禁用按钮
            self._has_more = False
            self.user_load_all_btn.setEnabled(False)
            文案 = f"已加载全部：拉取 {总数} 条，成功 {成功} 条"
            if 失败 > 0:
                文案 += f"，{失败} 条解析失败（已占位）"
        else:
            # 中途失败 / 未拉到新条目：保留游标与 has_more，恢复按钮允许重试
            self.user_load_all_btn.setEnabled(bool(self._has_more and self._user_home))
            if 总数 > 0:
                文案 = f"部分加载：拉取 {总数} 条，成功 {成功} 条；{拉取原因 or '翻页中断，可重试'}"
            else:
                文案 = f"加载全部失败：{拉取原因 or '未拉取到新作品'}"
        self.user_status_label.setText(文案)
        self._F更新重试按钮态()
        self._F更新动作按钮态()
        self._F刷新分页显示()

    def _on_retry_failed(self):
        if self._loading_page:
            return
        任务 = [(i, info.get("url")) for i, info in enumerate(self._all_infos)
                if info.get("_parse_failed") and info.get("url")]
        if not 任务:
            QMessageBox.information(self, "提示", "没有解析失败的条目")
            return
        self._F停止旧Worker("retry_worker")
        self._F停止旧Worker("all_worker")
        self.user_retry_btn.setEnabled(False)
        self.user_loading.setVisible(True)
        self.user_status_label.setText(f"正在重试 {len(任务)} 条失败条目…")
        self._loading_page = True

        self.retry_worker = RetryWorker(self.parser, 任务, items=self._V条目缓存)
        self.retry_worker.result.connect(self._F重试结果)
        self.retry_worker.progress.connect(self._F全部进度)
        self.retry_worker.error.connect(self._user_error)
        self.retry_worker.done.connect(self._on_retry_done)
        self.retry_worker.start()

    def _F重试结果(self, 包: dict):
        索引 = 包["index"]
        payload = 包["payload"]
        if 0 <= 索引 < len(self._all_infos):
            self._F回填作者信息(payload)
            self._all_infos[索引] = payload

    def _on_retry_done(self, 成功: int, 仍失败: int):
        self._loading_page = False
        self.user_loading.setVisible(False)
        文案 = f"重试完成：成功 {成功} 条"
        if 仍失败 > 0:
            文案 += f"，{仍失败} 条仍失败"
        self.user_status_label.setText(文案)
        self._F刷新分页显示()

    def _F更新重试按钮态(self):
        有失败 = any(info.get("_parse_failed") for info in self._all_infos)
        self.user_retry_btn.setEnabled(有失败 and not self._loading_page)

    # ---- 批量点赞 / 收藏 ----

    def _F可操作条目(self) -> list[tuple[str, int]]:
        """筛出已勾选、有 aweme_id、非解析失败占位的作品，返回 [(aweme_id, item_type)]。"""
        结果: list[tuple[str, int]] = []
        for info in self._get_checked_video_infos(self.user_table):
            vid = info.get("aweme_id")
            if not vid or info.get("_parse_failed"):
                continue
            item_type = 1 if info.get("content_type") == "image" else 0
            结果.append((vid, item_type))
        return 结果

    def _on_batch_action(self, 动作: str):
        if self._loading_page or self._V动作忙碌:
            return
        if self._action_worker is not None and self._action_worker.isRunning():
            return
        if self._action_check_worker is not None and self._action_check_worker.isRunning():
            return
        if self._V动作自检Worker is not None and self._V动作自检Worker.isRunning():
            return
        if self._V动作批量Worker is not None and self._V动作批量Worker.isRunning():
            return

        任务 = self._F可操作条目()
        if not 任务:
            QMessageBox.information(self, "提示", "请先勾选要操作的作品")
            return

        # 登录态自检走浏览器通道：页面内 fetch self 带浏览器环境；
        # 纯 requests 读接口会被风控误判状态码=8，不能作为写操作准入依据。
        self._V动作忙碌 = True
        self._F停止旧Worker("action_check_worker")
        self._F设置动作按钮态(False)
        self.user_loading.setVisible(True)
        self.user_status_label.setText("正在校验登录态…")

        # 暂存待执行的动作上下文，自检通过后弹确认框再启动批量
        self._V待动作为 = 动作
        self._V待操作任务 = 任务

        # 释放上一次残留的浏览器通道 / 后台线程，避免 profile 与视图累积
        self._F清理动作后台()

        # 仅走 Playwright 浏览器通道；环境不可用直接提示，不再回退 QWebEngine 内嵌通道
        if not self._F启动Playwright自检():
            self._V动作忙碌 = False
            self.user_loading.setVisible(False)
            self._F更新动作按钮态()
            QMessageBox.warning(
                self, "浏览器环境缺失",
                self._V环境缺失文案 or "动作通道不可用，请安装 Edge/Chrome 浏览器后重试")

    def _F动作凭证(self) -> tuple[str, str]:
        """取当前 Cookie 与 UA，供 Playwright 动作通道复用。"""
        cookie = getattr(self.parser, "cookie", "") or ""
        ua = getattr(self.parser, "user_agent", "") or DOUYIN_UA
        return cookie, ua

    def _F清理动作后台(self):
        """取消并释放上一次残留的动作通道与自检 / 批量后台线程。"""
        for _worker in (self._V动作自检Worker, self._V动作批量Worker):
            if _worker is not None:
                try:
                    if hasattr(_worker, "F取消"):
                        _worker.F取消()
                    if _worker.isRunning():
                        _worker.quit()
                        _worker.wait(2000)
                    _worker.deleteLater()
                except Exception:
                    pass
        self._V动作自检Worker = None
        self._V动作批量Worker = None

    def _F启动Playwright自检(self) -> bool:
        """拉起 Playwright 自检线程；环境不可用返回 False，由调用方提示环境缺失。"""
        try:
            from 浏览器动作通道PW import C动作自检Worker
            from 浏览器公共底座 import F检查浏览器环境
        except Exception:
            return False
        就绪, 检查文案 = F检查浏览器环境()
        if not 就绪:
            self._V环境缺失文案 = 检查文案
            return False
        cookie, ua = self._F动作凭证()
        self._V动作自检Worker = C动作自检Worker(cookie_str=cookie, state_path=STATE_PATH, ua=ua)
        self._V动作自检Worker.checked.connect(self._on动作自检完成)
        self._V动作自检Worker.finished.connect(self._on自检线程结束)
        self._V动作自检Worker.start()
        return True

    def _on自检线程结束(self):
        if self._V动作自检Worker is not None:
            self._V动作自检Worker.deleteLater()
            self._V动作自检Worker = None

    def _on批量线程结束(self):
        if self._V动作批量Worker is not None:
            self._V动作批量Worker.deleteLater()
            self._V动作批量Worker = None

    def _on动作自检完成(self, 有效: bool, 最后错误: str):
        """自检线程回传：失败提示并还原按钮态；通过后弹确认框，同意再启动批量线程。"""
        if not 有效:
            self._V动作忙碌 = False
            self.user_loading.setVisible(False)
            self.user_status_label.setText("")
            self._F更新动作按钮态()
            if ("未检测到可用的浏览器" in 最后错误 or "Playwright 运行库" in 最后错误
                    or "未安装 Playwright" in 最后错误):
                QMessageBox.warning(self, "浏览器环境缺失", 最后错误)
            else:
                QMessageBox.warning(
                    self, "登录态失效",
                    f"当前 Cookie 未被服务端识别为登录态（点赞/收藏等写操作需要有效登录），\n"
                    f"请重新在「网页登录」完成登录并提取保存 Cookie。\n\n详情：{最后错误}"
                )
            return

        动作 = getattr(self, "_V待动作为", "")
        任务 = getattr(self, "_V待操作任务", [])
        if not 动作 or not 任务:
            self._V动作忙碌 = False
            self.user_loading.setVisible(False)
            self._F更新动作按钮态()
            return

        确认 = QMessageBox.question(
            self, f"确认{动作}",
            f"将对已勾选的 {len(任务)} 条作品执行「{动作}」，串行限速逐条提交。\n是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if 确认 != QMessageBox.StandardButton.Yes:
            self._V动作忙碌 = False
            self.user_loading.setVisible(False)
            self.user_status_label.setText("")
            self._F更新动作按钮态()
            return

        self.user_status_label.setText(f"正在{动作} {len(任务)} 条作品…")

        # 仅走 Playwright 批量线程；环境不可用直接提示，不再回退 QWebEngine 内嵌通道
        if not self._F启动Playwright批量(任务, 动作):
            提示 = self._V环境缺失文案 or "批量动作通道不可用，请安装 Edge/Chrome 浏览器后重试"
            self._user_error(提示)

    def _F启动Playwright批量(self, 任务: list, 动作: str) -> bool:
        """拉起 Playwright 批量写操作线程；环境不可用返回 False。"""
        try:
            from 浏览器动作通道PW import C动作批量Worker
            from 浏览器公共底座 import F检查浏览器环境
        except Exception:
            return False
        就绪, 检查文案 = F检查浏览器环境()
        if not 就绪:
            self._V环境缺失文案 = 检查文案
            return False
        cookie, ua = self._F动作凭证()
        self._V动作批量Worker = C动作批量Worker(
            cookie_str=cookie, state_path=STATE_PATH, ua=ua,
            任务=任务, 动作=动作)
        self._V动作批量Worker.progress.connect(self._F动作进度)
        self._V动作批量Worker.error.connect(self._user_error)
        self._V动作批量Worker.done.connect(self._on动作完成)
        self._V动作批量Worker.finished.connect(self._on批量线程结束)
        self._V动作批量Worker.start()
        return True

    def _F动作进度(self, 完成: int, 总数: int):
        self.user_status_label.setText(f"操作中… {完成}/{总数}")

    def _on动作完成(self, 成功: int, 失败: int, 总数: int, 最后错误: str = ""):
        self._loading_page = False
        self._V动作忙碌 = False
        self.user_loading.setVisible(False)
        文案 = f"批量操作完成：成功 {成功} 条"
        if 失败 > 0:
            文案 += f"，{失败} 条失败"
        self.user_status_label.setText(文案)
        if 失败 > 0 and 最后错误:
            QMessageBox.warning(self, "部分操作失败", f"{文案}\n\n失败原因：{最后错误}")
        self._F刷新分页显示()

    def _F设置动作按钮态(self, 启用: bool):
        for 按钮 in (self.user_digg_btn, self.user_undigg_btn,
                      self.user_collect_btn, self.user_uncollect_btn):
            按钮.setEnabled(启用)

    def _F更新动作按钮态(self):
        可操作 = bool(self._F可操作条目()) and not self._loading_page
        self._F设置动作按钮态(可操作)
        self._F更新克隆按钮态()

    # ── 克隆勾选：下载 + 逐条发布 ───────────────────────────────
    def _F克隆候选(self) -> list[dict]:
        """可克隆的作品：**已勾选**、已解析成功、视频类型、有无水印直链（图集 / 失败占位剔除）。"""
        候选 = []
        for info in self._get_checked_video_infos(self.user_table):
            if not info or info.get("_parse_failed"):
                continue
            if info.get("content_type", "video") != "video":
                continue
            if not (info.get("nwm_url") or "").strip():
                continue
            候选.append(info)
        return 候选

    def _F克隆线程活性(self) -> bool:
        return self._V克隆Worker is not None and self._V克隆Worker.isRunning()

    def _F更新克隆按钮态(self):
        可用 = (bool(self._F克隆候选()) and not self._loading_page
                and not self._F克隆线程活性())
        self.user_clone_btn.setEnabled(可用)

    def _on_clone_checked(self):
        if self._loading_page or self._F克隆线程活性():
            return
        if self._V动作忙碌 or self._F发布线程活性():
            QMessageBox.warning(self, "克隆勾选", "另一项浏览器任务正在进行，请等它结束后再克隆。")
            return

        候选 = self._F克隆候选()
        if not 候选:
            勾选 = self._get_checked_video_infos(self.user_table)
            提示 = ("请先勾选要克隆发布的视频。" if not 勾选
                    else "勾选的作品里没有可发布的视频（图集、解析失败或无直链的会被跳过）。")
            QMessageBox.warning(self, "克隆勾选", 提示)
            return

        确认 = QMessageBox.question(
            self, "克隆勾选",
            f"将把勾选的 {len(候选)} 条视频逐条下载并发布到当前登录的抖音账号。\n"
            "这是真实投稿，发布成功后会直接出现在你的作品列表里。\n\n是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if 确认 != QMessageBox.StandardButton.Yes:
            return

        try:
            from 抖音发布通道 import C批量克隆Worker
        except Exception:
            from 工具.抖音解析.抖音发布通道 import C批量克隆Worker

        self.publish_log.clear()
        self.user_loading.setVisible(True)
        self.user_loading.setRange(0, 0)
        self.user_progress.setVisible(True)
        self.user_progress.setRange(0, len(候选))
        self.user_progress.setValue(0)
        self.user_status_label.setText(f"克隆勾选开始：共 {len(候选)} 条，逐条下载并发布…")
        self._F追加发布日志(f"克隆勾选开始：共 {len(候选)} 条")

        self._V克隆Worker = C批量克隆Worker(
            任务列表=候选,
            声明=("内容由AI生成" if self.publish_ai_check.isChecked() else ""),
            无头=self.publish_headless_check.isChecked(),
            状态路径=STATE_PATH,
            ua=DOUYIN_UA,
            cookie串=getattr(self.parser, "cookie", "") or "",
        )
        self._V克隆Worker.状态.connect(self.user_status_label.setText)
        self._V克隆Worker.进度.connect(self._F克隆进度)
        self._V克隆Worker.日志.connect(self._F追加发布日志)
        self._V克隆Worker.完成.connect(self._on_clone_done)
        self._V克隆Worker.finished.connect(self._F克隆线程结束)
        self.user_clone_btn.setEnabled(False)
        self._V克隆Worker.start()

    def _F克隆进度(self, 完成: int, 总数: int):
        self.user_progress.setRange(0, max(1, 总数))
        self.user_progress.setValue(完成)
        self.user_status_label.setText(f"克隆勾选中… {完成}/{总数} 已处理")

    def _on_clone_done(self, 成功: int, 失败: int, 总数: int, 最后错误: str):
        self.user_loading.setVisible(False)
        self.user_progress.setVisible(False)
        文案 = f"克隆勾选完成：成功 {成功} 条"
        if 失败 > 0:
            文案 += f"，失败 {失败} 条"
        self.user_status_label.setText(文案)
        self._F追加发布日志(文案)
        if 失败 > 0 and 最后错误:
            QMessageBox.warning(self, "克隆勾选部分失败", f"{文案}\n\n失败原因：{最后错误}")
        else:
            QMessageBox.information(self, "克隆勾选", 文案)
        self._F更新克隆按钮态()

    def _F克隆线程结束(self):
        worker = self._V克隆Worker
        self._V克隆Worker = None
        if worker is not None:
            try:
                worker.deleteLater()
            except Exception:
                pass
        self._F更新克隆按钮态()

    def _user_error(self, msg: str):
        self._V动作忙碌 = False
        self.user_loading.setVisible(False)
        self._loading_page = False
        self.user_load_all_btn.setEnabled(bool(self._has_more and self._user_home))
        self._F更新重试按钮态()
        self._F更新动作按钮态()
        QMessageBox.warning(self, "解析失败", msg)

    _V分辨率权重 = {"2160p": 6, "1440p": 5, "1080p": 4, "720p": 3,
                    "540p": 2, "480p": 1, "360p": 0}

    def _F原画质(self, qualities: list) -> dict | None:
        """「原画质」档位：码率最高优先，码率相同按分辨率高者优先。"""
        if not qualities:
            return None
        return max(qualities, key=lambda q: (
            int(q.get("bit_rate") or 0),
            self._V分辨率权重.get(str(q.get("ratio") or "").lower(), 0)))

    def _F读取下载线程(self) -> int:
        try:
            return max(1, int(self.user_thread_combo.currentText()))
        except (TypeError, ValueError, AttributeError):
            return DownloadWorker._V默认并发

    def _on_user_download(self):
        video_infos = self._get_checked_video_infos(self.user_table)
        if not video_infos:
            QMessageBox.warning(self, "提示", "请先勾选要下载的内容")
            return

        video_only_infos = [info for info in video_infos if info.get("content_type", "video") == "video"]
        selected_ratio = None

        # 仅当存在多个清晰度档位时弹窗选择；勾了原画质则直接取最高码率，不弹窗
        if video_only_infos and not self.user_origin_check.isChecked():
            available_ratios = self._get_all_available_ratios(video_only_infos)
            if available_ratios and len(available_ratios) > 1:
                quality_list = []
                for ratio in available_ratios:
                    代表 = next(
                        (q for info in video_only_infos
                         for q in info.get("qualities", []) if q.get("ratio") == ratio),
                        None)
                    if 代表:
                        quality_list.append(代表)
                if quality_list:
                    dialog = QualitySelectionDialog(quality_list, self)
                    dialog.setWindowTitle("选择批量下载的视频质量")
                    if dialog.exec() == QDialog.Accepted:
                        selected_quality = dialog.get_selected_quality()
                        if selected_quality:
                            selected_ratio = selected_quality.get("ratio")
                    else:
                        return

        self._F停止旧Worker("download_worker")
        self.user_progress.setVisible(True)
        self.user_progress.setValue(0)
        self.user_download_btn.setEnabled(False)
        self.user_status_label.setText("")

        self.download_worker = DownloadWorker(
            self.parser, video_infos, self.save_dir, selected_ratio,
            concurrency=self._F读取下载线程())
        self.download_worker.progress.connect(self.user_progress.setValue)
        self.download_worker.status.connect(self.user_status_label.setText)
        self.download_worker.done.connect(self._download_done)
        self.download_worker.start()

    def _download_done(self, success: int, total: int):
        self.user_progress.setVisible(False)
        self.user_download_btn.setEnabled(True)
        self.user_status_label.setText("")
        QMessageBox.information(self, "下载完成", f"成功 {success} / {total}")

    # ── 导出 Excel ──────────────────────────────────────────────
    def _F作品类型文案(self, info: dict) -> str:
        content_type = info.get("content_type", "video")
        if content_type == "image":
            image_count = info.get("image_count", 0)
            return f"图集({image_count}张)" if image_count else "图集"
        return "视频"

    def _F作品无水印地址(self, info: dict) -> str:
        content_type = info.get("content_type", "video")
        if content_type == "image":
            image_data = info.get("image_data") or {}
            image_urls = image_data.get("image_urls") or []
            return image_urls[0] if image_urls else "-"
        return info.get("nwm_url") or "-"

    def _F导出Excel(self):
        V全部详情 = self._all_infos
        if not V全部详情:
            QMessageBox.warning(self, "导出", "暂无可导出的作品列表，请先解析")
            return

        V表头 = ["序号", "作者", "抖音号", "类型", "文案", "视频ID", "无水印地址", "封面地址", "发布时间"]
        V行数据 = []
        for V序号, info in enumerate(V全部详情, start=1):
            V行数据.append([
                V序号,
                info.get("author_nickname") or "",
                info.get("author_unique_id") or "",
                self._F作品类型文案(info),
                info.get("desc") or "",
                info.get("aweme_id") or "",
                self._F作品无水印地址(info),
                info.get("cover_url") or "",
                format_time(info.get("create_time")),
            ])

        # 文件名按作者昵称命名：昵称缺失回退抖音号，再回退默认名
        V首条 = V全部详情[0]
        V昵称 = (V首条.get("author_nickname") or "").strip()
        V抖音号 = (V首条.get("author_unique_id") or "").strip()
        V原始主体 = (V昵称 or V抖音号).strip()
        V时间戳 = datetime.now().strftime("%Y%m%d_%H%M%S")
        if V原始主体:
            V文件名主体 = safe_filename(V原始主体, "抖音作品列表")
            V文件名 = f"{V文件名主体}_作品列表_{V时间戳}.xlsx"
        else:
            V文件名 = f"抖音作品列表_{V时间戳}.xlsx"

        V默认目录 = self.save_dir or os.path.expanduser("~")
        V默认路径 = os.path.join(V默认目录, V文件名)
        V路径, _ = QFileDialog.getSaveFileName(
            self, "导出作品列表", V默认路径,
            "Excel 表格 (*.xlsx);;CSV 表格 (*.csv)")
        if not V路径:
            return

        V后缀 = os.path.splitext(V路径)[1].lower()
        V写xlsx = V后缀 != ".csv"

        try:
            if V写xlsx:
                from openpyxl import Workbook
                from openpyxl.styles import Alignment, Font, PatternFill
                from openpyxl.utils import get_column_letter

                V工作簿 = Workbook()
                V工作表 = V工作簿.active
                V工作表.title = "作品列表"
                V工作表.append(V表头)

                V表头填充 = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
                V表头字体 = Font(bold=True, color="FFFFFF")
                V对齐 = Alignment(vertical="center", wrap_text=True)
                for V单元格 in V工作表[1]:
                    V单元格.fill = V表头填充
                    V单元格.font = V表头字体
                    V单元格.alignment = V对齐

                for V行 in V行数据:
                    V工作表.append(V行)

                V列宽 = [6, 14, 16, 12, 40, 20, 50, 40, 20]
                for V列号, V宽 in enumerate(V列宽, start=1):
                    V工作表.column_dimensions[get_column_letter(V列号)].width = V宽

                V工作簿.save(V路径)
            else:
                with open(V路径, "w", encoding="utf-8-sig", newline="") as V文件:
                    V写入器 = csv.writer(V文件)
                    V写入器.writerow(V表头)
                    V写入器.writerows(V行数据)
        except ImportError:
            # 环境缺少 openpyxl：自动降级为 CSV（带 BOM，Excel 可直接打开）
            if V写xlsx:
                V路径 = os.path.splitext(V路径)[0] + ".csv"
            try:
                with open(V路径, "w", encoding="utf-8-sig", newline="") as V文件:
                    V写入器 = csv.writer(V文件)
                    V写入器.writerow(V表头)
                    V写入器.writerows(V行数据)
            except Exception as V异常:
                QMessageBox.warning(self, "导出失败", f"写入文件失败：{V异常}")
                return
            QMessageBox.information(self, "导出完成",
                                    f"当前环境缺少 openpyxl，已导出为 CSV：\n{V路径}\n共 {len(V行数据)} 条")
            return
        except Exception as V异常:
            QMessageBox.warning(self, "导出失败", f"写入文件失败：{V异常}")
            return

        QMessageBox.information(self, "导出完成",
                                f"已导出 {len(V行数据)} 条作品：\n{V路径}")

    def _toggle_all(self, table: QTableWidget, checked: bool):
        # 批量改写勾选期间阻断 itemChanged：逐条触发槽函数会全表扫描刷新按钮态，
        # 作品数较多时形成 O(N²) 卡顿；批量结束后统一刷新一次即可。
        table.blockSignals(True)
        try:
            for row in range(table.rowCount()):
                item = table.item(row, 0)
                if item:
                    item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        finally:
            table.blockSignals(False)
        self._F更新动作按钮态()

    def _get_checked_video_infos(self, table: QTableWidget) -> list[dict]:
        """Get checked video info dicts instead of just URLs"""
        infos = []
        for row in range(table.rowCount()):
            item = table.item(row, 0)
            if item and item.checkState() == Qt.Checked:
                info = item.data(Qt.UserRole)
                if info and isinstance(info, dict):
                    infos.append(info)
        return infos
    
    def _get_all_available_ratios(self, video_infos: list[dict]) -> set[str]:
        """Extract all available ratios from video infos"""
        ratios = set()
        for info in video_infos:
            qualities = info.get("qualities", [])
            for q in qualities:
                ratio = q.get("ratio")
                if ratio:
                    ratios.add(ratio)
        return sorted(ratios, key=lambda x: {"1080p": 5, "720p": 4, "540p": 3, "480p": 2, "360p": 1}.get(x, 0), reverse=True)

    def _append_row(self, table: QTableWidget, info: dict):
        row = table.rowCount()
        table.insertRow(row)
        table.setRowHeight(row, 110)

        check_item = QTableWidgetItem()
        check_item.setCheckState(Qt.Unchecked)
        # Store full info dict instead of just URL
        check_item.setData(Qt.UserRole, info)
        table.setItem(row, 0, check_item)

        cover_label = QLabel()
        cover_label.setFixedSize(180, 100)
        cover_label.setAlignment(Qt.AlignCenter)
        if info.get("cover_url"):
            self._set_cover(cover_label, info["cover_url"], 180, 100)
        table.setCellWidget(row, 1, cover_label)

        # Content type column
        content_type = info.get("content_type", "video")
        type_text = "视频"
        if content_type == "image":
            image_count = info.get("image_count", 0)
            type_text = f"图集({image_count}张)"
        
        type_item = QTableWidgetItem(type_text)
        table.setItem(row, 2, type_item)

        desc_item = QTableWidgetItem(info.get("desc") or "")
        if info.get("_fail_reason"):
            desc_item.setToolTip(f"解析失败原因：{info['_fail_reason']}")
        table.setItem(row, 3, desc_item)
        table.setItem(row, 4, QTableWidgetItem(info.get("author_nickname") or ""))
        table.setItem(row, 5, QTableWidgetItem(info.get("author_unique_id") or ""))
        table.setItem(row, 6, QTableWidgetItem(info.get("aweme_id") or ""))

        # 无水印地址：视频取 nwm_url；图集取首图地址，均缺失则占位
        if content_type == "image":
            image_data = info.get("image_data") or {}
            image_urls = image_data.get("image_urls") or []
            地址 = image_urls[0] if image_urls else "-"
        else:
            地址 = info.get("nwm_url") or "-"
        地址_item = QTableWidgetItem(地址)
        地址_item.setToolTip(地址)
        table.setItem(row, 7, 地址_item)

        table.setItem(row, 8, QTableWidgetItem(format_time(info.get("create_time"))))

    def _set_cover(self, label: QLabel, url: str, w: int, h: int):
        if not url:
            return
        # 入队等待，由调度器按并发上限放行，避免一次性建数百个下载线程
        self._V封面队列.append((weakref.ref(label), url, w, h))
        self._F调度封面()

    def _F调度封面(self):
        """按并发上限放行待加载封面；一条完成后再补位下一条。"""
        while self._V封面在载 < self._V封面并发上限 and self._V封面队列:
            引用, url, w, h = self._V封面队列.pop(0)
            label = 引用() if 引用 is not None else None
            if label is None:
                continue
            worker = CoverWorker(label, url, w, h)
            worker.loaded.connect(self._on_cover_loaded)
            self._V封面在载 += 1

            def _F完成(wk=worker):
                self._V封面在载 -= 1
                if wk in self._cover_workers:
                    self._cover_workers.remove(wk)
                self._F调度封面()

            worker.finished.connect(_F完成)
            self._cover_workers.append(worker)
            worker.start()

    def _F清空封面队列(self):
        """切换/刷新表格前丢弃尚未放行的封面任务，避免旧条目补位到新表格。"""
        self._V封面队列.clear()

    def _on_cover_loaded(self, ref, w: int, h: int, data: bytes):
        label = ref() if ref is not None else None
        if label is None:
            return
        pix = QPixmap()
        if pix.loadFromData(data):
            label.setPixmap(pix.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))

    def _on_browse_dir(self):
        path = QFileDialog.getExistingDirectory(self, "选择保存目录", self.save_dir)
        if path:
            self.save_path_input.setText(os.path.normpath(path))

    def _on_save_config(self):
        cookie = self.cookie_editor.toPlainText().strip()
        save_dir = os.path.normpath(self.save_path_input.text().strip() or DEFAULT_SAVE_DIR)
        save_config(cookie, save_dir)
        self.parser.set_cookie(cookie)
        self.save_dir = save_dir
        QMessageBox.information(self, "保存", "配置已保存")

