# -*- coding: utf-8 -*-
"""通用启动提示与「关于」模块（PySide6，柔和原生风格）。

功能：
  * 启动后异步检查 GitHub 最新 Release（仅请求 api.github.com，失败静默）；
  * 首次运行显示赞助提示，之后每 7 天最多一次；勾选「不再显示」后永久关闭赞助提示；
  * 有新版本时在同一个窗口显示更新区（默认展示前 3 条，可展开滚动查看全部）；
  * 「关于」窗口提供启动提示开关与「立即检查更新」，可随时恢复被关闭的提示；
  * 赞助方式：支付宝二维码（assets/alipay_qr.png）+ 爱发电，备用下载：百度网盘 / Gitee。

状态文件：%AppData%/<product>/startup-notice.json（非 Windows 回退到 ~/.config/<product>/）。
零额外依赖：仅标准库 + PySide6。
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from PySide6 import QtCore, QtGui, QtWidgets

SPONSOR_URL = "https://ifdian.net/order/create?user_id=3db8e630e6dc11f1b37452540025c377"
CREATOR_URL = "https://ifdian.net/a/zhangly1403"
SPONSOR_INTERVAL_DAYS = 7
CHECK_CACHE_SECONDS = 24 * 3600
UPDATE_REPROMPT_SECONDS = 24 * 3600


@dataclass
class UpdateInfo:
    version: str
    released_at: str = ""
    notes: list[str] = field(default_factory=list)
    download_url: str = ""
    notes_url: str = ""


@dataclass
class NoticeConfig:
    app_name: str
    product_slug: str
    repo: str
    current_version: str
    subtitle: str = ""
    description: str = ""
    language: str = "zh"
    gitee_url: str = ""
    baidu_url: str = "https://pan.baidu.com/s/1iJSH0z4QNAA484NPdoNZqA?pwd=dnwm"
    license_name: str = "GPL-3.0 License"
    license_url: str = "https://www.gnu.org/licenses/gpl-3.0.html"
    author: str = "zly258 (zhangly1403)"
    email: str = "zhangly1403@qq.com"
    qr_path: str = ""
    sponsor_url: str = SPONSOR_URL
    creator_url: str = CREATOR_URL
    icon_path: str = ""
    state_dir: str = ""


STRINGS = {
    "zh": {
        "window_title": "{app} — 更新与赞助",
        "about_title": "关于 {app}",
        "update_title": "发现新版本",
        "view_notes": "查看更新内容",
        "skip_version": "跳过此版本",
        "download": "前往下载",
        "expand_notes": "展开全部（{n} 条）▾",
        "collapse_notes": "收起 ▴",
        "sponsor_head": "如果这个工具有用，欢迎赞助支持作者",
        "sponsor_body": "完全自愿，不影响任何功能。未勾选时每周最多提示一次。",
        "alipay_caption": "支付宝扫码赞助",
        "sponsor_button": "♥  爱发电赞助",
        "afdian_note": "点击在浏览器打开爱发电",
        "alt_prefix": "其他下载：",
        "alt_baidu": "百度网盘（提取码 dnwm）",
        "alt_gitee": "Gitee 镜像",
        "dont_show": "不再显示赞助提示",
        "later": "稍后",
        "close": "关闭",
        "homepage": "项目主页",
        "gitee": "Gitee 镜像",
        "license": "开源协议",
        "feedback": "问题反馈",
        "downloads": "下载渠道",
        "pref_head": "启动提示与更新",
        "pref_update": "启动时检查更新（发现新版本时提示）",
        "pref_sponsor": "显示赞助提示（每 7 天最多一次）",
        "check_now": "立即检查更新",
        "last_check": "上次检查：{t}",
        "never_check": "尚未检查",
        "checking": "正在检查更新…",
        "up_to_date": "当前已是最新版本 v{v}",
        "found_new": "发现新版本 v{v}",
        "check_failed": "检查失败（网络不可用或请求受限）",
        "pref_hint": "关闭自动提示后，可随时在此重新开启或手动检查更新。启动窗口的「不再显示」仅关闭赞助提示，更新仍会提示。",
        "sponsor_title": "赞助支持",
        "creator": "爱发电创作者主页",
        "sponsor_line": "如果这个工具有用，欢迎赞助支持作者持续维护。完全自愿，不影响任何功能。",
    },
    "en": {
        "window_title": "{app} — Updates & Sponsor",
        "about_title": "About {app}",
        "update_title": "New version available",
        "view_notes": "View release notes",
        "skip_version": "Skip this version",
        "download": "Download",
        "expand_notes": "Show all ({n}) ▾",
        "collapse_notes": "Collapse ▴",
        "sponsor_head": "If this tool is useful, consider sponsoring the author",
        "sponsor_body": "Completely voluntary, no features locked. Shown at most once a week.",
        "alipay_caption": "Scan with Alipay to sponsor",
        "sponsor_button": "♥  Sponsor via Afdian",
        "afdian_note": "Opens Afdian in your browser",
        "alt_prefix": "Other downloads: ",
        "alt_baidu": "Baidu Netdisk (code: dnwm)",
        "alt_gitee": "Gitee mirror",
        "dont_show": "Don't show sponsor prompt again",
        "later": "Later",
        "close": "Close",
        "homepage": "Homepage",
        "gitee": "Gitee mirror",
        "license": "License",
        "feedback": "Feedback",
        "downloads": "Downloads",
        "pref_head": "Startup notices & updates",
        "pref_update": "Check for updates on startup",
        "pref_sponsor": "Show sponsor prompt (at most once a week)",
        "check_now": "Check now",
        "last_check": "Last check: {t}",
        "never_check": "Never checked",
        "checking": "Checking for updates…",
        "up_to_date": "You are up to date (v{v})",
        "found_new": "New version v{v} found",
        "check_failed": "Check failed (offline or rate-limited)",
        "pref_hint": "Turn prompts back on or check manually here anytime. The startup checkbox only hides sponsor prompts; update notices still appear.",
        "sponsor_title": "Sponsor",
        "creator": "Afdian creator page",
        "sponsor_line": "If this tool is useful, consider sponsoring the author. Completely voluntary.",
    },
}


# ---------- 版本与 Release 解析 ----------
_SEMVER_RE = re.compile(r"^\s*[vV]?(\d+(?:\.\d+)*)(?:-([0-9A-Za-z.-]+))?")
_TAG_RE = re.compile(r"<[^>]+>")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")


def parse_version(text: str):
    if not isinstance(text, str):
        return None
    m = _SEMVER_RE.match(text)
    if not m:
        return None
    return tuple(int(p) for p in m.group(1).split(".")), m.group(2)


def is_newer_version(remote: str, local: str) -> bool:
    r = parse_version(remote)
    l = parse_version(local)
    if not r or not l:
        return False
    rn, rp = r
    ln, lp = l
    n = max(len(rn), len(ln))
    rn = rn + (0,) * (n - len(rn))
    ln = ln + (0,) * (n - len(ln))
    if rn != ln:
        return rn > ln
    if rp is None and lp is None:
        return False
    if rp is None:
        return True
    if lp is None:
        return False
    return rp > lp


def clean_release_notes(body: str, max_items: int = 60) -> list[str]:
    """把 GitHub Release 的 Markdown/HTML 说明清洗为纯文本条目。"""
    if not body:
        return []
    text = html.unescape(_TAG_RE.sub("", body))
    notes: list[str] = []
    seen = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("```") or set(line) <= set("|-: "):
            continue
        line = line.lstrip("#").strip()
        line = _MD_LINK_RE.sub(r"\1", line)
        line = re.sub(r"[`*_~]+", "", line)
        line = re.sub(r"^[-•+]\s+", "", line)
        line = re.sub(r"^\d+[.)]\s+", "", line)
        line = re.sub(r"\s+", " ", line).strip()
        if len(line) < 4 or line in ("---", "***"):
            continue
        if "简体中文" in line and "english" in line.lower():
            continue
        if line.startswith("|") or line.count("|") >= 2:
            continue
        if line.lower() in ("简体中文", "english"):
            continue
        if line in seen:
            continue
        seen.add(line)
        notes.append(line)
        if len(notes) >= max_items:
            break
    return notes


def fetch_latest_release_ex(repo: str, current_version: str,
                            timeout: float = 6.0) -> tuple[bool, Optional[UpdateInfo]]:
    """返回 (请求是否成功, 是否需要更新)。网络失败/限流时返回 (False, None)。"""
    url = "https://api.github.com/repos/%s/releases/latest" % repo
    req = urllib.request.Request(url, headers={
        "User-Agent": "%s/%s" % (repo.split("/")[-1], current_version),
        "Accept": "application/vnd.github+json",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                return False, None
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return False, None
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return True, None
    tag = str(data.get("tag_name") or "").strip()
    if not tag or not is_newer_version(tag, current_version):
        return True, None
    notes = clean_release_notes(str(data.get("body") or ""))
    html_url = str(data.get("html_url") or "").strip()
    published = str(data.get("published_at") or "")[:10]
    return True, UpdateInfo(
        version=tag.lstrip("vV"),
        released_at=published,
        notes=notes,
        download_url=html_url or "https://github.com/%s/releases/latest" % repo,
        notes_url=html_url or "https://github.com/%s/releases" % repo,
    )


def fetch_latest_release(repo: str, current_version: str, timeout: float = 6.0) -> Optional[UpdateInfo]:
    return fetch_latest_release_ex(repo, current_version, timeout)[1]


# ---------- 状态持久化 ----------
def default_state_path(product_slug: str, state_dir: str = "") -> Path:
    if state_dir:
        return Path(state_dir) / "startup-notice.json"
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / product_slug / "startup-notice.json"


def load_state(path: Path) -> dict:
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def save_state(path: Path, state: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def should_show_sponsor(state: dict, now: Optional[float] = None,
                        interval_days: int = SPONSOR_INTERVAL_DAYS) -> bool:
    if state.get("sponsor_dont_show"):
        return False
    last = state.get("last_sponsor_shown_utc") or 0
    if not last:
        return True
    now = time.time() if now is None else now
    return (now - float(last)) >= interval_days * 86400 or now < float(last)


def mark_sponsor_shown(state: dict, now: Optional[float] = None) -> None:
    state["last_sponsor_shown_utc"] = time.time() if now is None else now


# ---------- UI 样式辅助 ----------
def _link_css(color: str = "#2563EB") -> str:
    return (
        "QPushButton { border: none; background: transparent; color: %s;"
        " font-size: 12px; padding: 2px 0; text-align: left; }"
        "QPushButton:hover { text-decoration: underline; }"
        "QPushButton:pressed { color: #1D4ED8; }" % color
    )


def _soft_primary_css() -> str:
    return (
        "QPushButton { background: #3B82F6; color: #FFFFFF; border: none;"
        " border-radius: 6px; padding: 6px 14px; font-size: 12px; font-weight: 600; }"
        "QPushButton:hover { background: #2563EB; }"
        "QPushButton:pressed { background: #1D4ED8; }"
        "QPushButton:disabled { background: #93C5FD; color: #FFFFFF; }"
    )


def _soft_rose_css(height: int = 36) -> str:
    return (
        "QPushButton { background: #F43F5E; color: #FFFFFF; border: none;"
        " border-radius: 6px; height: %dpx; font-size: 12px; font-weight: 600; }"
        "QPushButton:hover { background: #E11D48; }"
        "QPushButton:pressed { background: #BE123C; }" % height
    )


def _secondary_css() -> str:
    return (
        "QPushButton { background: #FFFFFF; color: #374151; border: 1px solid #D1D5DB;"
        " border-radius: 6px; padding: 6px 16px; font-size: 12px; font-weight: 600; }"
        "QPushButton:hover { background: #F9FAFB; border-color: #9CA3AF; }"
        "QPushButton:pressed { background: #F3F4F6; }"
        "QPushButton:disabled { color: #9CA3AF; background: #F9FAFB; }"
    )


def _check_icon_path() -> str:
    for cand in (
        Path(__file__).resolve().parent / "assets" / "check_white.png",
        Path(__file__).resolve().parent / "check_white.png",
    ):
        if cand.is_file():
            return cand.as_posix()
    return ""


def _checkbox_css() -> str:
    url = _check_icon_path()
    img = ("image: url('%s');" % url) if url else ""
    return (
        "QCheckBox { color: #4B5563; font-size: 12px; spacing: 6px; }"
        "QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid #CBD5E1;"
        " border-radius: 4px; background: #FFFFFF; }"
        "QCheckBox::indicator:hover { border-color: #93C5FD; }"
        "QCheckBox::indicator:checked { background: #3B82F6; border-color: #3B82F6; %s }" % img
    )


def center_on_screen(widget, parent=None) -> None:
    """把对话框居中到父窗口所在显示器的工作区（无父窗口时用主显示器）。"""
    try:
        app = QtWidgets.QApplication.instance()
        if app is None or widget is None:
            return
        anchor = parent if parent is not None else widget.parentWidget()
        screen = None
        if anchor is not None:
            try:
                screen = QtGui.QGuiApplication.screenAt(anchor.window().frameGeometry().center())
            except Exception:
                screen = None
        if screen is None:
            screen = QtGui.QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        widget.adjustSize()
        frame = widget.frameGeometry()
        frame.moveCenter(geo.center())
        widget.move(frame.topLeft())
    except Exception:
        pass



def _qr_path_for(cfg: NoticeConfig) -> str:
    if cfg.qr_path and os.path.isfile(cfg.qr_path):
        return cfg.qr_path
    for cand in (
        Path(__file__).resolve().parent / "assets" / "alipay_qr.png",
        Path(__file__).resolve().parent / "alipay_qr.png",
    ):
        if cand.is_file():
            return str(cand)
    return ""


def _add_qr_widget(layout: QtWidgets.QVBoxLayout, cfg: NoticeConfig, caption: str,
                   size: int = 132) -> None:
    qr = QtWidgets.QLabel()
    qr.setFixedSize(size, size)
    qr.setAlignment(QtCore.Qt.AlignCenter)
    qr.setStyleSheet(
        "background: #FFFFFF; border: 1px solid #E5E7EB; border-radius: 8px; padding: 4px;"
    )
    path = _qr_path_for(cfg)
    if path:
        pix = QtGui.QPixmap(path)
        qr.setPixmap(pix.scaled(size - 12, size - 12, QtCore.Qt.KeepAspectRatio,
                                QtCore.Qt.SmoothTransformation))
    layout.addWidget(qr, 0, QtCore.Qt.AlignHCenter)
    cap = QtWidgets.QLabel(caption)
    cap.setAlignment(QtCore.Qt.AlignCenter)
    cap.setStyleSheet("font-size: 11px; color: #6B7280;")
    layout.addWidget(cap)


def _open_url(url: str) -> None:
    if url:
        try:
            QtGui.QDesktopServices.openUrl(QtGui.QUrl(url))
        except Exception:
            pass


class _Bridge(QtCore.QObject):
    ready = QtCore.Signal(object)


class _CenteredDialog(QtWidgets.QDialog):
    """首次显示时把对话框居中到父窗口所在显示器的工作区。"""

    def showEvent(self, event):
        super().showEvent(event)
        if not getattr(self, "_centered_once", False):
            self._centered_once = True
            parent = self.parentWidget()
            center_on_screen(self, parent)
            QtCore.QTimer.singleShot(0, lambda: center_on_screen(self, parent))


class StartupNoticeController(QtCore.QObject):
    """启动检查 + 手动检查控制器（线程安全，所有 UI 回调在主线程）。"""

    def __init__(self, cfg: NoticeConfig, parent: Optional[QtCore.QObject] = None):
        super().__init__(parent)
        self.cfg = cfg
        self.s = STRINGS.get(cfg.language, STRINGS["zh"])
        self.state_path = default_state_path(cfg.product_slug, cfg.state_dir)
        self._bridge = _Bridge(self)
        self._bridge.ready.connect(self._on_worker_done)
        self._manual_pending = False
        self._started = False

    # ---- 状态便捷读写 ----
    def state(self) -> dict:
        return load_state(self.state_path)

    def update_state(self, **kwargs) -> dict:
        st = self.state()
        st.update(kwargs)
        save_state(self.state_path, st)
        return st

    # ---- 启动自动检查 ----
    def schedule_startup_check(self, delay_ms: int = 1800, parent: Optional[QtWidgets.QWidget] = None) -> None:
        if self._started:
            return
        self._started = True
        QtCore.QTimer.singleShot(delay_ms, lambda: self._begin(parent=parent, manual=False))

    def _begin(self, parent=None, manual: bool = False) -> None:
        self._manual_pending = manual
        thread = threading.Thread(target=self._worker, args=(manual,), daemon=True)
        thread.start()

    def check_now(self, parent=None, on_status: Optional[Callable[[str], None]] = None) -> None:
        """手动检查更新：绕过 24h 缓存和跳过版本限制；有新版本时弹出提示窗口。"""
        self._manual_parent = parent
        self._manual_status = on_status
        self._manual_pending = True
        if on_status:
            try:
                on_status(self.s["checking"])
            except Exception:
                pass
        threading.Thread(target=self._worker, args=(True,), daemon=True).start()

    def _worker(self, manual: bool) -> None:
        try:
            st = self.state()
            now = time.time()
            sponsor_due = should_show_sponsor(st, now)
            update_enabled = st.get("update_check_enabled", True) is not False
            last_check = float(st.get("last_update_check_utc") or 0)

            need_fetch = manual or (update_enabled and (
                last_check == 0 or (now - last_check) >= CHECK_CACHE_SECONDS or now < last_check
            ))
            update: Optional[UpdateInfo] = None
            fetch_ok = True
            if need_fetch:
                fetch_ok, update = fetch_latest_release_ex(self.cfg.repo, self.cfg.current_version)
                if fetch_ok:
                    st["last_update_check_utc"] = now
                if update is not None:
                    skipped = str(st.get("skipped_version") or "")
                    same_version = (
                        str(st.get("last_update_notified_version") or "") == update.version
                        and (now - float(st.get("last_update_notified_utc") or 0)) < UPDATE_REPROMPT_SECONDS
                    )
                    if manual:
                        pass
                    elif (skipped and skipped.lower() == update.version.lower()) or same_version:
                        update = None
                    if update is not None:
                        st["last_update_notified_version"] = update.version
                        st["last_update_notified_utc"] = now
                save_state(self.state_path, st)
            elif update_enabled:
                # 缓存期内不重复请求 GitHub API
                fetch_ok = True

            update_due = bool(update is not None and (manual or update_enabled))
            show = update_due or sponsor_due
            payload = {
                "show": show,
                "update": update if update_due else None,
                "sponsor": bool(sponsor_due),
                "manual": manual,
                "fetch_ok": fetch_ok,
                "state": st,
            }
            self._bridge.ready.emit(payload)
        except Exception:
            self._bridge.ready.emit({
                "show": False, "update": None, "sponsor": False, "manual": manual,
                "fetch_ok": False, "state": self.state(),
            })

    def _on_worker_done(self, payload: dict) -> None:
        update = payload.get("update")
        sponsor = bool(payload.get("sponsor"))
        manual = bool(payload.get("manual"))
        parent = getattr(self, "_manual_parent", None)
        status_cb = getattr(self, "_manual_status", None)

        if manual and status_cb:
            try:
                if update is not None:
                    status_cb(self.s["found_new"].format(v=update.version))
                elif payload.get("fetch_ok"):
                    status_cb(self.s["up_to_date"].format(v=self.cfg.current_version))
                else:
                    status_cb(self.s["check_failed"])
            except Exception:
                pass

        if not payload.get("show"):
            return
        if sponsor:
            st = self.state()
            mark_sponsor_shown(st)
            save_state(self.state_path, st)
        self.show_dialog(update=update if payload.get("update") is not None else None,
                         sponsor=sponsor, parent=parent)

    # ---- 弹窗 ----
    def show_dialog(self, update: Optional[UpdateInfo], sponsor: bool,
                    parent: Optional[QtWidgets.QWidget] = None) -> None:
        dlg = StartupNoticeDialog(self.cfg, self, update=update, sponsor=sponsor, parent=parent)
        dlg.adjustSize()
        center_on_screen(dlg, parent)
        dlg.exec()
        st = self.state()
        if dlg.dont_show_again:
            st["sponsor_dont_show"] = True
        if dlg.skip_version_requested and update is not None:
            st["skipped_version"] = update.version
        save_state(self.state_path, st)


class StartupNoticeDialog(_CenteredDialog):
    """原生窗口 + 柔和配色的启动提示窗口：更新区（可选）+ 赞助区（可选）。"""

    def __init__(self, cfg: NoticeConfig, controller: Optional[StartupNoticeController] = None,
                 update: Optional[UpdateInfo] = None, sponsor: bool = True, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.update_info = update
        self.sponsor_visible = sponsor
        self.s = STRINGS.get(cfg.language, STRINGS["zh"])
        self.dont_show_again = False
        self.skip_version_requested = False
        self._notes_expanded = False

        self.setWindowTitle(self.s["window_title"].format(app=cfg.app_name))
        self.setWindowFlag(QtCore.Qt.WindowContextHelpButtonHint, False)
        self.setModal(False)
        self.setMinimumWidth(560)
        self._build_ui()

    def _build_ui(self) -> None:
        s = self.s
        cfg = self.cfg
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        # 顶部应用信息
        header = QtWidgets.QHBoxLayout()
        header.setSpacing(10)
        icon = QtWidgets.QLabel(cfg.app_name[:1].upper())
        icon.setFixedSize(36, 36)
        icon.setAlignment(QtCore.Qt.AlignCenter)
        icon.setStyleSheet(
            "background: #F59E0B; color: #FFFFFF; border-radius: 8px;"
            "font-size: 17px; font-weight: 700;"
        )
        header.addWidget(icon)
        title_col = QtWidgets.QVBoxLayout()
        title_col.setSpacing(1)
        title_row = QtWidgets.QHBoxLayout()
        title_row.setSpacing(8)
        name = QtWidgets.QLabel(cfg.app_name)
        name.setStyleSheet("font-size: 16px; font-weight: 700; color: #1F2937;")
        ver = QtWidgets.QLabel("v" + cfg.current_version)
        ver.setStyleSheet("font-size: 11px; color: #6B7280;")
        title_row.addWidget(name, 0, QtCore.Qt.AlignVCenter)
        title_row.addWidget(ver, 0, QtCore.Qt.AlignVCenter)
        title_row.addStretch(1)
        title_col.addLayout(title_row)
        if cfg.subtitle:
            sub = QtWidgets.QLabel(cfg.subtitle)
            sub.setStyleSheet("font-size: 12px; color: #6B7280;")
            title_col.addWidget(sub)
        header.addLayout(title_col, 1)
        root.addLayout(header)

        if self.update_info is not None:
            root.addWidget(self._build_update_card(self.update_info))
        if self.sponsor_visible:
            root.addWidget(self._build_sponsor_block())

        footer = QtWidgets.QHBoxLayout()
        footer.setSpacing(10)
        if self.sponsor_visible:
            self.chk = QtWidgets.QCheckBox(s["dont_show"])
            self.chk.setCursor(QtCore.Qt.PointingHandCursor)
            self.chk.setStyleSheet(_checkbox_css())
            self.chk.toggled.connect(lambda v: setattr(self, "dont_show_again", bool(v)))
            footer.addWidget(self.chk)
        footer.addStretch(1)
        later = QtWidgets.QPushButton(s["later"])
        later.setCursor(QtCore.Qt.PointingHandCursor)
        later.setMinimumWidth(72)
        later.setStyleSheet(_secondary_css())
        later.clicked.connect(self.reject)
        footer.addWidget(later)
        root.addLayout(footer)

    def _build_update_card(self, update: UpdateInfo) -> QtWidgets.QFrame:
        s = self.s
        card = QtWidgets.QFrame()
        card.setObjectName("updateCard")
        card.setStyleSheet(
            "#updateCard { background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 8px; }"
        )
        lay = QtWidgets.QVBoxLayout(card)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)

        top = QtWidgets.QHBoxLayout()
        top.setSpacing(8)
        title = QtWidgets.QLabel(s["update_title"])
        title.setStyleSheet("font-size: 13px; font-weight: 600; color: #1F2937;")
        chip = QtWidgets.QLabel("v" + update.version.lstrip("vV"))
        chip.setStyleSheet(
            "background: #EFF6FF; color: #2563EB; border-radius: 8px;"
            "padding: 1px 7px; font-size: 11px; font-weight: 600;"
        )
        top.addWidget(title, 0, QtCore.Qt.AlignVCenter)
        top.addWidget(chip, 0, QtCore.Qt.AlignVCenter)
        top.addStretch(1)
        if update.released_at:
            date = QtWidgets.QLabel(update.released_at)
            date.setStyleSheet("font-size: 11px; color: #6B7280;")
            top.addWidget(date, 0, QtCore.Qt.AlignVCenter)
        lay.addLayout(top)

        notes = update.notes or []
        if notes:
            self._preview_label = QtWidgets.QLabel("\n".join("• " + n for n in notes[:3]))
            self._preview_label.setWordWrap(True)
            self._preview_label.setStyleSheet(
                "font-size: 12px; color: #374151; line-height: 150%; background: transparent;"
            )
            lay.addWidget(self._preview_label)

            self._notes_scroll = QtWidgets.QScrollArea()
            self._notes_scroll.setWidgetResizable(True)
            self._notes_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
            self._notes_scroll.setFixedHeight(176)
            self._notes_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
            self._notes_scroll.setStyleSheet(
                "QScrollArea { background: transparent; border: none; }"
                "QScrollArea > QWidget > QWidget { background: transparent; }"
                "QScrollBar:vertical { background: transparent; width: 6px; margin: 0; }"
                "QScrollBar::handle:vertical { background: #CBD5E1; border-radius: 3px; min-height: 24px; }"
                "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
                "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
            )
            container = QtWidgets.QWidget()
            container.setStyleSheet("background: transparent;")
            cl = QtWidgets.QVBoxLayout(container)
            cl.setContentsMargins(0, 0, 8, 0)
            cl.setSpacing(0)
            self._notes_label = QtWidgets.QLabel("\n".join("• " + n for n in notes))
            self._notes_label.setWordWrap(True)
            self._notes_label.setAlignment(QtCore.Qt.AlignTop)
            self._notes_label.setStyleSheet(
                "font-size: 12px; color: #374151; line-height: 155%; background: transparent;"
            )
            cl.addWidget(self._notes_label)
            cl.addStretch(1)
            self._notes_scroll.setWidget(container)
            self._notes_scroll.setVisible(False)
            lay.addWidget(self._notes_scroll)

            self._expand_btn = QtWidgets.QPushButton(s["expand_notes"].format(n=len(notes)))
            self._expand_btn.setCursor(QtCore.Qt.PointingHandCursor)
            self._expand_btn.setStyleSheet(_link_css("#2563EB"))
            self._expand_btn.clicked.connect(lambda: self.set_notes_expanded(not self._notes_expanded))
            if len(notes) > 3:
                lay.addWidget(self._expand_btn, 0, QtCore.Qt.AlignLeft)
            else:
                self._expand_btn.setVisible(False)

        actions = QtWidgets.QHBoxLayout()
        actions.setSpacing(12)
        view = QtWidgets.QPushButton(s["view_notes"])
        view.setCursor(QtCore.Qt.PointingHandCursor)
        view.setStyleSheet(_link_css("#2563EB"))
        view.clicked.connect(lambda: _open_url(update.notes_url or update.download_url))
        actions.addWidget(view)
        skip = QtWidgets.QPushButton(s["skip_version"])
        skip.setCursor(QtCore.Qt.PointingHandCursor)
        skip.setStyleSheet(_link_css("#9CA3AF"))
        skip.clicked.connect(self._on_skip)
        actions.addWidget(skip)
        actions.addStretch(1)
        download = QtWidgets.QPushButton(s["download"])
        download.setCursor(QtCore.Qt.PointingHandCursor)
        download.setStyleSheet(
            "QPushButton { background: #3B82F6; color: #FFFFFF; border: none;"
            " border-radius: 6px; padding: 6px 14px; font-size: 12px; font-weight: 600; }"
            "QPushButton:hover { background: #2563EB; }"
        )
        download.clicked.connect(lambda: _open_url(update.download_url or update.notes_url))
        actions.addWidget(download)
        lay.addLayout(actions)
        return card

    def set_notes_expanded(self, expanded: bool) -> None:
        self._notes_expanded = bool(expanded)
        self._preview_label.setVisible(not self._notes_expanded)
        self._notes_scroll.setVisible(self._notes_expanded)
        n = len(self.update_info.notes) if self.update_info else 0
        self._expand_btn.setText(
            self.s["collapse_notes"] if self._notes_expanded else self.s["expand_notes"].format(n=n)
        )
        self.adjustSize()
        center_on_screen(self, self.parentWidget())

    def _on_skip(self) -> None:
        self.skip_version_requested = True
        self.reject()

    def _build_sponsor_block(self) -> QtWidgets.QFrame:
        s = self.s
        cfg = self.cfg
        box = QtWidgets.QFrame()
        box.setObjectName("sponsorBox")
        box.setStyleSheet(
            "#sponsorBox { background: #FDF8F8; border: 1px solid #F3E8EA; border-radius: 8px; }"
        )
        lay = QtWidgets.QVBoxLayout(box)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        head = QtWidgets.QLabel(s["sponsor_head"])
        head.setStyleSheet("font-size: 13px; font-weight: 600; color: #1F2937;")
        lay.addWidget(head)
        body = QtWidgets.QLabel(s["sponsor_body"])
        body.setWordWrap(True)
        body.setStyleSheet("font-size: 12px; color: #6B7280; line-height: 150%;")
        lay.addWidget(body)

        row = QtWidgets.QHBoxLayout()
        row.setSpacing(14)
        qr_col = QtWidgets.QVBoxLayout()
        qr_col.setSpacing(4)
        _add_qr_widget(qr_col, cfg, s["alipay_caption"])
        row.addLayout(qr_col)

        right = QtWidgets.QVBoxLayout()
        right.setSpacing(5)
        right.addStretch(1)
        sponsor = QtWidgets.QPushButton(s["sponsor_button"])
        sponsor.setCursor(QtCore.Qt.PointingHandCursor)
        sponsor.setFixedHeight(36)
        sponsor.setStyleSheet(_soft_rose_css(36))
        sponsor.clicked.connect(lambda: _open_url(cfg.sponsor_url))
        right.addWidget(sponsor)
        note = QtWidgets.QLabel(s["afdian_note"])
        note.setStyleSheet("font-size: 11px; color: #9CA3AF;")
        right.addWidget(note)
        right.addStretch(1)
        row.addLayout(right, 1)
        lay.addLayout(row)

        alt_links = []
        if cfg.baidu_url:
            alt_links.append(
                "<a style='color:#4B5563;' href='%s'>%s</a>" % (cfg.baidu_url, s["alt_baidu"])
            )
        if cfg.gitee_url:
            alt_links.append(
                "<a style='color:#4B5563;' href='%s'>%s</a>" % (cfg.gitee_url, s["alt_gitee"])
            )
        alt = QtWidgets.QLabel(s["alt_prefix"] + " ｜ ".join(alt_links))
        alt.setTextFormat(QtCore.Qt.RichText)
        alt.setOpenExternalLinks(True)
        alt.setStyleSheet("font-size: 11px; color: #9CA3AF;")
        lay.addWidget(alt)
        return box


def create_about_dialog(cfg: NoticeConfig, controller: Optional[StartupNoticeController] = None,
                        parent=None) -> QtWidgets.QDialog:
    """通用「关于」对话框：版本信息 / 链接 / 下载渠道 / 启动提示设置 / 赞助。"""
    s = STRINGS.get(cfg.language, STRINGS["zh"])
    zh = cfg.language != "en"
    ctrl = controller or StartupNoticeController(cfg)

    dlg = _CenteredDialog(parent)
    dlg.setWindowTitle(s["about_title"].format(app=cfg.app_name))
    dlg.setWindowFlag(QtCore.Qt.WindowContextHelpButtonHint, False)
    dlg.setModal(True)
    dlg.setMinimumWidth(560)

    root = QtWidgets.QVBoxLayout(dlg)
    root.setContentsMargins(20, 16, 20, 16)
    root.setSpacing(10)

    def link_html(url: str, text: str) -> str:
        return "<a style='color:#2563EB; text-decoration:none;' href='%s'>%s</a>" % (url, text)

    def separator() -> QtWidgets.QFrame:
        line = QtWidgets.QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet("background: #E5E7EB; border: none;")
        return line

    # 顶部
    header = QtWidgets.QHBoxLayout()
    header.setSpacing(12)
    icon = QtWidgets.QLabel(cfg.app_name[:1].upper())
    icon.setFixedSize(48, 48)
    icon.setAlignment(QtCore.Qt.AlignCenter)
    icon.setStyleSheet(
        "background: #F59E0B; color: #FFFFFF; border-radius: 10px;"
        "font-size: 22px; font-weight: 700;"
    )
    header.addWidget(icon)
    col = QtWidgets.QVBoxLayout()
    col.setSpacing(2)
    row = QtWidgets.QHBoxLayout()
    row.setSpacing(8)
    name = QtWidgets.QLabel(cfg.app_name)
    name.setStyleSheet("font-size: 18px; font-weight: 700; color: #1F2937;")
    ver = QtWidgets.QLabel("v" + cfg.current_version)
    ver.setStyleSheet("font-size: 11px; color: #6B7280;")
    row.addWidget(name, 0, QtCore.Qt.AlignVCenter)
    row.addWidget(ver, 0, QtCore.Qt.AlignVCenter)
    row.addStretch(1)
    col.addLayout(row)
    if cfg.subtitle:
        sub = QtWidgets.QLabel(cfg.subtitle)
        sub.setStyleSheet("font-size: 12px; color: #6B7280;")
        col.addWidget(sub)
    header.addLayout(col, 1)
    root.addLayout(header)

    if cfg.description:
        desc = QtWidgets.QLabel(cfg.description)
        desc.setWordWrap(True)
        desc.setStyleSheet("font-size: 12px; color: #4B5563; line-height: 150%;")
        root.addWidget(desc)
    root.addWidget(separator())

    # 项目信息
    grid = QtWidgets.QGridLayout()
    grid.setHorizontalSpacing(12)
    grid.setVerticalSpacing(6)
    grid.setColumnMinimumWidth(0, 84)
    grid.setColumnStretch(0, 0)
    grid.setColumnStretch(1, 1)

    def add_row(r: int, label: str, value_html: str) -> None:
        lb = QtWidgets.QLabel(label)
        lb.setStyleSheet("font-size: 12px; color: #6B7280;")
        lb.setAlignment(QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft)
        val = QtWidgets.QLabel(value_html)
        val.setTextFormat(QtCore.Qt.RichText)
        val.setOpenExternalLinks(True)
        val.setWordWrap(True)
        val.setStyleSheet("font-size: 12px; color: #374151;")
        grid.addWidget(lb, r, 0)
        grid.addWidget(val, r, 1)

    github_url = "https://github.com/" + cfg.repo
    releases_url = github_url + "/releases"
    add_row(0, s["homepage"], link_html(github_url, github_url.replace("https://", "")))
    if cfg.gitee_url:
        add_row(1, s["gitee"], link_html(cfg.gitee_url, cfg.gitee_url.replace("https://", "")))
    add_row(2, s["license"], link_html(cfg.license_url, cfg.license_name))
    add_row(3, s["feedback"], link_html("mailto:" + cfg.email, cfg.email))
    dl_html = link_html(releases_url, "GitHub Releases")
    if cfg.baidu_url:
        dl_html += " ｜ " + link_html(cfg.baidu_url, s["alt_baidu"])
    add_row(4, s["downloads"], dl_html)
    root.addLayout(grid)
    root.addWidget(separator())

    # 启动提示与更新设置
    pref_head = QtWidgets.QLabel(s["pref_head"])
    pref_head.setStyleSheet("font-size: 13px; font-weight: 600; color: #1F2937;")
    root.addWidget(pref_head)

    st = ctrl.state()
    chk_update = QtWidgets.QCheckBox(s["pref_update"])
    chk_update.setChecked(st.get("update_check_enabled", True) is not False)
    chk_update.setCursor(QtCore.Qt.PointingHandCursor)
    chk_update.setStyleSheet(_checkbox_css())
    root.addWidget(chk_update)

    chk_sponsor = QtWidgets.QCheckBox(s["pref_sponsor"])
    chk_sponsor.setChecked(not bool(st.get("sponsor_dont_show")))
    chk_sponsor.setCursor(QtCore.Qt.PointingHandCursor)
    chk_sponsor.setStyleSheet(_checkbox_css())
    root.addWidget(chk_sponsor)

    def on_update_toggled(checked: bool) -> None:
        ctrl.update_state(update_check_enabled=bool(checked),
                          last_update_check_utc=0 if checked else ctrl.state().get("last_update_check_utc", 0))

    def on_sponsor_toggled(checked: bool) -> None:
        st2 = ctrl.state()
        st2["sponsor_dont_show"] = not bool(checked)
        if checked:
            st2["last_sponsor_shown_utc"] = 0
        save_state(ctrl.state_path, st2)

    chk_update.toggled.connect(on_update_toggled)
    chk_sponsor.toggled.connect(on_sponsor_toggled)

    pref_row = QtWidgets.QHBoxLayout()
    pref_row.setSpacing(10)
    check_btn = QtWidgets.QPushButton(s["check_now"])
    check_btn.setCursor(QtCore.Qt.PointingHandCursor)
    check_btn.setStyleSheet(_soft_primary_css())
    pref_row.addWidget(check_btn)

    last_check = float(st.get("last_update_check_utc") or 0)
    status_text = (s["never_check"] if not last_check
                   else s["last_check"].format(t=time.strftime("%Y-%m-%d %H:%M", time.localtime(last_check))))
    check_status = QtWidgets.QLabel(status_text)
    check_status.setStyleSheet("font-size: 11px; color: #6B7280;")
    pref_row.addWidget(check_status)
    pref_row.addStretch(1)
    root.addLayout(pref_row)

    def do_check_now() -> None:
        check_btn.setEnabled(False)
        controller_ref = ctrl

        def restore():
            try:
                check_btn.setEnabled(True)
            except Exception:
                pass

        controller_ref.check_now(parent=dlg, on_status=lambda msg: check_status.setText(msg))

    check_btn.clicked.connect(do_check_now)

    pref_hint = QtWidgets.QLabel(s["pref_hint"])
    pref_hint.setWordWrap(True)
    pref_hint.setStyleSheet("font-size: 11px; color: #9CA3AF;")
    root.addWidget(pref_hint)
    root.addWidget(separator())

    # 赞助支持
    sponsor_head = QtWidgets.QLabel(s["sponsor_title"])
    sponsor_head.setStyleSheet("font-size: 13px; font-weight: 600; color: #1F2937;")
    root.addWidget(sponsor_head)
    sponsor_body = QtWidgets.QLabel(s["sponsor_line"])
    sponsor_body.setWordWrap(True)
    sponsor_body.setStyleSheet("font-size: 12px; color: #6B7280;")
    root.addWidget(sponsor_body)

    srow = QtWidgets.QHBoxLayout()
    srow.setSpacing(14)
    qr_col = QtWidgets.QVBoxLayout()
    qr_col.setSpacing(4)
    _add_qr_widget(qr_col, cfg, s["alipay_caption"])
    srow.addLayout(qr_col)

    right = QtWidgets.QVBoxLayout()
    right.setSpacing(6)
    right.addStretch(1)
    btn = QtWidgets.QPushButton(s["sponsor_button"])
    btn.setCursor(QtCore.Qt.PointingHandCursor)
    btn.setFixedHeight(36)
    btn.setStyleSheet(_soft_rose_css(36))
    btn.clicked.connect(lambda: _open_url(cfg.sponsor_url))
    right.addWidget(btn)
    creator = QtWidgets.QLabel(link_html(cfg.creator_url, s["creator"]))
    creator.setTextFormat(QtCore.Qt.RichText)
    creator.setOpenExternalLinks(True)
    creator.setStyleSheet("font-size: 11px;")
    right.addWidget(creator)
    right.addStretch(1)
    srow.addLayout(right, 1)
    root.addLayout(srow)

    # 底部
    footer = QtWidgets.QHBoxLayout()
    copy = QtWidgets.QLabel("© 2026 %s · %s" % (cfg.author, cfg.email))
    copy.setStyleSheet("font-size: 11px; color: #9CA3AF;")
    footer.addWidget(copy)
    footer.addStretch(1)
    close = QtWidgets.QPushButton(s["close"])
    close.setCursor(QtCore.Qt.PointingHandCursor)
    close.setMinimumWidth(72)
    close.setStyleSheet(_secondary_css())
    close.clicked.connect(dlg.accept)
    footer.addWidget(close)
    root.addLayout(footer)

    dlg.adjustSize()
    center_on_screen(dlg, parent)
    return dlg


def show_about_dialog(cfg: NoticeConfig, controller: Optional[StartupNoticeController] = None,
                      parent=None) -> None:
    dlg = create_about_dialog(cfg, controller=controller, parent=parent)
    dlg.exec()
