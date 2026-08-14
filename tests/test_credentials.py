import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import src.credentials as credentials
from src.credentials import (
    API_KEY_ENV,
    get_app_data_dir,
    get_default_secrets_file,
    load_api_key,
    save_api_key,
)


class CredentialTests(unittest.TestCase):
    def test_environment_key_takes_precedence(self):
        with tempfile.TemporaryDirectory() as directory:
            secrets_file = Path(directory) / "secrets.json"
            secrets_file.write_text(
                json.dumps({"apikey": "chksz_file"}), encoding="utf-8"
            )
            with patch.dict(os.environ, {API_KEY_ENV: "chksz_environment"}):
                self.assertEqual(
                    load_api_key(secrets_file), "chksz_environment"
                )

    def test_saves_and_loads_local_key(self):
        with tempfile.TemporaryDirectory() as directory:
            secrets_file = Path(directory) / "nested" / "secrets.json"
            with patch.dict(os.environ, {}, clear=True):
                save_api_key("  chksz_local  ", secrets_file)
                self.assertEqual(load_api_key(secrets_file), "chksz_local")
                self.assertFalse(Path(f"{secrets_file}.tmp").exists())

    def test_missing_or_invalid_file_returns_empty_string(self):
        with tempfile.TemporaryDirectory() as directory:
            secrets_file = Path(directory) / "secrets.json"
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(load_api_key(secrets_file), "")
                secrets_file.write_text("not json", encoding="utf-8")
                self.assertEqual(load_api_key(secrets_file), "")

    def test_frozen_app_uses_local_app_data(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(credentials.sys, "frozen", True, create=True):
                with patch.object(credentials.sys, "platform", "win32"):
                    with patch.object(credentials.os, "name", "nt"):
                        with patch.dict(
                            os.environ, {"LOCALAPPDATA": directory}
                        ):
                            self.assertEqual(
                                get_default_secrets_file(),
                                Path(directory) / "CDown" / "secrets.json",
                            )

    def test_frozen_macos_app_uses_application_support(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(credentials.sys, "frozen", True, create=True):
                with patch.object(credentials.sys, "platform", "darwin"):
                    with patch.object(
                        credentials.Path, "home", return_value=Path(directory)
                    ):
                        self.assertEqual(
                            get_app_data_dir(),
                            Path(directory)
                            / "Library"
                            / "Application Support"
                            / "CDown",
                        )


if __name__ == "__main__":
    unittest.main()
