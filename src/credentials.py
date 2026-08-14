import json
import os
import sys
from pathlib import Path
from typing import Optional, Union


API_KEY_ENV = "CHKSZ_API_KEY"


def get_app_data_dir() -> Path:
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parent.parent / "data"

    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "CDown"

    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        base_directory = (
            Path(local_app_data)
            if local_app_data
            else Path.home() / "AppData" / "Local"
        )
        return base_directory / "CDown"

    xdg_data_home = os.environ.get("XDG_DATA_HOME")
    base_directory = (
        Path(xdg_data_home)
        if xdg_data_home
        else Path.home() / ".local" / "share"
    )
    return base_directory / "CDown"


def get_default_secrets_file() -> Path:
    return get_app_data_dir() / "secrets.json"


def load_api_key(secrets_file: Optional[Union[str, Path]] = None) -> str:
    environment_key = os.environ.get(API_KEY_ENV, "").strip()
    if environment_key:
        return environment_key

    path = (
        Path(secrets_file)
        if secrets_file is not None
        else get_default_secrets_file()
    )
    try:
        with path.open("r", encoding="utf-8") as file:
            payload = json.load(file)
    except (OSError, ValueError, TypeError):
        return ""

    if not isinstance(payload, dict):
        return ""
    return str(payload.get("apikey", "")).strip()


def save_api_key(
    api_key: str, secrets_file: Optional[Union[str, Path]] = None
) -> None:
    path = (
        Path(secrets_file)
        if secrets_file is not None
        else get_default_secrets_file()
    )
    api_key = api_key.strip()
    path.parent.mkdir(parents=True, exist_ok=True)

    temporary_path = path.with_suffix(path.suffix + ".tmp")
    with temporary_path.open("w", encoding="utf-8") as file:
        json.dump({"apikey": api_key}, file, ensure_ascii=False, indent=2)
    os.replace(temporary_path, path)
