import os
import time
import threading
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Optional
import requests


class DownloadStatus(Enum):
    PENDING = "pending"
    RESOLVING = "resolving"
    DOWNLOADING = "downloading"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class DownloadTask:
    song_id: str
    name: str
    artist: str
    album: str
    url: str
    file_path: str
    cover_url: str = ""
    total_size: int = 0
    downloaded: int = 0
    status: DownloadStatus = DownloadStatus.PENDING
    error: str = ""
    level: str = "jymaster"
    lrc: str = ""
    tlyric: str = ""
    platform: str = "netease"
    source_id: str = ""
    speed_bps: float = 0.0


class DownloadWorker:
    def __init__(
        self,
        task: DownloadTask,
        on_progress: Optional[Callable] = None,
        on_complete: Optional[Callable] = None,
    ):
        self.task = task
        self.on_progress = on_progress
        self.on_complete = on_complete
        self._stop_event = threading.Event()
        self._paused = False
        self._lock = threading.Lock()

    def pause(self):
        with self._lock:
            self._paused = True
            self.task.status = DownloadStatus.PAUSED

    def resume(self):
        with self._lock:
            self._paused = False
            self.task.status = DownloadStatus.DOWNLOADING

    def stop(self):
        self._stop_event.set()

    def run(self):
        self.task.status = DownloadStatus.DOWNLOADING
        self.task.speed_bps = 0.0
        headers = {}
        temp_file = self.task.file_path + ".downloading"

        if os.path.exists(temp_file):
            self.task.downloaded = os.path.getsize(temp_file)
            headers["Range"] = f"bytes={self.task.downloaded}-"

        try:
            with requests.get(
                self.task.url, headers=headers, stream=True, timeout=30
            ) as resp:
                resp.raise_for_status()

                if self.task.downloaded > 0 and resp.status_code != 206:
                    # 服务端忽略 Range 时必须重头写入，不能把完整文件追加两次。
                    self.task.downloaded = 0

                if self.task.total_size == 0:
                    content_length = resp.headers.get("Content-Length")
                    if content_length:
                        self.task.total_size = (
                            int(content_length) + self.task.downloaded
                        )

                mode = "ab" if self.task.downloaded > 0 else "wb"
                last_notify_at = time.monotonic()
                last_sample_at = last_notify_at
                last_sample_bytes = self.task.downloaded
                if self.on_progress:
                    self.on_progress(self.task)

                with open(temp_file, mode) as f:
                    for chunk in resp.iter_content(chunk_size=65536):
                        if self._stop_event.is_set():
                            self.task.status = DownloadStatus.FAILED
                            self.task.error = "Cancelled"
                            self.task.speed_bps = 0.0
                            if self.on_complete:
                                self.on_complete(self.task)
                            return

                        while self._paused:
                            if self._stop_event.is_set():
                                self.task.status = DownloadStatus.FAILED
                                self.task.error = "Cancelled"
                                self.task.speed_bps = 0.0
                                if self.on_complete:
                                    self.on_complete(self.task)
                                return
                            time.sleep(0.1)
                            last_sample_at = time.monotonic()
                            last_sample_bytes = self.task.downloaded

                        if chunk:
                            f.write(chunk)
                            self.task.downloaded += len(chunk)
                            now = time.monotonic()
                            sample_elapsed = now - last_sample_at
                            if sample_elapsed >= 0.5:
                                instant_speed = (
                                    self.task.downloaded - last_sample_bytes
                                ) / sample_elapsed
                                if self.task.speed_bps > 0:
                                    self.task.speed_bps = (
                                        self.task.speed_bps * 0.65
                                        + instant_speed * 0.35
                                    )
                                else:
                                    self.task.speed_bps = instant_speed
                                last_sample_at = now
                                last_sample_bytes = self.task.downloaded

                            if self.on_progress and now - last_notify_at >= 0.25:
                                self.on_progress(self.task)
                                last_notify_at = now

                final_elapsed = time.monotonic() - last_sample_at
                if final_elapsed > 0 and self.task.downloaded > last_sample_bytes:
                    final_speed = (
                        self.task.downloaded - last_sample_bytes
                    ) / final_elapsed
                    if self.task.speed_bps > 0:
                        self.task.speed_bps = (
                            self.task.speed_bps * 0.65 + final_speed * 0.35
                        )
                    else:
                        self.task.speed_bps = final_speed
                if self.on_progress:
                    self.on_progress(self.task)

            if os.path.exists(temp_file):
                os.rename(temp_file, self.task.file_path)

            self.task.status = DownloadStatus.COMPLETED
            if self.task.total_size > 0:
                self.task.downloaded = self.task.total_size
            else:
                self.task.total_size = self.task.downloaded
            self.task.speed_bps = 0.0
            if self.on_complete:
                self.on_complete(self.task)

        except Exception as e:
            self.task.status = DownloadStatus.FAILED
            self.task.error = str(e)
            self.task.speed_bps = 0.0
            if self.on_complete:
                self.on_complete(self.task)
