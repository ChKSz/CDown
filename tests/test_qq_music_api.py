import unittest
from unittest.mock import Mock

import requests

from src.qq_music_api import (
    QQMusicAPIError,
    QQMusicPlaylistClient,
    QQ_PLAYLIST_URL,
)


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class QQMusicPlaylistClientTests(unittest.TestCase):
    def test_normalizes_playlist_and_tracks(self):
        payload = {
            "code": 0,
            "cdlist": [
                {
                    "dissname": "测试 QQ 歌单",
                    "nick": "创建者",
                    "logo": "https://img.example/playlist.jpg",
                    "songlist": [
                        {
                            "songmid": "001MID",
                            "songname": "歌曲一",
                            "singer": [{"name": "歌手甲"}],
                            "albumname": "专辑一",
                            "albummid": "ALBUM1",
                            "interval": 180,
                        }
                    ],
                }
            ],
        }
        request_get = Mock(return_value=FakeResponse(payload))
        client = QQMusicPlaylistClient(request_get=request_get)

        result = client.get_playlist("7799808010")

        self.assertEqual(result["playlist_name"], "测试 QQ 歌单")
        self.assertEqual(result["creator"], "创建者")
        self.assertEqual(result["platform"], "qq")
        self.assertEqual(
            result["tracks"][0],
            {
                "id": "qq:001MID",
                "source_id": "001MID",
                "platform": "qq",
                "name": "歌曲一",
                "ar": [{"name": "歌手甲"}],
                "al": {
                    "name": "专辑一",
                    "picUrl": (
                        "https://y.gtimg.cn/music/photo_new/"
                        "T002R300x300M000ALBUM1.jpg"
                    ),
                },
                "duration": 180,
            },
        )
        call = request_get.call_args
        self.assertEqual(call.args[0], QQ_PLAYLIST_URL)
        self.assertEqual(call.kwargs["params"]["disstid"], "7799808010")
        self.assertEqual(call.kwargs["params"]["onlysong"], "0")
        self.assertEqual(call.kwargs["timeout"], 30)

    def test_rejects_business_error_and_empty_cdlist(self):
        for payload in (
            {"code": 1, "msg": "歌单不存在"},
            {"code": 0, "subcode": 1, "msg": "invalid referer"},
            {"code": 0, "cdlist": []},
        ):
            with self.subTest(payload=payload):
                client = QQMusicPlaylistClient(
                    request_get=Mock(return_value=FakeResponse(payload))
                )
                with self.assertRaises(QQMusicAPIError):
                    client.get_playlist("1")

    def test_rejects_invalid_json_and_http_error(self):
        cases = [
            FakeResponse(ValueError("invalid")),
            FakeResponse({}, status_code=503),
        ]
        for response in cases:
            with self.subTest(status=response.status_code):
                client = QQMusicPlaylistClient(
                    request_get=Mock(return_value=response)
                )
                with self.assertRaises(QQMusicAPIError):
                    client.get_playlist("1")

    def test_network_error_does_not_repeat_full_url(self):
        request_get = Mock(
            side_effect=requests.ConnectionError(
                "failed https://example.invalid/?secret=value"
            )
        )
        client = QQMusicPlaylistClient(request_get=request_get)

        with self.assertRaises(QQMusicAPIError) as caught:
            client.get_playlist("1")

        self.assertIn("ConnectionError", str(caught.exception))
        self.assertNotIn("secret=value", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
