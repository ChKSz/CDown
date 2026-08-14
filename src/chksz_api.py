import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

import requests


BASE_URL = "https://api.chksz.com/api"
DEFAULT_RATE_LIMIT = 20
DEFAULT_REQUEST_INTERVAL = 60 / DEFAULT_RATE_LIMIT


@dataclass(frozen=True)
class QuotaSnapshot:
    rate_limit: Optional[int] = None
    free_remaining: Optional[int] = None
    paid_remaining: Optional[int] = None

    @classmethod
    def from_headers(cls, headers: Mapping[str, str]) -> "QuotaSnapshot":
        return cls(
            rate_limit=_parse_int(headers.get("X-RateLimit-Limit")),
            free_remaining=_parse_int(headers.get("X-Quota-Free-Remaining")),
            paid_remaining=_parse_int(headers.get("X-Quota-Paid-Remaining")),
        )


class ChKSzAPIError(RuntimeError):
    def __init__(
        self,
        status_code: Optional[int],
        message: str,
        *,
        retry_after: Optional[float] = None,
        quota: Optional[QuotaSnapshot] = None,
    ):
        self.status_code = status_code
        self.message = message
        self.retry_after = retry_after
        self.quota = quota
        prefix = f"ChKSz API {status_code}" if status_code else "ChKSz API"
        super().__init__(f"{prefix}: {message}")


class ChKSzClient:
    """Thread-safe client for authenticated NetEase and QQ Music APIs."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = BASE_URL,
        timeout: float = 30,
        min_request_interval: float = DEFAULT_REQUEST_INTERVAL,
        request_get: Callable[..., Any] = requests.get,
        sleeper: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        api_key = api_key.strip()
        if not api_key.startswith("chksz_") or len(api_key) <= len("chksz_"):
            raise ValueError("API Key 格式无效，应以 chksz_ 开头")
        if min_request_interval < 0:
            raise ValueError("请求间隔不能小于 0")

        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._min_request_interval = min_request_interval
        self._request_get = request_get
        self._sleeper = sleeper
        self._clock = clock
        self._rate_lock = threading.Lock()
        self._quota_lock = threading.Lock()
        self._next_request_at = 0.0
        self._blocked_until = 0.0
        self._last_quota = QuotaSnapshot()

    @property
    def last_quota(self) -> QuotaSnapshot:
        with self._quota_lock:
            return self._last_quota

    def search_songs(self, keyword: str, limit: int = 30, offset: int = 0) -> dict:
        return self._get_json(
            "163_search", keyword=keyword, limit=limit, offset=offset
        )

    def search_qq_songs(self, keyword: str, limit: int = 30) -> dict:
        return self._get_json(
            "qq_music", msg=keyword, num=limit, type="json"
        )

    def get_playlist(self, playlist_id: str) -> dict:
        return self._get_json("163_playlist", id=playlist_id)

    def get_music_info(self, song_id: str, level: str = "jymaster") -> dict:
        return self._get_json(
            "163_music", id=song_id, level=level, type="json"
        )

    def get_lyric(self, song_id: str) -> dict:
        return self._get_json("163_lyric", id=song_id)

    def get_qq_music(self, mid: str, size: str = "flac") -> dict:
        """Resolve a QQ Music song through ChKSz.

        QQ uses its native ``size`` values (``128k``, ``320k``, ``flac``,
        ``hires`` and ``master``), unlike NetEase's ``level`` parameter.
        """
        return self._get_json("qq_music", mid=mid, size=size)

    def _get_json(self, path: str, **params: Any) -> dict:
        request_params = dict(params)
        request_params["apikey"] = self._api_key

        for attempt in range(2):
            self._wait_for_request_slot()
            try:
                response = self._request_get(
                    f"{self._base_url}/{path}",
                    params=request_params,
                    timeout=self._timeout,
                )
            except requests.RequestException as exc:
                # requests exceptions may contain the full URL, including the Key.
                raise ChKSzAPIError(
                    None, f"网络请求失败（{exc.__class__.__name__}）"
                ) from exc

            quota = QuotaSnapshot.from_headers(response.headers)
            with self._quota_lock:
                self._last_quota = quota

            payload = _read_json_object(response)
            retry_after = _parse_retry_after(response.headers.get("Retry-After"))

            if response.status_code == 429 and attempt == 0:
                self._defer_requests(
                    retry_after
                    if retry_after is not None
                    else self._min_request_interval
                )
                continue

            if not 200 <= response.status_code < 300:
                raise ChKSzAPIError(
                    response.status_code,
                    _error_message(response.status_code, payload),
                    retry_after=retry_after,
                    quota=quota,
                )

            business_code = payload.get("code")
            if business_code is not None and business_code != 200:
                raise ChKSzAPIError(
                    response.status_code,
                    str(payload.get("msg") or "业务请求失败"),
                    quota=quota,
                )

            return payload

        raise AssertionError("unreachable")

    def _wait_for_request_slot(self) -> None:
        while True:
            with self._rate_lock:
                now = self._clock()
                ready_at = max(self._next_request_at, self._blocked_until)
                wait_seconds = ready_at - now
                if wait_seconds <= 0:
                    self._next_request_at = now + self._min_request_interval
                    return
            self._sleeper(wait_seconds)

    def _defer_requests(self, delay: float) -> None:
        with self._rate_lock:
            self._blocked_until = max(
                self._blocked_until, self._clock() + max(0.0, delay)
            )


def download_cover(url: str) -> Optional[bytes]:
    """Download a third-party cover without forwarding the ChKSz API Key."""
    try:
        response = requests.get(url, timeout=15)
        response.raise_for_status()
        return response.content
    except requests.RequestException:
        return None


def _read_json_object(response: Any) -> dict:
    try:
        payload = response.json()
    except ValueError as exc:
        if not 200 <= response.status_code < 300:
            return {}
        raise ChKSzAPIError(
            response.status_code,
            "服务返回了无效的 JSON 响应",
            quota=QuotaSnapshot.from_headers(response.headers),
        ) from exc
    if not isinstance(payload, dict):
        if not 200 <= response.status_code < 300:
            return {}
        raise ChKSzAPIError(
            response.status_code,
            "服务返回了非对象 JSON 响应",
            quota=QuotaSnapshot.from_headers(response.headers),
        )
    return payload


def _error_message(status_code: int, payload: Mapping[str, Any]) -> str:
    message = payload.get("msg") or payload.get("message") or payload.get("error")
    if message:
        return str(message)
    defaults = {
        400: "请求参数缺失或格式错误",
        401: "API Key 缺失、无效或登录已失效",
        402: "免费和付费额度均已用尽",
        403: "用户、API Key 或 IP 已被封禁",
        404: "接口路径或资源不存在",
        429: "请求过于频繁",
        503: "API 已停用或音乐服务暂时不可用",
    }
    return defaults.get(status_code, "请求失败")


def _parse_int(value: Optional[str]) -> Optional[int]:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _parse_retry_after(value: Optional[str]) -> Optional[float]:
    try:
        return max(0.0, float(value)) if value is not None else None
    except (TypeError, ValueError):
        return None
