import unittest
from unittest.mock import Mock, patch

import requests

from src.chksz_api import (
    ChKSzAPIError,
    ChKSzClient,
    QuotaSnapshot,
    download_cover,
)


class FakeResponse:
    def __init__(self, status_code=200, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {"code": 200, "data": {}}
        self.headers = headers or {}

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class FakeTime:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class ChKSzClientTests(unittest.TestCase):
    def make_client(self, request_get, *, fake_time=None, interval=0):
        fake_time = fake_time or FakeTime()
        return ChKSzClient(
            "chksz_test_key",
            request_get=request_get,
            min_request_interval=interval,
            sleeper=fake_time.sleep,
            clock=fake_time.monotonic,
        )

    def test_rejects_invalid_api_key(self):
        with self.assertRaisesRegex(ValueError, "chksz_"):
            ChKSzClient("invalid", min_request_interval=0)

    def test_all_netease_endpoints_use_new_domain_and_api_key(self):
        cases = [
            ("search_songs", ("陈奕迅",), "163_search", {"keyword": "陈奕迅", "limit": 30, "offset": 0}),
            ("get_playlist", ("5202687076",), "163_playlist", {"id": "5202687076"}),
            ("get_music_info", ("2034742057", "lossless"), "163_music", {"id": "2034742057", "level": "lossless", "type": "json"}),
            ("get_lyric", ("2034742057",), "163_lyric", {"id": "2034742057"}),
        ]

        for method_name, args, path, expected_params in cases:
            with self.subTest(method=method_name):
                request_get = Mock(return_value=FakeResponse())
                client = self.make_client(request_get)

                getattr(client, method_name)(*args)

                request_get.assert_called_once()
                call = request_get.call_args
                self.assertEqual(call.args[0], f"https://api.chksz.com/api/{path}")
                self.assertEqual(call.kwargs["params"]["apikey"], "chksz_test_key")
                for key, value in expected_params.items():
                    self.assertEqual(call.kwargs["params"][key], value)

    def test_uses_api_error_message_for_401(self):
        request_get = Mock(
            return_value=FakeResponse(
                401, {"code": 401, "msg": "个人 API Key 已失效"}
            )
        )
        client = self.make_client(request_get)

        with self.assertRaises(ChKSzAPIError) as caught:
            client.get_playlist("1")

        self.assertEqual(caught.exception.status_code, 401)
        self.assertIn("个人 API Key 已失效", str(caught.exception))
        self.assertNotIn("chksz_test_key", str(caught.exception))

    def test_qq_music_uses_mid_and_native_size(self):
        request_get = Mock(return_value=FakeResponse())
        client = self.make_client(request_get)

        client.get_qq_music("001MID", "flac")

        call = request_get.call_args
        self.assertEqual(
            call.args[0], "https://api.chksz.com/api/qq_music"
        )
        self.assertEqual(
            call.kwargs["params"],
            {
                "mid": "001MID",
                "size": "flac",
                "apikey": "chksz_test_key",
            },
        )

    def test_qq_search_uses_msg_and_result_limit(self):
        request_get = Mock(return_value=FakeResponse())
        client = self.make_client(request_get)

        client.search_qq_songs("晴天", limit=12)

        call = request_get.call_args
        self.assertEqual(
            call.args[0], "https://api.chksz.com/api/qq_music"
        )
        self.assertEqual(
            call.kwargs["params"],
            {
                "msg": "晴天",
                "num": 12,
                "type": "json",
                "apikey": "chksz_test_key",
            },
        )

    def test_business_error_is_not_accepted_just_because_data_exists(self):
        request_get = Mock(
            return_value=FakeResponse(
                200, {"code": 402, "msg": "今日额度已耗尽", "data": {}}
            )
        )
        client = self.make_client(request_get)

        with self.assertRaisesRegex(ChKSzAPIError, "今日额度已耗尽"):
            client.get_playlist("1")

    def test_cover_download_does_not_forward_api_key(self):
        response = Mock(content=b"cover")
        with patch("src.chksz_api.requests.get", return_value=response) as get:
            self.assertEqual(download_cover("https://img.example/cover.jpg"), b"cover")

        get.assert_called_once_with("https://img.example/cover.jpg", timeout=15)

    def test_network_error_does_not_expose_api_key(self):
        request_get = Mock(
            side_effect=requests.ConnectionError(
                "failed https://example.invalid?apikey=chksz_test_key"
            )
        )
        client = self.make_client(request_get)

        with self.assertRaises(ChKSzAPIError) as caught:
            client.get_playlist("1")

        self.assertIn("ConnectionError", str(caught.exception))
        self.assertNotIn("chksz_test_key", str(caught.exception))

    def test_parses_quota_headers(self):
        request_get = Mock(
            return_value=FakeResponse(
                headers={
                    "X-RateLimit-Limit": "20",
                    "X-Quota-Free-Remaining": "37",
                    "X-Quota-Paid-Remaining": "120",
                }
            )
        )
        client = self.make_client(request_get)

        client.get_playlist("1")

        self.assertEqual(client.last_quota, QuotaSnapshot(20, 37, 120))

    def test_rate_limiter_spaces_requests(self):
        fake_time = FakeTime()
        request_get = Mock(return_value=FakeResponse())
        client = self.make_client(request_get, fake_time=fake_time, interval=3)

        client.get_playlist("1")
        client.get_music_info("2")
        client.get_lyric("2")

        self.assertEqual(fake_time.sleeps, [3.0, 3.0])

    def test_global_backoff_delays_the_next_request(self):
        fake_time = FakeTime()
        request_get = Mock(return_value=FakeResponse())
        client = self.make_client(request_get, fake_time=fake_time)

        client._defer_requests(12)
        client.get_playlist("1")

        self.assertEqual(fake_time.sleeps, [12.0])

    def test_429_honors_retry_after_and_retries_once(self):
        fake_time = FakeTime()
        request_get = Mock(
            side_effect=[
                FakeResponse(
                    429,
                    {"code": 429, "msg": "请求过于频繁"},
                    {"Retry-After": "42"},
                ),
                FakeResponse(),
            ]
        )
        client = self.make_client(request_get, fake_time=fake_time)

        result = client.get_playlist("1")

        self.assertEqual(result["code"], 200)
        self.assertEqual(request_get.call_count, 2)
        self.assertEqual(fake_time.sleeps, [42.0])

    def test_429_is_not_retried_more_than_once(self):
        fake_time = FakeTime()
        response = FakeResponse(
            429,
            {"code": 429, "msg": "仍然受限"},
            {"Retry-After": "1"},
        )
        request_get = Mock(side_effect=[response, response])
        client = self.make_client(request_get, fake_time=fake_time)

        with self.assertRaisesRegex(ChKSzAPIError, "仍然受限"):
            client.get_playlist("1")

        self.assertEqual(request_get.call_count, 2)
        self.assertEqual(fake_time.sleeps, [1.0])

    def test_non_json_http_error_uses_status_message(self):
        request_get = Mock(
            return_value=FakeResponse(503, ValueError("not json"))
        )
        client = self.make_client(request_get)

        with self.assertRaisesRegex(ChKSzAPIError, "暂时不可用"):
            client.get_playlist("1")


if __name__ == "__main__":
    unittest.main()
