import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from src.downloader import DownloadStatus, DownloadTask, DownloadWorker


class DownloadWorkerTests(unittest.TestCase):
    def test_failure_updates_task_and_notifies_completion_callback(self):
        with tempfile.TemporaryDirectory() as directory:
            task = DownloadTask(
                song_id="qq:001MID",
                name="歌曲",
                artist="歌手",
                album="专辑",
                url="https://audio.example/missing.flac",
                file_path=str(Path(directory) / "song.flac"),
                platform="qq",
                source_id="001MID",
            )
            completed = Mock()
            worker = DownloadWorker(task, on_complete=completed)

            with patch(
                "src.downloader.requests.get",
                side_effect=requests.ConnectionError("offline"),
            ):
                worker.run()

            self.assertEqual(task.status, DownloadStatus.FAILED)
            self.assertIn("offline", task.error)
            completed.assert_called_once_with(task)

    def test_progress_callback_is_throttled_for_many_fast_chunks(self):
        class FakeResponse:
            status_code = 200
            headers = {"Content-Length": str(256 * 1024)}

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                return False

            def raise_for_status(self):
                return None

            def iter_content(self, chunk_size):
                self.chunk_size = chunk_size
                yield from [b"x" * 1024] * 256

        with tempfile.TemporaryDirectory() as directory:
            task = DownloadTask(
                song_id="fast-download",
                name="歌曲",
                artist="歌手",
                album="专辑",
                url="https://audio.example/song.mp3",
                file_path=str(Path(directory) / "song.mp3"),
            )
            progress_updates = []
            response = FakeResponse()
            worker = DownloadWorker(
                task,
                on_progress=lambda current: progress_updates.append(
                    current.downloaded
                ),
            )

            with patch("src.downloader.requests.get", return_value=response):
                worker.run()

            self.assertEqual(response.chunk_size, 65536)
            self.assertLessEqual(len(progress_updates), 3)
            self.assertEqual(task.status, DownloadStatus.COMPLETED)
            self.assertEqual(task.downloaded, 256 * 1024)

    def test_stop_while_paused_notifies_completion_callback(self):
        class FakeResponse:
            status_code = 200
            headers = {"Content-Length": "1024"}

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                return False

            def raise_for_status(self):
                return None

            def iter_content(self, chunk_size):
                yield b"x" * 1024

        with tempfile.TemporaryDirectory() as directory:
            task = DownloadTask(
                song_id="paused-download",
                name="歌曲",
                artist="歌手",
                album="专辑",
                url="https://audio.example/song.mp3",
                file_path=str(Path(directory) / "song.mp3"),
            )
            completed = Mock()
            worker = DownloadWorker(task, on_complete=completed)
            worker.pause()

            with patch(
                "src.downloader.requests.get", return_value=FakeResponse()
            ):
                thread = threading.Thread(target=worker.run)
                thread.start()
                worker.stop()
                thread.join(timeout=2)

            self.assertFalse(thread.is_alive())
            self.assertEqual(task.status, DownloadStatus.FAILED)
            self.assertEqual(task.error, "Cancelled")
            completed.assert_called_once_with(task)


if __name__ == "__main__":
    unittest.main()
