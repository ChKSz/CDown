import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from mutagen.id3 import ID3

from src.metadata import (
    embed_metadata,
    extract_lyrics,
    merge_lrc_translations,
    parse_lrc_to_uslt,
)


class MetadataDispatchTests(unittest.TestCase):
    def test_extract_lyrics_accepts_top_level_and_nested_shapes(self):
        lrc, tlyric = extract_lyrics(
            {
                "lrc": {"lyric": "[00:01.00]原文"},
                "data": {"url": "https://audio.example/song.flac"},
                "tlyric": {"text": "[00:01.00]翻译"},
            }
        )

        self.assertEqual(lrc, "[00:01.00]原文")
        self.assertEqual(tlyric, "[00:01.00]翻译")

    def test_parse_lrc_removes_multiple_timestamp_formats(self):
        self.assertEqual(
            parse_lrc_to_uslt("[00:01.00][00:02:03]歌词\r\n下一行"),
            "歌词\n下一行",
        )

    def test_merge_lrc_translations_by_timestamp(self):
        merged = merge_lrc_translations(
            "[00:01.00]Hello\n[00:02.00]Only English",
            "[by:translator]\n[00:01.00]你好",
        )

        self.assertEqual(
            merged,
            "[00:01.00]Hello(你好)\n[00:02.00]Only English",
        )

    def test_flac_download_uses_flac_metadata_embedding(self):
        with patch("src.metadata._embed_flac") as embed:
            embed_metadata(
                "song.flac",
                "歌曲",
                "歌手",
                "专辑",
                cover_data=b"cover",
                lrc_text="歌词",
            )

        embed.assert_called_once_with(
            "song.flac", "歌曲", "歌手", "专辑", b"cover", "歌词", None
        )

    def test_flac_contains_synced_and_plain_lyric_fields(self):
        class FakeFlac(dict):
            def clear_pictures(self):
                return None

            def add_picture(self, picture):
                return None

            def save(self):
                self.saved = True

        audio = FakeFlac()
        with patch("src.metadata.FLAC", return_value=audio):
            embed_metadata(
                "song.flac",
                "歌曲",
                "歌手",
                "专辑",
                lrc_text="[00:01.00]原文",
                tlyric_text="[00:01.00]翻译",
            )

        self.assertIn("[00:01.00]原文(翻译)", audio["lyrics"])
        self.assertEqual(audio["lyrics"], audio["syncedlyrics"])
        self.assertNotIn("[00:01.00]", audio["unsyncedlyrics"])
        self.assertTrue(audio.saved)

    def test_mp3_download_uses_mp3_metadata_embedding(self):
        with patch("src.metadata._embed_mp3") as embed:
            embed_metadata(
                "song.mp3",
                "歌曲",
                "歌手",
                "专辑",
                cover_data=b"cover",
                lrc_text="歌词",
                tlyric_text="翻译",
            )

        embed.assert_called_once_with(
            "song.mp3", "歌曲", "歌手", "专辑", b"cover", "歌词", "翻译"
        )

    def test_mp3_file_contains_plain_and_lrc_lyrics(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "song.mp3"
            embed_metadata(
                str(path),
                "歌曲",
                "歌手",
                "专辑",
                lrc_text="[00:01.00]原文",
                tlyric_text="[00:01.00]翻译",
            )

            tags = ID3(str(path))
            uslt_frames = tags.getall("USLT")
            self.assertEqual(len(uslt_frames), 2)
            self.assertTrue(any("原文" in frame.text for frame in uslt_frames))
            self.assertTrue(any("[00:01.00]" in frame.text for frame in uslt_frames))
            self.assertIsNotNone(tags.getall("TXXX:SYNCEDLYRICS"))


if __name__ == "__main__":
    unittest.main()
