import json
import math
import os
import sys
import threading
from pathlib import Path

from PyQt6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QProgressBar,
    QFileDialog,
    QMessageBox,
    QComboBox,
    QSpinBox,
    QFrame,
    QSizePolicy,
)
from PyQt6.QtCore import QObject, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QFont

from src.chksz_api import ChKSzClient, download_cover
from src.credentials import load_api_key, save_api_key
from src.downloader import DownloadTask, DownloadStatus, DownloadWorker
from src.metadata import embed_metadata, extract_lyrics
from src.progress_db import ProgressDB
from src.qq_music_api import QQMusicPlaylistClient


APP_NAME = "CDown"
APP_VERSION = "1.1.0"
SETTINGS_FILE = str(Path(__file__).parent / "data" / "settings.json")
MAX_RESOLVE_WORKERS = 4

PLATFORM_QUALITIES = {
    "netease": ["jymaster", "hires", "lossless", "exhigh", "standard"],
    "qq": ["master", "hires", "flac", "320k", "128k"],
}
QUALITY_LABELS = {
    "netease": {
        "jymaster": "jymaster (超清母带)",
        "hires": "hires (Hi-Res)",
        "lossless": "lossless (无损)",
        "exhigh": "exhigh (极高)",
        "standard": "standard (标准)",
    },
    "qq": {
        "master": "master (Master)",
        "hires": "hires (Hi-Res)",
        "flac": "flac (无损)",
        "320k": "320k",
        "128k": "128k",
    },
}


def _audio_extension(response: dict, requested_level: str) -> str:
    """Return a safe extension from an API format, with quality fallback."""
    allowed = {"mp3", "flac", "m4a", "mp4", "ogg"}
    response_format = str(response.get("format") or "").strip().lower().lstrip(".")
    if response_format in allowed:
        return f".{response_format}"
    lossless_levels = {
        "flac",
        "hires",
        "master",
        "lossless",
        "jymaster",
        "jyeffect",
        "sky",
    }
    return ".flac" if requested_level in lossless_levels else ".mp3"


def _safe_int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _format_speed(speed_bps: float) -> str:
    if speed_bps <= 0:
        return "连接中"
    if speed_bps < 1024:
        return f"{speed_bps:.0f} B/s"
    if speed_bps < 1024 * 1024:
        return f"{speed_bps / 1024:.1f} KB/s"
    return f"{speed_bps / (1024 * 1024):.1f} MB/s"


def load_settings() -> dict:
    defaults = {
        "save_path": str(Path.home() / "Music" / "CDown"),
        "level": "jymaster (超清母带)",
        "threads": 5,
        "last_playlist": "",
        "platform": "netease",
        "window_width": 1100,
        "window_height": 750,
    }
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
                defaults.update(saved)
        except Exception:
            pass
    return defaults


def save_settings(**kwargs):
    current = load_settings()
    current.update(kwargs)
    try:
        os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(current, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


class PlaylistWorker(QThread):
    succeeded = pyqtSignal(list)
    failed = pyqtSignal(str)

    def __init__(self, client: ChKSzClient, playlist_id: str, parent=None):
        super().__init__(parent)
        self.client = client
        self.playlist_id = playlist_id

    def run(self):
        try:
            response = self.client.get_playlist(self.playlist_id)
            data = response.get("data", response)
            if not isinstance(data, dict) or not isinstance(data.get("tracks"), list):
                raise ValueError("歌单响应缺少 tracks 列表")
            self.succeeded.emit(
                [
                    {
                        "playlist_name": data.get("name", "Unknown"),
                        "creator": data.get("creator", {}).get(
                            "nickname", "Unknown"
                        ),
                        "cover_url": data.get("coverImgUrl", ""),
                        "tracks": data["tracks"],
                    }
                ]
            )
        except Exception as e:
            self.failed.emit(str(e))


class QQPlaylistWorker(QThread):
    succeeded = pyqtSignal(list)
    failed = pyqtSignal(str)

    def __init__(self, client: QQMusicPlaylistClient, playlist_id: str, parent=None):
        super().__init__(parent)
        self.client = client
        self.playlist_id = playlist_id

    def run(self):
        try:
            data = self.client.get_playlist(self.playlist_id)
            if not isinstance(data, dict) or not isinstance(data.get("tracks"), list):
                raise ValueError("QQ 歌单响应缺少 tracks 列表")
            self.succeeded.emit([data])
        except Exception as error:
            self.failed.emit(str(error))


class MusicInfoWorker(QThread):
    succeeded = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(
        self,
        client: ChKSzClient,
        song_id: str,
        level: str,
        parent=None,
        platform: str = "netease",
        source_id: str = "",
    ):
        # 兼容旧代码把 parent 作为第四个参数，以及新代码传入平台名。
        if isinstance(parent, str) and parent in {"netease", "qq"}:
            if platform == "netease":
                platform = parent
            parent = None
        super().__init__(parent)
        self.client = client
        self.song_id = song_id
        self.level = level
        self.platform = platform
        self.source_id = source_id

    def run(self):
        try:
            if self.platform == "qq":
                mid = self.source_id or self.song_id.removeprefix("qq:")
                response = self.client.get_qq_music(mid, self.level)
            else:
                response = self.client.get_music_info(self.song_id, self.level)
            nested_data = response.get("data")
            if isinstance(nested_data, dict):
                # 保留顶层字段，兼容 QQ 接口把 url/lrc 放在 data 外的响应。
                data = {
                    key: value
                    for key, value in response.items()
                    if key != "data"
                }
                data.update(nested_data)
            else:
                data = response
            if not isinstance(data, dict):
                raise ValueError("音乐信息响应格式无效")
            self.succeeded.emit(data)
        except Exception as e:
            self.failed.emit(str(e))


class SearchWorker(QThread):
    succeeded = pyqtSignal(list)
    failed = pyqtSignal(str)

    def __init__(
        self,
        client: ChKSzClient,
        keyword: str,
        parent=None,
        platform: str = "netease",
    ):
        if isinstance(parent, str) and parent in {"netease", "qq"}:
            if platform == "netease":
                platform = parent
            parent = None
        super().__init__(parent)
        self.client = client
        self.keyword = keyword
        self.platform = platform

    def run(self):
        try:
            if self.platform == "qq":
                response = self.client.search_qq_songs(self.keyword, limit=30)
                data = response.get("data", response)
                songs = data.get("list") if isinstance(data, dict) else None
                if not isinstance(songs, list):
                    raise ValueError("QQ 搜索响应缺少 list 列表")
                tracks = self._normalize_qq_tracks(songs)
                platform_name = "QQ 音乐"
            else:
                response = self.client.search_songs(
                    self.keyword, limit=30, offset=0
                )
                data = response.get("data", response)
                songs = data.get("songs") if isinstance(data, dict) else None
                if not isinstance(songs, list):
                    raise ValueError("网易云搜索响应缺少 songs 列表")
                tracks = self._normalize_netease_tracks(songs)
                platform_name = "网易云音乐"

            self.succeeded.emit(
                [
                    {
                        "playlist_name": f"{platform_name}搜索：{self.keyword}",
                        "creator": "ChKSz API",
                        "cover_url": "",
                        "tracks": tracks,
                        "platform": self.platform,
                    }
                ]
            )
        except Exception as error:
            self.failed.emit(str(error))

    @staticmethod
    def _normalize_netease_tracks(songs: list) -> list:
        tracks = []
        for song in songs:
            if not isinstance(song, dict):
                continue
            song_id = str(song.get("id") or "").strip()
            if not song_id:
                continue
            artists = song.get("ar") or song.get("artists") or []
            if isinstance(artists, str):
                artists = [{"name": artists}]
            elif isinstance(artists, dict):
                artists = [artists]
            artists = [
                {"name": str(a.get("name") or a.get("artist") or "")}
                for a in artists
                if isinstance(a, dict)
            ] or [{"name": ""}]
            album = song.get("al") or {}
            if isinstance(album, str):
                album = {"name": album}
            tracks.append(
                {
                    "id": song_id,
                    "source_id": song_id,
                    "platform": "netease",
                    "name": str(song.get("name") or ""),
                    "ar": artists,
                    "al": {
                        "name": str(
                            album.get("name") or song.get("album") or ""
                        ),
                        "picUrl": str(
                            album.get("picUrl") or song.get("picUrl") or ""
                        ),
                    },
                    "duration": _safe_int(song.get("duration")),
                }
            )
        return tracks

    @staticmethod
    def _normalize_qq_tracks(songs: list) -> list:
        tracks = []
        for song in songs:
            if not isinstance(song, dict):
                continue
            mid = str(song.get("mid") or "").strip()
            if not mid:
                continue
            tracks.append(
                {
                    "id": f"qq:{mid}",
                    "source_id": mid,
                    "platform": "qq",
                    "name": str(song.get("name") or ""),
                    "ar": [{"name": str(song.get("singer") or "")}],
                    "al": {
                        "name": str(song.get("album") or ""),
                        "picUrl": str(song.get("cover") or ""),
                    },
                    "duration": 0,
                }
            )
        return tracks


class LyricWorker(QThread):
    succeeded = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, client: ChKSzClient, song_id: str, parent=None):
        super().__init__(parent)
        self.client = client
        self.song_id = song_id

    def run(self):
        try:
            response = self.client.get_lyric(self.song_id)
            data = response.get("data", response)
            self.succeeded.emit(data if isinstance(data, dict) else {})
        except Exception as error:
            self.failed.emit(str(error))
            self.succeeded.emit({})


class DownloadEventBridge(QObject):
    progress = pyqtSignal(object)
    completed = pyqtSignal(object)


class DownloadManager:
    def __init__(self, max_threads: int = 5):
        self.max_threads = max_threads
        self.workers = {}
        self.lock = threading.Lock()
        self.semaphore = threading.Semaphore(max_threads)

    def add_task(self, task: DownloadTask, on_progress, on_complete):
        worker = DownloadWorker(task, on_progress, on_complete)
        with self.lock:
            self.workers[task.song_id] = worker
        thread = threading.Thread(target=self._run_worker, args=(worker,), daemon=True)
        thread.start()

    def _run_worker(self, worker: DownloadWorker):
        self.semaphore.acquire()
        try:
            worker.run()
        finally:
            with self.lock:
                self.workers.pop(worker.task.song_id, None)
            self.semaphore.release()

    def pause_task(self, song_id: str):
        with self.lock:
            worker = self.workers.get(song_id)
            if worker:
                worker.pause()

    def resume_task(self, song_id: str):
        with self.lock:
            worker = self.workers.get(song_id)
            if worker:
                worker.resume()

    def cancel_task(self, song_id: str):
        with self.lock:
            worker = self.workers.get(song_id)
            if worker:
                worker.stop()

    def has_task(self, song_id: str) -> bool:
        with self.lock:
            return song_id in self.workers


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = load_settings()
        self.api_key = load_api_key()
        self.api_client = self._create_api_client(self.api_key)
        os.makedirs(str(Path(__file__).parent / "data"), exist_ok=True)
        self.db = ProgressDB(str(Path(__file__).parent / "data" / "cdown_progress.db"))
        self.download_manager = DownloadManager(max_threads=self.settings["threads"])
        self.tasks = {}
        self.task_rows = {}
        self.task_action_states = {}
        self.last_saved_progress = {}
        self.resolve_workers = {}
        self.resolve_queue = []
        self.lyric_workers = {}
        self.download_events = DownloadEventBridge(self)
        self.download_events.progress.connect(self._on_progress)
        self.download_events.completed.connect(self._on_complete)

        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION} - 3D Elements Edition")
        self.setMinimumSize(1000, 700)
        self.resize(
            self.settings.get("window_width", 1100),
            self.settings.get("window_height", 750),
        )
        self.setStyleSheet(self._get_stylesheet())
        self._setup_ui()
        self._apply_settings()

    def closeEvent(self, event):
        save_settings(
            save_path=self._get_save_path(),
            level=self.level_combo.currentText(),
            threads=self.thread_spin.value(),
            last_playlist=self.playlist_input.text().strip(),
            platform=self.platform_combo.currentData() or "netease",
            window_width=self.width(),
            window_height=self.height(),
        )
        super().closeEvent(event)

    def _get_stylesheet(self):
        """
        3D Elements 核心样式表
        特点：深色暗环境、高对比度渐变、反光边缘(玻璃切割感)、体积投影
        """
        return """
            QMainWindow {
                /* 深邃的太空灰/科技黑背景 */
                background-color: #0B0E14;
            }
            QWidget {
                font-family: 'Segoe UI', 'Microsoft YaHei', sans-serif;
                font-size: 13px;
                color: #A0ABC0;
            }
            QLabel {
                background: transparent;
                font-weight: bold;
                color: #C5D2E8;
            }
            QLabel.title {
                font-size: 22px;
                font-weight: 900;
                /* 科技感强烈的青色渐变文字效果替代 (QSS仅支持纯色，用极亮色) */
                color: #00F0FF;
                margin-bottom: 0px;
                letter-spacing: 0px;
            }
            QLabel.status {
                color: #6C7A9C;
                font-size: 12px;
            }
            QLabel.progress-text {
                color: #00F0FF;
                font-size: 14px;
                font-weight: 900;
            }

            /* ==== 玻璃态卡片容器 (立体切边效果) ==== */
            QFrame#card {
                /* 半透明的深蓝灰色底，模拟亚克力面板 */
                background-color: rgba(22, 28, 45, 0.85);
                border-radius: 8px;
                /* 核心：用不均等亮度的边框模拟玻璃折射与厚度 (左上亮，右下暗) */
                border-top: 1px solid rgba(0, 240, 255, 0.3);
                border-left: 1px solid rgba(0, 240, 255, 0.15);
                border-bottom: 1px solid rgba(0, 0, 0, 0.8);
                border-right: 1px solid rgba(0, 0, 0, 0.6);
            }

            /* ==== 输入框 (内嵌刻槽质感) ==== */
            QLineEdit {
                background-color: #0F131D;
                border-radius: 4px;
                padding: 5px 9px;
                color: #E2E8F0;
                /* 模拟凹陷：左上暗阴影，右下微弱反光 */
                border-top: 2px solid #05070A;
                border-left: 2px solid #05070A;
                border-bottom: 1px solid rgba(255, 255, 255, 0.1);
                border-right: 1px solid rgba(255, 255, 255, 0.05);
                selection-background-color: #00F0FF;
                selection-color: #0B0E14;
            }
            QLineEdit:focus {
                background-color: #151A28;
                border-bottom: 1px solid #00F0FF; /* 聚焦时光束高亮底部 */
            }

            /* ==== 基础按钮 (实体机械微动开关) ==== */
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #232B42, stop:1 #171D2D);
                border-radius: 4px;
                padding: 5px 12px;
                color: #E2E8F0;
                font-weight: bold;
                /* 模拟3D键帽凸起 */
                border-top: 1px solid rgba(255, 255, 255, 0.2);
                border-left: 1px solid rgba(255, 255, 255, 0.1);
                border-bottom: 2px solid rgba(0, 0, 0, 0.8);
                border-right: 1px solid rgba(0, 0, 0, 0.5);
            }
            QPushButton:hover {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #2D3754, stop:1 #1E263B);
                color: #FFFFFF;
            }
            QPushButton:pressed {
                /* 按下时：底色变暗，边框高光移到内部，产生下沉感 */
                background-color: #0F131D;
                border-top: 2px solid #05070A;
                border-left: 2px solid #05070A;
                border-bottom: 1px solid rgba(255, 255, 255, 0.1);
                border-right: 1px solid rgba(255, 255, 255, 0.05);
                padding-top: 6px;
                padding-left: 13px; /* 文字向右下偏移 */
            }
            QPushButton:disabled {
                background-color: #121620;
                color: #3E4C66;
                border: 1px solid #0B0E14;
            }

            /* ==== 核心主按钮 (科幻青蓝渐变发光体) ==== */
            QPushButton#primary {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #00E1FF, stop:1 #0055FF);
                color: #FFFFFF;
                border-top: 1px solid rgba(255, 255, 255, 0.6);
                border-left: 1px solid rgba(255, 255, 255, 0.4);
                border-bottom: 2px solid #002266;
                border-right: 1px solid #003399;
            }
            QPushButton#primary:hover {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #33E9FF, stop:1 #1A6BFF);
            }
            QPushButton#primary:pressed {
                background: #0044CC;
                border-top: 2px solid #001A4D;
                border-left: 2px solid #001A4D;
                border-bottom: 1px solid rgba(0, 225, 255, 0.5);
                border-right: 1px solid rgba(0, 225, 255, 0.3);
            }

            /* ==== 危险操作 (警告深红/紫渐变) ==== */
            QPushButton#danger {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #FF3366, stop:1 #990033);
                color: #FFFFFF;
                border-top: 1px solid rgba(255, 255, 255, 0.5);
                border-bottom: 2px solid #4D001A;
            }
            QPushButton#danger:hover { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #FF668C, stop:1 #B3003B); }
            QPushButton#danger:pressed { background: #80002B; border-top: 2px solid #330011; border-bottom: 1px solid rgba(255, 51, 102, 0.5); }

            /* ==== 成功状态 (生化绿渐变) ==== */
            QPushButton#success {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #00FF88, stop:1 #009944);
                color: #FFFFFF;
                border-top: 1px solid rgba(255, 255, 255, 0.6);
                border-bottom: 2px solid #003317;
            }
            QPushButton#success:hover { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #33FF99, stop:1 #00B355); }
            QPushButton#success:pressed { background: #008039; border-top: 2px solid #003317; border-bottom: 1px solid rgba(0, 255, 136, 0.5); }

            /* ==== 下拉框与步进器 (高科风控面板) ==== */
            QComboBox, QSpinBox {
                background-color: #0F131D;
                border-radius: 4px;
                padding: 5px 8px;
                color: #E2E8F0;
                border-top: 2px solid #05070A;
                border-left: 2px solid #05070A;
                border-bottom: 1px solid rgba(255, 255, 255, 0.1);
                border-right: 1px solid rgba(255, 255, 255, 0.05);
            }
            QComboBox::drop-down {
                border: none;
                padding-right: 14px;
            }
            QComboBox QAbstractItemView {
                background-color: #161C2D;
                color: #00F0FF;
                selection-background-color: #232B42;
                selection-color: #FFFFFF;
                border: 1px solid #00F0FF;
                border-radius: 8px;
                padding: 4px;
                outline: none;
            }
            QSpinBox::up-button, QSpinBox::down-button {
                background-color: #1B2236;
                border-radius: 4px;
                width: 20px;
                margin: 2px;
                border-top: 1px solid rgba(255,255,255,0.1);
                border-bottom: 1px solid rgba(0,0,0,0.8);
            }
            QSpinBox::up-button:pressed, QSpinBox::down-button:pressed {
                background-color: #0F131D;
                border-top: 1px solid rgba(0,0,0,0.8);
                border-bottom: 1px solid rgba(255,255,255,0.1);
            }

            /* ==== 表格体系 (全息投影板) ==== */
            QTableWidget {
                background-color: transparent;
                border: none;
                gridline-color: rgba(255, 255, 255, 0.05);
                selection-background-color: rgba(0, 240, 255, 0.15); /* 被选中的行发出微光 */
                selection-color: #FFFFFF;
                outline: none;
            }
            QTableWidget::item {
                padding: 7px 8px;
                border-bottom: 1px solid rgba(0, 240, 255, 0.05);
            }
            QHeaderView::section {
                background-color: rgba(15, 19, 29, 0.9);
                color: #00F0FF;
                padding: 9px 8px;
                border: none;
                border-bottom: 2px solid rgba(0, 240, 255, 0.3);
                border-right: 1px solid rgba(255, 255, 255, 0.02);
                font-weight: 900;
                font-size: 12px;
                letter-spacing: 0px;
            }

            /* ==== 进度条 (光剑/能量槽) ==== */
            QProgressBar {
                background-color: #05070A;
                border-radius: 4px;
                min-height: 24px;
                text-align: center;
                color: #F8FAFC;
                font-size: 11px;
                font-weight: 700;
                border-top: 1px solid rgba(0,0,0,1);
                border-bottom: 1px solid rgba(255,255,255,0.1);
            }
            QProgressBar::chunk {
                /* 霓虹蓝紫渐变能量条 */
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #7000FF, stop:1 #00F0FF);
                border-radius: 4px;
            }

            /* ==== 滚动条 (磁悬浮轨道) ==== */
            QScrollBar:vertical {
                background-color: rgba(0,0,0,0.3);
                width: 10px;
                margin: 0px;
                border-radius: 5px;
            }
            QScrollBar::handle:vertical {
                background-color: #2D3754;
                border-radius: 5px;
                min-height: 30px;
                border: 1px solid rgba(255, 255, 255, 0.1);
            }
            QScrollBar::handle:vertical:hover {
                background-color: #00F0FF; /* Hover时发亮 */
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0px;
            }

            /* 弹窗样式 */
            QMessageBox {
                background-color: #161C2D;
            }
            QMessageBox QLabel {
                color: #E2E8F0;
            }
        """

    def _setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(16, 12, 16, 12)
        main_layout.setSpacing(8)

        title = QLabel(f"{APP_NAME}")
        title.setObjectName("title")
        title.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        main_layout.addWidget(title)

        input_card = QFrame()
        input_card.setObjectName("card")
        input_card.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum
        )
        input_layout = QVBoxLayout(input_card)
        input_layout.setContentsMargins(14, 10, 14, 10)
        input_layout.setSpacing(7)

        settings_row = QHBoxLayout()
        settings_row.setSpacing(7)
        settings_row.addWidget(QLabel("API KEY"))
        self.api_key_input = QLineEdit()
        self.api_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_input.setPlaceholderText("chksz_...")
        self.api_key_input.editingFinished.connect(self._on_api_key_changed)
        settings_row.addWidget(self.api_key_input, 2)

        settings_row.addWidget(QLabel("平台"))
        self.platform_combo = QComboBox()
        self.platform_combo.addItem("网易云音乐", "netease")
        self.platform_combo.addItem("QQ 音乐", "qq")
        self.platform_combo.setMinimumWidth(120)
        settings_row.addWidget(self.platform_combo)

        settings_row.addWidget(QLabel("音质"))
        self.level_combo = QComboBox()
        for value in PLATFORM_QUALITIES["netease"]:
            self.level_combo.addItem(QUALITY_LABELS["netease"][value], value)
        self.level_combo.setMinimumWidth(165)
        self.level_combo.currentTextChanged.connect(self._on_setting_changed)
        settings_row.addWidget(self.level_combo)

        settings_row.addWidget(QLabel("线程"))
        self.thread_spin = QSpinBox()
        self.thread_spin.setRange(1, 20)
        self.thread_spin.setValue(5)
        self.thread_spin.setMinimumWidth(64)
        self.thread_spin.valueChanged.connect(self._on_setting_changed)
        settings_row.addWidget(self.thread_spin)
        input_layout.addLayout(settings_row)

        action_row = QHBoxLayout()
        action_row.setSpacing(7)
        action_row.addWidget(QLabel("歌单 ID"))
        self.playlist_input = QLineEdit()
        self.playlist_input.setPlaceholderText("输入网易云歌单 ID")
        self.playlist_input.returnPressed.connect(self.fetch_playlist)
        action_row.addWidget(self.playlist_input, 1)

        self.fetch_btn = QPushButton("加载歌单")
        self.fetch_btn.setObjectName("primary")
        self.fetch_btn.clicked.connect(self.fetch_playlist)
        action_row.addWidget(self.fetch_btn)

        action_row.addSpacing(8)
        action_row.addWidget(QLabel("单曲"))
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("搜索网易云歌曲或歌手")
        self.search_input.returnPressed.connect(self.search_single)
        action_row.addWidget(self.search_input, 1)
        self.search_btn = QPushButton("搜索单曲")
        self.search_btn.clicked.connect(self.search_single)
        action_row.addWidget(self.search_btn)
        input_layout.addLayout(action_row)

        output_row = QHBoxLayout()
        output_row.setSpacing(7)
        output_row.addWidget(QLabel("保存到"))
        self.save_path_input = QLineEdit()
        self.save_path_input.setReadOnly(True)
        output_row.addWidget(self.save_path_input, 1)

        browse_btn = QPushButton("选择目录")
        browse_btn.clicked.connect(self.browse_folder)
        output_row.addWidget(browse_btn)
        input_layout.addLayout(output_row)
        self.platform_combo.currentIndexChanged.connect(self._on_platform_changed)

        main_layout.addWidget(input_card)

        # 状态栏信息
        stats_row = QHBoxLayout()
        stats_row.setContentsMargins(4, 0, 4, 0)
        self.status_label = QLabel("SYSTEM READY > 等待指令输入...")
        self.status_label.setObjectName("status")
        stats_row.addWidget(self.status_label)
        stats_row.addStretch()
        self.progress_label = QLabel("0 / 0")
        self.progress_label.setObjectName("progress-text")
        stats_row.addWidget(self.progress_label)
        main_layout.addLayout(stats_row)

        # 表格包裹卡片 (高亮全息展示区)
        table_card = QFrame()
        table_card.setObjectName("card")
        table_card.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        table_layout = QVBoxLayout(table_card)
        table_layout.setContentsMargins(4, 4, 4, 6)

        self.table = QTableWidget()
        self.table.setColumnCount(6)
        self.table.setHorizontalHeaderLabels(
            ["序号", "歌曲", "歌手", "专辑", "进度 / 速度", "操作"]
        )
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Fixed
        )
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch
        )
        self.table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )
        self.table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.Stretch
        )
        self.table.horizontalHeader().setSectionResizeMode(
            4, QHeaderView.ResizeMode.Stretch
        )
        self.table.horizontalHeader().setSectionResizeMode(
            5, QHeaderView.ResizeMode.Fixed
        )
        self.table.setColumnWidth(0, 50)
        self.table.setColumnWidth(5, 130)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setMinimumSectionSize(45)
        self.table.verticalHeader().setDefaultSectionSize(45)
        self.table.verticalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Fixed
        )
        self.table.setShowGrid(False)
        table_layout.addWidget(self.table)

        main_layout.addWidget(table_card, 1)

        # 底部操作栏
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(4, 0, 4, 0)
        btn_row.setSpacing(8)

        self.download_all_btn = QPushButton("全部下载")
        self.download_all_btn.setObjectName("primary")
        self.download_all_btn.clicked.connect(self.download_all)
        btn_row.addWidget(self.download_all_btn)

        self.pause_all_btn = QPushButton("全部暂停")
        self.pause_all_btn.clicked.connect(self.pause_all)
        btn_row.addWidget(self.pause_all_btn)

        self.clear_btn = QPushButton("清理已完成")
        self.clear_btn.setObjectName("danger")
        self.clear_btn.clicked.connect(self.clear_completed)
        btn_row.addWidget(self.clear_btn)

        btn_row.addStretch()
        main_layout.addLayout(btn_row)

    def _apply_settings(self):
        self.api_key_input.setText(self.api_key)
        self.save_path_input.setText(self.settings["save_path"])
        platform_index = self.platform_combo.findData(
            self.settings.get("platform", "netease")
        )
        self.platform_combo.blockSignals(True)
        if platform_index >= 0:
            self.platform_combo.setCurrentIndex(platform_index)
        self.platform_combo.blockSignals(False)
        self._apply_platform_controls(
            self.platform_combo.currentData() or "netease",
            self.settings.get("level", ""),
        )
        idx = self.level_combo.findText(self.settings["level"])
        if idx >= 0:
            self.level_combo.setCurrentIndex(idx)
        self.thread_spin.setValue(self.settings["threads"])
        if self.settings["last_playlist"]:
            self.playlist_input.setText(self.settings["last_playlist"])

    def _set_quality_options(self, platform: str, selected: str = ""):
        self.level_combo.blockSignals(True)
        self.level_combo.clear()
        for value in PLATFORM_QUALITIES[platform]:
            self.level_combo.addItem(QUALITY_LABELS[platform][value], value)
        selected_index = self.level_combo.findText(selected)
        if selected_index < 0:
            selected_index = self.level_combo.findData(selected)
        if selected_index >= 0:
            self.level_combo.setCurrentIndex(selected_index)
        self.level_combo.blockSignals(False)

    def _apply_platform_controls(self, platform: str, selected: str = ""):
        self._set_quality_options(platform, selected)
        if platform == "qq":
            self.playlist_input.setPlaceholderText(
                "请输入 QQ 音乐歌单 ID，例如：7799808010"
            )
            self.search_input.setPlaceholderText("搜索 QQ 音乐歌曲或歌手")
        else:
            self.playlist_input.setPlaceholderText(
                "请输入网易云歌单 ID，例如：5202687076"
            )
            self.search_input.setPlaceholderText("搜索网易云歌曲或歌手")

    def _on_platform_changed(self):
        platform = self.platform_combo.currentData() or "netease"
        self._apply_platform_controls(platform)
        self._on_setting_changed()

    @staticmethod
    def _create_api_client(api_key: str):
        if not api_key:
            return None
        try:
            return ChKSzClient(api_key)
        except ValueError:
            return None

    def _on_api_key_changed(self):
        self._require_api_client(show_error=False)

    def _require_api_client(self, show_error=True):
        api_key = self.api_key_input.text().strip()
        if not api_key:
            self.api_key = ""
            self.api_client = None
            try:
                save_api_key("")
            except OSError:
                pass
            if show_error:
                QMessageBox.warning(
                    self,
                    "缺少 API Key",
                    "请先填写以 chksz_ 开头的个人 API Key。\n"
                    "获取地址：https://api.chksz.com/login",
                )
            return None

        if api_key == self.api_key and self.api_client is not None:
            return self.api_client

        try:
            client = ChKSzClient(api_key)
        except ValueError as error:
            self.api_client = None
            if show_error:
                QMessageBox.warning(self, "API Key 无效", str(error))
            return None

        try:
            save_api_key(api_key)
        except OSError as error:
            if show_error:
                QMessageBox.warning(
                    self,
                    "保存 API Key 失败",
                    f"Key 仅在本次运行中生效：{error}",
                )

        self.api_key = api_key
        self.api_client = client
        self.status_label.setText("SYSTEM > API Key 已配置")
        return client

    def _on_setting_changed(self):
        save_settings(
            save_path=self._get_save_path(),
            level=self.level_combo.currentText(),
            threads=self.thread_spin.value(),
            last_playlist=self.playlist_input.text().strip(),
            platform=self.platform_combo.currentData() or "netease",
        )

    def _update_threads(self, value):
        self.download_manager.max_threads = value

    def browse_folder(self):
        path = QFileDialog.getExistingDirectory(self, "选择保存路径")
        if path:
            self.save_path_input.setText(path)
            self._on_setting_changed()

    def fetch_playlist(self):
        playlist_id = self.playlist_input.text().strip()
        if not playlist_id:
            QMessageBox.warning(self, "WARNING", "请输入数据源 ID")
            return

        self.fetch_btn.setEnabled(False)
        self.fetch_btn.setText("加载中...")
        self.status_label.setText("SYSTEM > 正在获取远端序列...")

        platform = self.platform_combo.currentData() or "netease"
        if platform == "qq":
            self.worker = QQPlaylistWorker(
                QQMusicPlaylistClient(), playlist_id, self
            )
        else:
            client = self._require_api_client()
            if client is None:
                self.fetch_btn.setEnabled(True)
                self.fetch_btn.setText("加载歌单")
                return
            self.worker = PlaylistWorker(client, playlist_id, self)
        self.worker.succeeded.connect(self._on_playlist_loaded)
        self.worker.failed.connect(self._on_playlist_error)
        self.worker.finished.connect(self.worker.deleteLater)
        self.worker.start()

    def search_single(self):
        client = self._require_api_client()
        if client is None:
            return
        keyword = self.search_input.text().strip()
        if not keyword:
            QMessageBox.warning(self, "请输入关键字", "请输入歌名、歌手或关键字")
            return

        self.search_btn.setEnabled(False)
        self.search_btn.setText("搜索中...")
        platform = self.platform_combo.currentData() or "netease"
        platform_name = "QQ 音乐" if platform == "qq" else "网易云音乐"
        self.status_label.setText(
            f"SYSTEM > 正在通过 ChKSz 搜索{platform_name}..."
        )
        self.search_worker = SearchWorker(
            client, keyword, self, platform=platform
        )
        self.search_worker.succeeded.connect(self._on_search_loaded)
        self.search_worker.failed.connect(self._on_search_error)
        self.search_worker.finished.connect(self.search_worker.deleteLater)
        self.search_worker.start()

    def _on_search_loaded(self, data_list):
        self.search_btn.setEnabled(True)
        self.search_btn.setText("搜索单曲")
        platform = data_list[0].get("platform") if data_list else None
        platform_index = self.platform_combo.findData(platform)
        if platform_index >= 0:
            self.platform_combo.setCurrentIndex(platform_index)
        self._on_playlist_loaded(data_list)

    def _on_search_error(self, error: str):
        self.search_btn.setEnabled(True)
        self.search_btn.setText("搜索单曲")
        self.status_label.setText(f"ERROR: 搜索失败 - {error}")
        QMessageBox.critical(self, "搜索失败", str(error))

    def _scan_folder_for_existing(self, save_path: str, tracks: list) -> dict:
        existing = {}
        if not os.path.exists(save_path):
            return existing

        files = os.listdir(save_path)
        completed_names = set()
        downloading_names = {}

        for f in files:
            if f.endswith(".downloading"):
                base_name = f[: -len(".downloading")]
                downloading_names[base_name] = os.path.getsize(
                    os.path.join(save_path, f)
                )
            elif f.endswith((".mp3", ".flac", ".m4a", ".mp4", ".ogg")):
                base_name = os.path.splitext(f)[0]
                completed_names.add(base_name)

        for track in tracks:
            song_id = str(track["id"])
            name = track["name"]
            artists = " / ".join([a.get("name", "") for a in track.get("ar", [])])
            safe_name = self._safe_filename(f"{name} - {artists}")

            if safe_name in completed_names:
                existing[song_id] = "completed"
            elif safe_name in downloading_names:
                existing[song_id] = downloading_names[safe_name]

        return existing

    def _make_action_button(self, text: str, object_name: str, callback):
        button = QPushButton(text)
        button.setText(text)
        button.setObjectName(object_name)
        button.setMinimumWidth(72)
        button.setMaximumWidth(88)
        button.setMinimumHeight(30)
        button.setMaximumHeight(32)
        button.setToolTip(text)
        button.setAccessibleName(text)
        button.clicked.connect(callback)
        return button

    @staticmethod
    def _update_progress_bar(progress_bar: QProgressBar, task: DownloadTask):
        if task.status == DownloadStatus.COMPLETED:
            percent = 100
            detail = "已完成"
        else:
            percent = 0
            if task.total_size > 0:
                percent = min(
                    100, int(task.downloaded / task.total_size * 100)
                )
            if task.status == DownloadStatus.FAILED:
                detail = "失败"
            elif task.status == DownloadStatus.PAUSED:
                detail = "已暂停"
            elif task.status == DownloadStatus.RESOLVING:
                detail = "解析中"
            elif task.status == DownloadStatus.DOWNLOADING:
                detail = _format_speed(task.speed_bps)
            elif task.downloaded > 0:
                detail = "可续传"
            else:
                detail = "等待"
        progress_bar.setValue(percent)
        progress_bar.setFormat(f"{percent}% · {detail}")
        progress_bar.setTextVisible(True)

    def _on_playlist_loaded(self, data_list):
        self.fetch_btn.setEnabled(True)
        self.fetch_btn.setText("加载歌单")

        if not data_list:
            self.status_label.setText("SYSTEM > 数据流为空")
            return

        data = data_list[0]
        tracks = data["tracks"]
        playlist_name = data["playlist_name"]
        platform = data.get("platform") or (
            "qq"
            if any(
                str(track.get("id", "")).startswith("qq:")
                for track in tracks
            )
            else "netease"
        )
        platform_name = "QQ 音乐" if platform == "qq" else "网易云音乐"

        self.status_label.setText(
            f"LINK_ACTIVE: {platform_name} / {playlist_name} [总计 {len(tracks)} 轨]"
        )
        self.table.setRowCount(0)
        self.tasks.clear()
        self.task_rows.clear()
        self.task_action_states.clear()
        self.last_saved_progress.clear()

        save_path = self._get_save_path()
        existing = self._scan_folder_for_existing(save_path, tracks)

        completed_count = 0
        downloading_count = 0

        for i, track in enumerate(tracks):
            row = self.table.rowCount()
            self.table.insertRow(row)

            song_id = str(track["id"])
            name = track["name"]
            artists = " / ".join([a.get("name", "") for a in track.get("ar", [])])
            album = track.get("al", {}).get("name", "")
            pic_url = track.get("al", {}).get("picUrl", "")

            # 居中显示行号
            idx_item = QTableWidgetItem(f"{(i + 1):03d}") # 补零更有科技感
            idx_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            idx_item.setData(Qt.ItemDataRole.UserRole, song_id)
            self.table.setItem(row, 0, idx_item)

            self.table.setItem(row, 1, QTableWidgetItem(name))
            self.table.setItem(row, 2, QTableWidgetItem(artists))
            self.table.setItem(row, 3, QTableWidgetItem(album))

            # 进度条居中包装器
            prog_widget = QWidget()
            prog_layout = QVBoxLayout(prog_widget)
            prog_layout.setContentsMargins(6, 4, 6, 4)
            progress_bar = QProgressBar()
            progress_bar.setRange(0, 100)
            progress_bar.setMinimumHeight(24)
            progress_bar.setMaximumHeight(26)
            progress_bar.setTextVisible(True)
            progress_bar.setFormat("0% · 等待")
            prog_layout.addWidget(progress_bar)
            self.table.setCellWidget(row, 4, prog_widget)

            btn_widget = QWidget()
            btn_layout = QHBoxLayout(btn_widget)
            btn_layout.setContentsMargins(4, 2, 4, 2)
            btn_layout.setSpacing(4)
            btn_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

            task = DownloadTask(
                song_id=song_id,
                name=name,
                artist=artists,
                album=album,
                url="",
                file_path="",
                cover_url=pic_url,
                platform=str(track.get("platform") or platform),
                source_id=str(track.get("source_id") or song_id),
            )

            if song_id in existing:
                status = existing[song_id]
                if status == "completed":
                    task.status = DownloadStatus.COMPLETED
                    self._update_progress_bar(progress_bar, task)
                    label = QLabel("已完成")
                    label.setStyleSheet("color: #00FF88; font-weight: 900; letter-spacing: 1px;")
                    btn_layout.addWidget(label)
                    completed_count += 1
                else:
                    task.status = DownloadStatus.PENDING
                    task.downloaded = status
                    progress_label = QLabel("可续传")
                    progress_label.setStyleSheet("color: #FF3366; font-weight: 900; letter-spacing: 1px;")
                    btn_layout.addWidget(progress_label)
                    dl_btn = self._make_action_button(
                        "续传",
                        "primary",
                        lambda checked, sid=song_id, n=name, a=artists, al=album, pu=pic_url: (
                            self.download_single(sid, n, a, al, pu)
                        ),
                    )
                    btn_layout.addWidget(dl_btn)
                    downloading_count += 1
            else:
                self._update_progress_bar(progress_bar, task)
                dl_btn = self._make_action_button(
                    "下载",
                    "primary",
                    lambda checked, sid=song_id, n=name, a=artists, al=album, pu=pic_url: (
                        self.download_single(sid, n, a, al, pu)
                    ),
                )
                btn_layout.addWidget(dl_btn)

            self.table.setCellWidget(row, 5, btn_widget)
            self.tasks[song_id] = task
            self.task_rows[song_id] = row
            self.task_action_states[song_id] = task.status

        self.progress_label.setText(f"{completed_count} / {len(tracks)}")

        if completed_count > 0 or downloading_count > 0:
            self.status_label.setText(
                f"SYS > {playlist_name} | 本地校验: {completed_count} | 挂起序列: {downloading_count} | 等待获取: {len(tracks) - completed_count - downloading_count}"
            )

    def _on_playlist_error(self, error):
        self.fetch_btn.setEnabled(True)
        self.fetch_btn.setText("加载歌单")
        self.status_label.setText(f"ERROR: {error}")
        QMessageBox.critical(self, "SYSTEM ERROR", f"握手失败: {error}")

    def _get_level(self) -> str:
        current = self.level_combo.currentData()
        if current:
            return str(current)
        return PLATFORM_QUALITIES[
            self.platform_combo.currentData() or "netease"
        ][0]

    def _get_save_path(self) -> str:
        return self.save_path_input.text().strip()

    def download_single(self, song_id, name, artist, album, cover_url):
        task = self.tasks.get(song_id)
        if not task:
            return

        if task.status in (
            DownloadStatus.RESOLVING,
            DownloadStatus.DOWNLOADING,
        ):
            return

        level = self._get_level()
        save_path = self._get_save_path()

        self._enqueue_resolution(task, level, save_path)

    def _enqueue_resolution(
        self, task: DownloadTask, level: str, save_path: str
    ):
        if self._require_api_client() is None:
            return
        queued_ids = {item[0].song_id for item in self.resolve_queue}
        if (
            task.song_id in self.resolve_workers
            or task.song_id in self.lyric_workers
            or task.song_id in queued_ids
            or self.download_manager.has_task(task.song_id)
        ):
            return
        task.status = DownloadStatus.RESOLVING
        task.speed_bps = 0.0
        self._update_task_ui(task)
        self.resolve_queue.append((task, level, save_path))
        self._pump_resolution_queue()

    def _pump_resolution_queue(self):
        while (
            self.resolve_queue
            and len(self.resolve_workers) < MAX_RESOLVE_WORKERS
        ):
            task, level, save_path = self.resolve_queue.pop(0)
            self._resolve_and_download(task, level, save_path)

    def _on_resolution_finished(self, song_id: str):
        self.resolve_workers.pop(song_id, None)
        self._pump_resolution_queue()

    def _resolve_and_download(self, task: DownloadTask, level: str, save_path: str):
        client = self._require_api_client()
        if client is None:
            return
        if level not in PLATFORM_QUALITIES.get(task.platform, []):
            level = PLATFORM_QUALITIES.get(task.platform, ["jymaster"])[0]

        def on_music_info(data):
            url = data.get("url", "")
            if not url:
                task.status = DownloadStatus.FAILED
                task.error = "链路中断"
                self._update_task_ui(task)
                return

            task.url = url
            task.level = data.get("level", level)
            try:
                task.total_size = int(data.get("size") or 0)
            except (TypeError, ValueError):
                task.total_size = 0

            ext = _audio_extension(data, task.level or level)
            safe_name = self._safe_filename(f"{task.name} - {task.artist}")
            task.file_path = os.path.join(save_path, f"{safe_name}{ext}")

            os.makedirs(save_path, exist_ok=True)

            def start_audio_download():
                task.status = DownloadStatus.DOWNLOADING
                task.speed_bps = 0.0
                self.download_manager.add_task(
                    task,
                    on_progress=self.download_events.progress.emit,
                    on_complete=self._finalize_download,
                )
                self._update_task_ui(task)
                self.db.save_task(task)

            if task.platform == "qq":
                task.lrc, task.tlyric = extract_lyrics(data)
                resolved_cover = data.get("cover") or data.get("picUrl")
                if resolved_cover:
                    task.cover_url = str(resolved_cover)
                start_audio_download()
            else:
                lyric_worker = LyricWorker(
                    client, task.source_id or task.song_id, self
                )

                def on_lyric_ready(lrc_data):
                    self._on_lyric_loaded(task, lrc_data)
                    start_audio_download()

                lyric_worker.succeeded.connect(
                    on_lyric_ready
                )
                lyric_worker.failed.connect(
                    lambda error: self._on_lyric_error(task, error)
                )
                lyric_worker.finished.connect(lyric_worker.deleteLater)
                lyric_worker.finished.connect(
                    lambda sid=task.song_id: self.lyric_workers.pop(sid, None)
                )
                self.lyric_workers[task.song_id] = lyric_worker
                lyric_worker.start()

        def on_error(error):
            task.status = DownloadStatus.FAILED
            task.error = error
            self._update_task_ui(task)
            self.status_label.setText(f"ERROR: {task.name} - {error}")

        worker = MusicInfoWorker(
            client,
            task.song_id,
            level,
            self,
            platform=task.platform,
            source_id=task.source_id,
        )
        worker.succeeded.connect(on_music_info)
        worker.failed.connect(on_error)
        worker.finished.connect(worker.deleteLater)
        worker.finished.connect(
            lambda sid=task.song_id: self._on_resolution_finished(sid)
        )
        self.resolve_workers[task.song_id] = worker
        worker.start()

    def _on_lyric_loaded(self, task: DownloadTask, lrc_data: dict):
        task.lrc, task.tlyric = extract_lyrics(lrc_data)

    def _on_lyric_error(self, task: DownloadTask, error: str):
        self.status_label.setText(f"WARNING: {task.name} 歌词获取失败 - {error}")

    def _safe_filename(self, name: str) -> str:
        for ch in r'<>:"/\|?*':
            name = name.replace(ch, "_")
        return name.strip()

    def download_all(self):
        save_path = self._get_save_path()
        level = self._get_level()

        pending_tasks = [
            task
            for task in self.tasks.values()
            if task.status in (DownloadStatus.PENDING, DownloadStatus.FAILED)
        ]
        if pending_tasks and self._require_api_client() is None:
            return
        qq_count = sum(1 for task in pending_tasks if task.platform == "qq")
        if qq_count > 20:
            minimum_minutes = max(1, math.ceil(qq_count * 3 / 60))
            answer = QMessageBox.question(
                self,
                "确认批量解析",
                f"本次预计需要 {qq_count} 次 ChKSz 请求，按默认限流至少约 "
                f"{minimum_minutes} 分钟。是否继续？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        pending_count = 0
        for task in pending_tasks:
            self._enqueue_resolution(task, level, save_path)
            pending_count += 1

        if pending_count == 0:
            QMessageBox.information(self, "NOTICE", "队列中无待定轨道")

    def pause_all(self):
        for song_id, task in self.tasks.items():
            if task.status == DownloadStatus.DOWNLOADING:
                self.download_manager.pause_task(song_id)
                self._update_task_ui(task)

    def clear_completed(self):
        completed = {
            sid for sid, t in self.tasks.items() if t.status == DownloadStatus.COMPLETED
        }
        for sid in completed:
            del self.tasks[sid]
            self.task_rows.pop(sid, None)
            self.task_action_states.pop(sid, None)
            self.last_saved_progress.pop(sid, None)

        for row in range(self.table.rowCount() - 1, -1, -1):
            item = self.table.item(row, 0)
            song_id = item.data(Qt.ItemDataRole.UserRole) if item else None
            if song_id in completed:
                self.table.removeRow(row)

        self.task_rows = {}
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item:
                song_id = item.data(Qt.ItemDataRole.UserRole)
                if song_id:
                    self.task_rows[str(song_id)] = row

        self.db.clear_completed()
        self._update_stats()

    def _update_task_ui(self, task: DownloadTask):
        row = self.task_rows.get(task.song_id)
        if row is None or row >= self.table.rowCount():
            return

        prog_widget = self.table.cellWidget(row, 4)
        progress_bar = None
        if prog_widget and prog_widget.layout():
            widget_item = prog_widget.layout().itemAt(0)
            if widget_item:
                progress_bar = widget_item.widget()
        if isinstance(progress_bar, QProgressBar):
            self._update_progress_bar(progress_bar, task)

        if self.task_action_states.get(task.song_id) != task.status:
            btn_widget = self.table.cellWidget(row, 5)
            if isinstance(btn_widget, QWidget) and btn_widget.layout():
                btn_layout = btn_widget.layout()
                while btn_layout.count():
                    child = btn_layout.takeAt(0)
                    if child.widget():
                        child.widget().deleteLater()

                if task.status == DownloadStatus.DOWNLOADING:
                    button = self._make_action_button(
                        "暂停",
                        "",
                        lambda checked, sid=task.song_id: self._pause_task(sid),
                    )
                elif task.status == DownloadStatus.RESOLVING:
                    button = self._make_action_button(
                        "解析中",
                        "",
                        lambda checked: None,
                    )
                    button.setEnabled(False)
                elif task.status == DownloadStatus.PAUSED:
                    button = self._make_action_button(
                        "继续",
                        "success",
                        lambda checked, sid=task.song_id: self._resume_task(sid),
                    )
                elif task.status == DownloadStatus.FAILED:
                    button = self._make_action_button(
                        "重试",
                        "danger",
                        lambda checked, sid=task.song_id: self._retry_task(sid),
                    )
                elif task.status == DownloadStatus.COMPLETED:
                    label = QLabel("已完成")
                    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    label.setToolTip(task.error or "已完成")
                    label.setStyleSheet(
                        "color: #00FF88; font-weight: 900;"
                    )
                    btn_layout.addWidget(label)
                    button = None
                else:
                    button = self._make_action_button(
                        "下载",
                        "primary",
                        lambda checked, sid=task.song_id: self._start_task(sid),
                    )
                if button is not None:
                    btn_layout.addWidget(button)
            self.task_action_states[task.song_id] = task.status
        self._update_stats()

    def _pause_task(self, song_id):
        self.download_manager.pause_task(song_id)
        task = self.tasks.get(song_id)
        if task:
            self._update_task_ui(task)
            self.db.save_task(task)

    def _resume_task(self, song_id):
        self.download_manager.resume_task(song_id)
        task = self.tasks.get(song_id)
        if task:
            self._update_task_ui(task)
            self.db.save_task(task)

    def _retry_task(self, song_id):
        task = self.tasks.get(song_id)
        if task:
            task.status = DownloadStatus.PENDING
            task.error = ""
            task.downloaded = 0
            task.total_size = 0
            task.speed_bps = 0.0
            self.last_saved_progress.pop(song_id, None)
            level = self._get_level()
            save_path = self._get_save_path()
            self._enqueue_resolution(task, level, save_path)

    def _start_task(self, song_id):
        task = self.tasks.get(song_id)
        if task:
            level = self._get_level()
            save_path = self._get_save_path()
            self._enqueue_resolution(task, level, save_path)

    def _on_progress(self, task: DownloadTask):
        self._update_task_ui(task)
        if task.total_size > 0:
            progress_bucket = min(
                10, int(task.downloaded / task.total_size * 10)
            )
            if self.last_saved_progress.get(task.song_id) != progress_bucket:
                self.last_saved_progress[task.song_id] = progress_bucket
                self.db.save_task(task)

    def _finalize_download(self, task: DownloadTask):
        file_path = task.file_path
        warnings = []

        if not task.lrc and not task.tlyric:
            warnings.append("接口未返回歌词")

        if os.path.exists(file_path):
            try:
                cover_data = (
                    download_cover(task.cover_url) if task.cover_url else None
                )
                embed_metadata(
                    file_path,
                    name=task.name,
                    artist=task.artist,
                    album=task.album,
                    cover_data=cover_data,
                    lrc_text=task.lrc,
                    tlyric_text=task.tlyric,
                )
            except Exception as e:
                print(f"嵌入标签失败 {task.name}: {e}")
                warnings.append(f"标签写入失败：{e}")

        task.error = "；".join(warnings)
        self.download_events.completed.emit(task)

    def _on_complete(self, task: DownloadTask):
        self._update_task_ui(task)
        self.db.save_task(task)
        self._update_stats()
        if task.error:
            self.status_label.setText(f"WARNING: {task.name} - {task.error}")

    def _update_stats(self):
        total = len(self.tasks)
        completed = sum(
            1 for t in self.tasks.values() if t.status == DownloadStatus.COMPLETED
        )
        downloading = sum(
            1 for t in self.tasks.values() if t.status == DownloadStatus.DOWNLOADING
        )
        failed = sum(
            1 for t in self.tasks.values() if t.status == DownloadStatus.FAILED
        )

        self.progress_label.setText(f"{completed} / {total}")

        status_parts = []
        if downloading > 0:
            status_parts.append(f"{downloading} ACTIVE")
        if failed > 0:
            status_parts.append(f"{failed} FAILED")
        if completed > 0:
            status_parts.append(f"{completed} DONE")

        if status_parts:
            self.status_label.setText(" | ".join(status_parts))
        else:
            self.status_label.setText("SYSTEM READY > 等待指令输入...")


def main():
    app = QApplication(sys.argv)
    # 科技感文字设定，尽量让全局英文字体冷峻硬朗
    app.setFont(QFont("Segoe UI", 10))
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
