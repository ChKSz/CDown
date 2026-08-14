import tempfile
import unittest
from pathlib import Path

from src.downloader import DownloadTask
from src.progress_db import ProgressDB


class ProgressDBTests(unittest.TestCase):
    def test_persists_platform_source_and_namespaced_id(self):
        with tempfile.TemporaryDirectory() as directory:
            database = ProgressDB(str(Path(directory) / "progress.db"))
            task = DownloadTask(
                song_id="qq:001MID",
                source_id="001MID",
                platform="qq",
                name="歌曲",
                artist="歌手",
                album="专辑",
                url="https://audio.example/song.flac",
                file_path=str(Path(directory) / "song.flac"),
            )

            database.save_task(task)
            saved = database.get_task("qq:001MID")

            self.assertEqual(saved["song_id"], "qq:001MID")
            self.assertEqual(saved["source_id"], "001MID")
            self.assertEqual(saved["platform"], "qq")


if __name__ == "__main__":
    unittest.main()
