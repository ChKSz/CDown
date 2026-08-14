import os
import re
from collections.abc import Mapping, Sequence
from typing import Any, Optional
from mutagen.flac import FLAC, Picture
from mutagen.mp3 import MP3
from mutagen.id3 import ID3, APIC, TXXX, USLT, TIT2, TPE1, TALB
from mutagen.mp4 import MP4
from mutagen import File as MutagenFile


PRIMARY_LYRIC_KEYS = ("lrc", "lyric", "lyrics", "lyricText")
TRANSLATED_LYRIC_KEYS = (
    "tlyric",
    "trans",
    "translation",
    "translatedLyric",
)
NESTED_TEXT_KEYS = ("lyric", "lrc", "text", "content", "value")
LRC_TIMESTAMP_RE = re.compile(
    r"\[(\d{1,3}:\d{2}(?:[.:]\d{1,3})?)\]"
)


def extract_lyrics(payload: Any) -> tuple[str, str]:
    """Extract original and translated lyrics from common API payload shapes."""
    if not isinstance(payload, Mapping):
        return "", ""

    sources = [payload]
    for key in ("data", "song", "info"):
        nested = payload.get(key)
        if isinstance(nested, Mapping):
            sources.append(nested)

    return (
        _first_lyric_text(sources, PRIMARY_LYRIC_KEYS),
        _first_lyric_text(sources, TRANSLATED_LYRIC_KEYS),
    )


def _first_lyric_text(
    sources: Sequence[Mapping], keys: Sequence[str]
) -> str:
    for source in sources:
        for key in keys:
            text = _coerce_lyric_text(source.get(key))
            if text:
                return text
    return ""


def _coerce_lyric_text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, Mapping):
        for key in NESTED_TEXT_KEYS:
            text = _coerce_lyric_text(value.get(key))
            if text:
                return text
        return ""
    if isinstance(value, Sequence) and not isinstance(
        value, (bytes, bytearray)
    ):
        lines = [_coerce_lyric_text(item) for item in value]
        return "\n".join(line for line in lines if line)
    return ""


def parse_lrc_to_uslt(lrc_text: str) -> str:
    if not lrc_text:
        return ""
    lines = lrc_text.strip().replace("\r\n", "\n").split("\n")
    cleaned = []
    for line in lines:
        cleaned.append(
            re.sub(r"(?:\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\])+\s*", "", line)
        )
    return "\n".join(cleaned)


def merge_lrc_translations(lrc_text: str, tlyric_text: str) -> str:
    """Merge original and translated LRC lines by their timestamp."""
    original = (lrc_text or "").strip()
    translated = (tlyric_text or "").strip()
    if not original:
        return translated
    if not translated:
        return original

    translations = {}
    for line in translated.replace("\r\n", "\n").split("\n"):
        matches = LRC_TIMESTAMP_RE.findall(line)
        if not matches:
            continue
        text = LRC_TIMESTAMP_RE.sub("", line).strip()
        for timestamp in matches:
            translations[timestamp] = text

    merged_lines = []
    for line in original.replace("\r\n", "\n").split("\n"):
        matches = LRC_TIMESTAMP_RE.findall(line)
        if not matches:
            merged_lines.append(line)
            continue

        translation = next(
            (translations.get(timestamp, "") for timestamp in matches), ""
        )
        if translation:
            timestamps = "".join(f"[{timestamp}]" for timestamp in matches)
            original_text = LRC_TIMESTAMP_RE.sub("", line).strip()
            bilingual_text = (
                f"{original_text}({translation})"
                if original_text
                else translation
            )
            line = timestamps + bilingual_text
        merged_lines.append(line)
    return "\n".join(merged_lines).strip()


def _prepare_lyrics(
    lrc_text: Optional[str], tlyric_text: Optional[str]
) -> tuple[str, str]:
    original = (lrc_text or "").strip()
    translated = (tlyric_text or "").strip()
    if not original and not translated:
        return "", ""

    synced = merge_lrc_translations(original, translated)

    plain_parts = []
    if original:
        plain_parts.append(parse_lrc_to_uslt(original))
    if translated:
        if plain_parts:
            plain_parts.append("--- Translation ---")
        plain_parts.append(parse_lrc_to_uslt(translated))
    return synced, "\n\n".join(plain_parts)


def embed_metadata(
    file_path: str,
    name: str,
    artist: str,
    album: str,
    cover_data: Optional[bytes] = None,
    lrc_text: Optional[str] = None,
    tlyric_text: Optional[str] = None,
):
    ext = os.path.splitext(file_path)[1].lower()

    if ext == ".flac":
        _embed_flac(file_path, name, artist, album, cover_data, lrc_text, tlyric_text)
    elif ext == ".mp3":
        _embed_mp3(file_path, name, artist, album, cover_data, lrc_text, tlyric_text)
    elif ext in (".m4a", ".mp4"):
        _embed_m4a(file_path, name, artist, album, cover_data, lrc_text, tlyric_text)
    else:
        audio = MutagenFile(file_path)
        if audio is not None:
            audio["title"] = name
            audio["artist"] = artist
            audio["album"] = album
            synced_lyrics, plain_lyrics = _prepare_lyrics(
                lrc_text, tlyric_text
            )
            if synced_lyrics:
                audio["lyrics"] = synced_lyrics
                audio["unsyncedlyrics"] = plain_lyrics
            audio.save()


def _embed_flac(
    file_path: str,
    name: str,
    artist: str,
    album: str,
    cover_data: Optional[bytes] = None,
    lrc_text: Optional[str] = None,
    tlyric_text: Optional[str] = None,
):
    audio = FLAC(file_path)
    audio["title"] = name
    audio["artist"] = artist
    audio["album"] = album

    synced_lyrics, plain_lyrics = _prepare_lyrics(lrc_text, tlyric_text)
    if synced_lyrics:
        # Keep both synchronized LRC and plain text for different players.
        audio["lyrics"] = synced_lyrics
        audio["syncedlyrics"] = synced_lyrics
        audio["unsyncedlyrics"] = plain_lyrics

    if cover_data:
        pic = Picture()
        pic.type = 3
        pic.mime = "image/jpeg"
        pic.desc = "Cover"
        pic.data = cover_data
        audio.clear_pictures()
        audio.add_picture(pic)

    audio.save()


def _embed_mp3(
    file_path: str,
    name: str,
    artist: str,
    album: str,
    cover_data: Optional[bytes] = None,
    lrc_text: Optional[str] = None,
    tlyric_text: Optional[str] = None,
):
    try:
        audio = ID3(file_path)
    except Exception:
        audio = ID3()

    audio["TIT2"] = TIT2(encoding=3, text=name)
    audio["TPE1"] = TPE1(encoding=3, text=artist)
    audio["TALB"] = TALB(encoding=3, text=album)

    synced_lyrics, plain_lyrics = _prepare_lyrics(lrc_text, tlyric_text)
    if synced_lyrics:
        audio.delall("USLT")
        audio.delall("TXXX:SYNCEDLYRICS")
        audio.add(
            USLT(
                encoding=3,
                lang="eng",
                desc="",
                text=plain_lyrics,
            )
        )
        audio.add(
            USLT(
                encoding=3,
                lang="eng",
                desc="LRC",
                text=synced_lyrics,
            )
        )
        audio.add(
            TXXX(
                encoding=3,
                desc="SYNCEDLYRICS",
                text=[synced_lyrics],
            )
        )

    if cover_data:
        audio["APIC"] = APIC(
            encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover_data
        )

    audio.save(file_path)


def _embed_m4a(
    file_path: str,
    name: str,
    artist: str,
    album: str,
    cover_data: Optional[bytes] = None,
    lrc_text: Optional[str] = None,
    tlyric_text: Optional[str] = None,
):
    audio = MP4(file_path)
    audio["\xa9nam"] = name
    audio["\xa9ART"] = artist
    audio["\xa9alb"] = album

    synced_lyrics, _ = _prepare_lyrics(lrc_text, tlyric_text)
    if synced_lyrics:
        audio["\xa9lyr"] = synced_lyrics

    if cover_data:
        from mutagen.mp4 import MP4Cover

        audio["covr"] = [MP4Cover(cover_data, imageformat=MP4Cover.FORMAT_JPEG)]

    audio.save()
