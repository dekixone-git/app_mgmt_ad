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


def test_data_dir_from_environment(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_data_dir_override", None)
    monkeypatch.setenv("ADADMIN_DATA_DIR", str(tmp_path / "data"))
    assert config.data_dir() == tmp_path / "data"


def test_data_dir_override_beats_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("ADADMIN_DATA_DIR", str(tmp_path / "env"))
    monkeypatch.setattr(config, "_data_dir_override", tmp_path / "override")
    assert config.data_dir() == tmp_path / "override"


def test_container_and_remote_setup_flags(monkeypatch):
    for name in ("ADADMIN_CONTAINER", "ADADMIN_SETUP_ALLOW_REMOTE"):
        monkeypatch.delenv(name, raising=False)
    assert config.is_container() is False
    assert config.allow_remote_setup() is False

    monkeypatch.setenv("ADADMIN_CONTAINER", "1")
    monkeypatch.setenv("ADADMIN_SETUP_ALLOW_REMOTE", "true")
    assert config.is_container() is True
    assert config.allow_remote_setup() is True

    monkeypatch.setenv("ADADMIN_CONTAINER", "0")
    monkeypatch.setenv("ADADMIN_SETUP_ALLOW_REMOTE", "no")
    assert config.is_container() is False
    assert config.allow_remote_setup() is False
