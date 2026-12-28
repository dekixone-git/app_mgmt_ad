# tests/test_config.py
from pathlib import Path
from app import config


def test_defaults_and_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_data_dir_override", tmp_path)
    assert config.load_config() is None
    assert config.is_configured() is False
    assert config.DEFAULTS["dc_host"] == "10.2.7.2"
    assert config.DEFAULTS["ldaps_port"] == 636
    assert config.DEFAULTS["session_timeout_min"] == 15
    assert config.DEFAULTS["ldaps_verify"] == "full"

    cfg = dict(config.DEFAULTS, base_dn="DC=corp,DC=local", http_port=8081)
    config.save_config(cfg)
    assert config.load_config() == cfg
    assert config.is_configured() is True
    assert config.config_path() == tmp_path / "config.json"


def test_corrupt_config_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_data_dir_override", tmp_path)
    tmp_path.joinpath("config.json").write_text("{not json", encoding="utf-8")
    assert config.load_config() is None
