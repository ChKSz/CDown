"""QQ 音乐歌单接口客户端。

QQ 歌单只负责提供曲目元数据；音频地址、歌词和实际格式仍由 ChKSz
解析接口提供。这样主程序不需要保存 Cookie，也不会依赖 QQ 的直播放
地址。
"""

from typing import Any, Callable, Mapping

import requests


QQ_PLAYLIST_URL = (
    "https://i.y.qq.com/qzone-music/fcg-bin/"
    "fcg_ucc_getcdinfo_byids_cp.fcg"
)


class QQMusicAPIError(RuntimeError):
    """QQ 歌单响应或网络请求失败。"""


class QQMusicPlaylistClient:
    def __init__(
        self,
        *,
        request_get: Callable[..., Any] = requests.get,
        timeout: float = 30,
    ):
        self._request_get = request_get
        self._timeout = timeout

    def get_playlist(self, playlist_id: str) -> dict:
        playlist_id = str(playlist_id).strip()
        if not playlist_id:
            raise QQMusicAPIError("QQ 歌单 ID 不能为空")

        try:
            response = self._request_get(
                QQ_PLAYLIST_URL,
                params={
                    "disstid": playlist_id,
                    "format": "json",
                    "type": "1",
                    "json": "1",
                    "utf8": "1",
                    "onlysong": "0",
                },
                headers={
                    "Referer": "https://y.qq.com/",
                    "User-Agent": "Mozilla/5.0 CDown",
                },
                timeout=self._timeout,
            )
        except requests.RequestException as exc:
            # 不把完整 URL（以及未来可能加入的请求参数）暴露给用户。
            raise QQMusicAPIError(
                f"QQ 歌单网络请求失败（{exc.__class__.__name__}）"
            ) from exc

        status_code = int(getattr(response, "status_code", 200))
        if not 200 <= status_code < 300:
            raise QQMusicAPIError(f"QQ 歌单请求失败（HTTP {status_code}）")

        try:
            payload = response.json()
        except (TypeError, ValueError) as exc:
            raise QQMusicAPIError("QQ 歌单返回了无效的 JSON 响应") from exc
        if not isinstance(payload, dict):
            raise QQMusicAPIError("QQ 歌单返回格式无效")

        if payload.get("code") != 0 or payload.get("subcode") not in (None, 0):
            message = payload.get("msg") or payload.get("message") or "请求失败"
            raise QQMusicAPIError(f"QQ 歌单请求失败：{message}")

        cdlist = payload.get("cdlist")
        if (
            not isinstance(cdlist, list)
            or not cdlist
            or not isinstance(cdlist[0], dict)
        ):
            raise QQMusicAPIError("QQ 歌单响应缺少 cdlist")

        playlist = cdlist[0]
        songs = playlist.get("songlist")
        if not isinstance(songs, list):
            # 某些响应使用空 songlist；统一为可迭代的空列表，方便错误提示。
            songs = []

        tracks = [
            _normalize_track(song)
            for song in songs
            if isinstance(song, dict)
        ]
        tracks = [track for track in tracks if track["source_id"]]
        return {
            "playlist_name": str(playlist.get("dissname") or "QQ 歌单"),
            "creator": _creator_name(playlist),
            "cover_url": str(playlist.get("logo") or ""),
            "tracks": tracks,
            "platform": "qq",
            "source_id": playlist_id,
        }


def _normalize_track(song: Mapping[str, Any]) -> dict:
    mid = str(song.get("songmid") or song.get("mid") or "").strip()
    name = str(song.get("songname") or song.get("name") or "").strip()
    artists = song.get("singer")
    if not isinstance(artists, list):
        artists = []
    normalized_artists = [
        {"name": str(item.get("name") or "").strip()}
        for item in artists
        if isinstance(item, Mapping)
    ]
    if not normalized_artists:
        normalized_artists = [{"name": ""}]

    album_mid = str(song.get("albummid") or "").strip()
    album_name = str(song.get("albumname") or "").strip()
    interval = song.get("interval", song.get("duration", 0))
    try:
        duration = int(float(interval or 0))
    except (TypeError, ValueError):
        duration = 0
    # QQ 的 interval 通常是秒，兼容少数返回毫秒的镜像接口。
    if duration > 10000:
        duration //= 1000

    return {
        "id": f"qq:{mid}" if mid else "qq:",
        "source_id": mid,
        "platform": "qq",
        "name": name,
        "ar": normalized_artists,
        "al": {
            "name": album_name,
            "picUrl": _cover_url(album_mid),
        },
        "duration": duration,
    }


def _cover_url(album_mid: str) -> str:
    if not album_mid:
        return ""
    return (
        "https://y.gtimg.cn/music/photo_new/"
        f"T002R300x300M000{album_mid}.jpg"
    )


def _creator_name(playlist: Mapping[str, Any]) -> str:
    creator = playlist.get("creator")
    if isinstance(creator, Mapping):
        creator_name = creator.get("nick") or creator.get("nickname")
        if creator_name:
            return str(creator_name)
    return str(
        creator
        or playlist.get("nick")
        or playlist.get("nickname")
        or "Unknown"
    )
