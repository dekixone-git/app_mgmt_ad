import sys

import pytest

from app import ad_service, config


@pytest.fixture
def isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_data_dir_override", tmp_path)
    return tmp_path


@pytest.fixture
def fake_protector(monkeypatch):
    def protect(data: bytes) -> bytes:
        return b"enc:" + data[::-1]

    def unprotect(data: bytes) -> bytes:
        if not data.startswith(b"enc:"):
            raise ValueError("not protected by fake")
        return data[4:][::-1]

    monkeypatch.setattr(ad_service, "_protect", protect)
    monkeypatch.setattr(ad_service, "_unprotect", unprotect)


def test_save_and_load_roundtrip_without_plaintext_password(
        isolated_data_dir, fake_protector):
    ad_service.save_credentials("svc_adreset", "SvcSecret!9")
    raw = ad_service.service_path().read_text(encoding="utf-8")
    assert "SvcSecret!9" not in raw
    assert ad_service.is_configured() is True
    assert ad_service.current_username() == "svc_adreset"
    assert ad_service.load_credentials() == ("svc_adreset", "SvcSecret!9")


def test_unconfigured_service_account(isolated_data_dir, fake_protector):
    assert ad_service.is_configured() is False
    assert ad_service.current_username() is None
    with pytest.raises(ad_service.AdServiceError):
        ad_service.load_credentials()


@pytest.mark.parametrize("username,password", [
    ("", "SvcSecret!9"),
    ("   ", "SvcSecret!9"),
    ("svc_adreset", ""),
])
def test_save_rejects_empty_username_or_password(
        isolated_data_dir, fake_protector, username, password):
    with pytest.raises(ad_service.AdServiceError):
        ad_service.save_credentials(username, password)
    assert ad_service.service_path().exists() is False


def test_corrupt_json_is_reported_not_raised_as_other_error(
        isolated_data_dir, fake_protector):
    ad_service.service_path().write_text("{not json", encoding="utf-8")
    assert ad_service.is_configured() is False
    assert ad_service.current_username() is None
    with pytest.raises(ad_service.AdServiceError):
        ad_service.load_credentials()


def test_tampered_secret_fails_closed(isolated_data_dir, fake_protector):
    ad_service.save_credentials("svc_adreset", "SvcSecret!9")
    raw = ad_service.service_path().read_text(encoding="utf-8")
    tampered = raw.replace('"secret": "', '"secret": "AAAA')
    ad_service.service_path().write_text(tampered, encoding="utf-8")
    with pytest.raises(ad_service.AdServiceError):
        ad_service.load_credentials()
    assert ad_service.is_configured() is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI only")
def test_windows_dpapi_roundtrip_protects_secret():
    blob = ad_service._dpapi_protect(b"SvcSecret!9")
    assert b"SvcSecret!9" not in blob
    assert ad_service._dpapi_unprotect(blob) == b"SvcSecret!9"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI only")
def test_windows_dpapi_rejects_tampered_blob():
    with pytest.raises(ad_service.AdServiceError):
        ad_service._dpapi_unprotect(b"not-a-valid-dpapi-blob")
