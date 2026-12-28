import json
import sys
from pathlib import Path

DEFAULTS = {
    "dc_host": "10.2.7.2",
    "ldaps_port": 636,
    "base_dn": "",
    "http_port": 8080,
    "session_timeout_min": 15,
    "ldaps_verify": "full",
}

_data_dir_override = None


def data_dir() -> Path:
    if _data_dir_override is not None:
        return Path(_data_dir_override)
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def resource_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


def config_path() -> Path:
    return data_dir() / "config.json"


def load_config() -> dict | None:
    path = config_path()
    if not path.is_file():
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return None
    if not isinstance(data, dict):
        return None
    cfg = dict(DEFAULTS)
    cfg.update(data)
    return cfg


def save_config(cfg: dict) -> None:
    config_path().write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def is_configured() -> bool:
    return load_config() is not None
