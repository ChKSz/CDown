import unittest
from unittest.mock import Mock

from main import (
    LyricWorker,
    MusicInfoWorker,
    PlaylistWorker,
    QQPlaylistWorker,
    SearchWorker,
)


class WorkerTests(unittest.TestCase):
    def test_playlist_worker_maps_successful_response(self):
        client = Mock()
        client.get_playlist.return_value = {
            "code": 200,
            "data": {
                "name": "测试歌单",
                "creator": {"nickname": "测试用户"},
                "coverImgUrl": "https://img.example/playlist.jpg",
                "tracks": [{"id": 1, "name": "测试歌曲"}],
            },
        }
        succeeded = Mock()
        failed = Mock()
        worker = PlaylistWorker(client, "123")
        worker.succeeded.connect(succeeded)
        worker.failed.connect(failed)

        worker.run()

        failed.assert_not_called()
        result = succeeded.call_args.args[0][0]
        self.assertEqual(result["playlist_name"], "测试歌单")
        self.assertEqual(result["creator"], "测试用户")
        self.assertEqual(result["tracks"][0]["id"], 1)
        client.get_playlist.assert_called_once_with("123")

    def test_playlist_worker_rejects_missing_tracks(self):
        client = Mock()
        client.get_playlist.return_value = {"code": 200, "data": {}}
        succeeded = Mock()
        failed = Mock()
        worker = PlaylistWorker(client, "123")
        worker.succeeded.connect(succeeded)
        worker.failed.connect(failed)

        worker.run()

        succeeded.assert_not_called()
        self.assertIn("tracks", failed.call_args.args[0])

    def test_music_info_worker_emits_data(self):
        client = Mock()
        client.get_music_info.return_value = {
            "code": 200,
            "data": {"url": "https://audio.example/song.flac", "size": 10},
        }
        succeeded = Mock()
        worker = MusicInfoWorker(client, "456", "lossless")
        worker.succeeded.connect(succeeded)

        worker.run()

        self.assertEqual(
            succeeded.call_args.args[0]["url"],
            "https://audio.example/song.flac",
        )
        client.get_music_info.assert_called_once_with("456", "lossless")

    def test_qq_playlist_worker_emits_normalized_playlist(self):
        client = Mock()
        client.get_playlist.return_value = {
            "playlist_name": "QQ 歌单",
            "tracks": [{"id": "qq:001MID"}],
            "platform": "qq",
        }
        succeeded = Mock()
        worker = QQPlaylistWorker(client, "123")
        worker.succeeded.connect(succeeded)

        worker.run()

        self.assertEqual(
            succeeded.call_args.args[0][0]["tracks"][0]["id"],
            "qq:001MID",
        )
        client.get_playlist.assert_called_once_with("123")

    def test_music_info_worker_dispatches_qq_mid_and_size(self):
        client = Mock()
        client.get_qq_music.return_value = {
            "code": 200,
            "data": {"url": "https://audio.example/song.flac"},
        }
        succeeded = Mock()
        worker = MusicInfoWorker(
            client,
            "qq:001MID",
            "master",
            platform="qq",
            source_id="001MID",
        )
        worker.succeeded.connect(succeeded)

        worker.run()

        client.get_qq_music.assert_called_once_with("001MID", "master")
        self.assertIn("url", succeeded.call_args.args[0])

    def test_music_info_worker_preserves_top_level_lyrics(self):
        client = Mock()
        client.get_qq_music.return_value = {
            "url": "https://audio.example/song.flac",
            "lrc": "[00:01.00]原文",
            "data": {"size": 10},
        }
        succeeded = Mock()
        worker = MusicInfoWorker(
            client,
            "qq:001MID",
            "flac",
            platform="qq",
            source_id="001MID",
        )
        worker.succeeded.connect(succeeded)

        worker.run()

        result = succeeded.call_args.args[0]
        self.assertEqual(result["url"], "https://audio.example/song.flac")
        self.assertEqual(result["lrc"], "[00:01.00]原文")

    def test_search_worker_normalizes_chksz_results(self):
        client = Mock()
        client.search_songs.return_value = {
            "code": 200,
            "data": {
                "songs": [
                    {
                        "id": 42,
                        "name": "单曲",
                        "artists": "歌手",
                        "album": "专辑",
                        "picUrl": "https://img.example/cover.jpg",
                    }
                ]
            },
        }
        succeeded = Mock()
        worker = SearchWorker(client, "单曲")
        worker.succeeded.connect(succeeded)

        worker.run()

        track = succeeded.call_args.args[0][0]["tracks"][0]
        self.assertEqual(track["id"], "42")
        self.assertEqual(track["ar"], [{"name": "歌手"}])
        self.assertEqual(track["al"]["name"], "专辑")
        client.search_songs.assert_called_once_with("单曲", limit=30, offset=0)

    def test_search_worker_uses_qq_search_for_qq_platform(self):
        client = Mock()
        client.search_qq_songs.return_value = {
            "code": 200,
            "msg": "success",
            "count": 1,
            "list": [
                {
                    "n": 1,
                    "name": "晴天",
                    "singer": "周杰伦",
                    "album": "叶惠美",
                    "mid": "0039MnYb0qxYhV",
                }
            ],
        }
        succeeded = Mock()
        worker = SearchWorker(client, "晴天", platform="qq")
        worker.succeeded.connect(succeeded)

        worker.run()

        result = succeeded.call_args.args[0][0]
        track = result["tracks"][0]
        self.assertEqual(result["platform"], "qq")
        self.assertEqual(track["id"], "qq:0039MnYb0qxYhV")
        self.assertEqual(track["source_id"], "0039MnYb0qxYhV")
        self.assertEqual(track["ar"], [{"name": "周杰伦"}])
        self.assertEqual(track["al"]["name"], "叶惠美")
        client.search_qq_songs.assert_called_once_with("晴天", limit=30)
        client.search_songs.assert_not_called()

    def test_lyric_worker_converts_client_error_to_empty_data(self):
        client = Mock()
        client.get_lyric.side_effect = RuntimeError("服务不可用")
        succeeded = Mock()
        failed = Mock()
        worker = LyricWorker(client, "789")
        worker.succeeded.connect(succeeded)
        worker.failed.connect(failed)

        worker.run()

        succeeded.assert_called_once_with({})
        failed.assert_called_once_with("服务不可用")


if __name__ == "__main__":
    unittest.main()
