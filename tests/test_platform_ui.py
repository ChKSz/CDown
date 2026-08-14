import os
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QProgressBar

from main import (
    DownloadManager,
    MAX_RESOLVE_WORKERS,
    MainWindow,
    PLATFORM_QUALITIES,
    _audio_extension,
    _format_speed,
)
from src.downloader import DownloadStatus, DownloadTask


class PlatformConfigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_native_quality_values_are_kept_per_platform(self):
        self.assertEqual(
            PLATFORM_QUALITIES["netease"],
            ["jymaster", "hires", "lossless", "exhigh", "standard"],
        )
        self.assertEqual(
            PLATFORM_QUALITIES["qq"],
            ["master", "hires", "flac", "320k", "128k"],
        )

    def test_audio_extension_prefers_safe_api_format(self):
        self.assertEqual(_audio_extension({"format": "m4a"}, "flac"), ".m4a")
        self.assertEqual(_audio_extension({"format": ".FLAC"}, "320k"), ".flac")

    def test_audio_extension_falls_back_to_requested_quality(self):
        self.assertEqual(_audio_extension({}, "master"), ".flac")
        self.assertEqual(_audio_extension({}, "320k"), ".mp3")
        self.assertEqual(_audio_extension({"format": "exe"}, "standard"), ".mp3")

    def test_resolution_queue_limits_live_qthreads(self):
        class WindowHarness:
            def __init__(self):
                self.resolve_queue = [
                    (SimpleNamespace(song_id=str(index)), "flac", "output")
                    for index in range(10)
                ]
                self.resolve_workers = {}

            def _resolve_and_download(self, task, level, save_path):
                self.resolve_workers[task.song_id] = object()

        window = WindowHarness()

        MainWindow._pump_resolution_queue(window)

        self.assertEqual(len(window.resolve_workers), MAX_RESOLVE_WORKERS)
        self.assertEqual(len(window.resolve_queue), 10 - MAX_RESOLVE_WORKERS)

    def test_speed_format_uses_readable_units(self):
        self.assertEqual(_format_speed(0), "连接中")
        self.assertEqual(_format_speed(512), "512 B/s")
        self.assertEqual(_format_speed(1536), "1.5 KB/s")
        self.assertEqual(_format_speed(2 * 1024 * 1024), "2.0 MB/s")

    def test_progress_bar_shows_percentage_and_speed(self):
        progress_bar = QProgressBar()
        task = DownloadTask(
            song_id="song-1",
            name="歌曲",
            artist="歌手",
            album="专辑",
            url="",
            file_path="",
            total_size=100,
            downloaded=42,
            status=DownloadStatus.DOWNLOADING,
            speed_bps=2 * 1024 * 1024,
        )

        MainWindow._update_progress_bar(progress_bar, task)

        self.assertEqual(progress_bar.value(), 42)
        self.assertEqual(progress_bar.format(), "42% · 2.0 MB/s")

    def test_action_button_explicitly_says_download(self):
        button = MainWindow._make_action_button(
            None, "下载", "primary", lambda checked: None
        )

        self.assertEqual(button.text(), "下载")
        self.assertEqual(button.toolTip(), "下载")
        self.assertGreaterEqual(button.minimumWidth(), 72)
        self.assertGreaterEqual(button.minimumHeight(), 30)

    def test_adding_task_does_not_wait_for_a_download_slot(self):
        class FakeWorker:
            def __init__(self, task, on_progress, on_complete):
                self.task = task

            def run(self):
                return None

        manager = DownloadManager(max_threads=1)
        manager.semaphore.acquire()
        task = DownloadTask(
            song_id="queued-song",
            name="歌曲",
            artist="歌手",
            album="专辑",
            url="",
            file_path="",
        )
        add_returned = threading.Event()

        def add_task():
            manager.add_task(task, None, None)
            add_returned.set()

        try:
            with patch("main.DownloadWorker", FakeWorker):
                caller = threading.Thread(target=add_task)
                caller.start()
                self.assertTrue(add_returned.wait(timeout=0.5))
                caller.join(timeout=1)
        finally:
            manager.semaphore.release()


if __name__ == "__main__":
    unittest.main()
