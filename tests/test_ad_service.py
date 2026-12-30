import base64
import json
import sys

import pytest
from cryptography.fernet import Fernet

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


def test_save_records_scheme(isolated_data_dir, fake_protector):
    ad_service.save_credentials("svc_adreset", "SvcSecret!9")
    payload = json.loads(ad_service.service_path().read_text(encoding="utf-8"))
    expected = "dpapi" if sys.platform == "win32" else "fernet"
    assert payload["scheme"] == expected


def test_fernet_roundtrip_uses_magic_and_hides_plaintext(monkeypatch):
    monkeypatch.setenv("ADADMIN_SERVICE_KEY", Fernet.generate_key().decode())
    token = ad_service._fernet_protect(b"SvcSecret!9")
    assert token.startswith(ad_service._FERNET_MAGIC)
    assert b"SvcSecret!9" not in token
    assert ad_service._fernet_unprotect(token) == b"SvcSecret!9"


def test_fernet_key_can_be_loaded_from_file(tmp_path, monkeypatch):
    key_file = tmp_path / "service.key"
    key_file.write_text(Fernet.generate_key().decode() + "\n", encoding="utf-8")
    monkeypatch.delenv("ADADMIN_SERVICE_KEY", raising=False)
    monkeypatch.setenv("ADADMIN_SERVICE_KEY_FILE", str(key_file))
    token = ad_service._fernet_protect(b"FromFile!9")
    assert ad_service._fernet_unprotect(token) == b"FromFile!9"


def test_fernet_wrong_key_fails_closed(monkeypatch):
    key1 = Fernet.generate_key().decode()
    key2 = Fernet.generate_key().decode()
    monkeypatch.setenv("ADADMIN_SERVICE_KEY", key1)
    token = ad_service._fernet_protect(b"SvcSecret!9")
    monkeypatch.setenv("ADADMIN_SERVICE_KEY", key2)
    with pytest.raises(ad_service.AdServiceError):
        ad_service._fernet_unprotect(token)


def test_fernet_missing_key_file_reports_clear_error(tmp_path, monkeypatch):
    monkeypatch.delenv("ADADMIN_SERVICE_KEY", raising=False)
    monkeypatch.setenv("ADADMIN_SERVICE_KEY_FILE", str(tmp_path / "missing.key"))
    with pytest.raises(ad_service.AdServiceError) as exc:
        ad_service._fernet_protect(b"SvcSecret!9")
    assert "Kunci enkripsi" in exc.value.message


def test_fernet_invalid_key_reports_clear_error(monkeypatch):
    monkeypatch.setenv("ADADMIN_SERVICE_KEY", "not-a-valid-fernet-key")
    with pytest.raises(ad_service.AdServiceError) as exc:
        ad_service._fernet_protect(b"SvcSecret!9")
    assert "tidak valid" in exc.value.message


def test_fernet_invalid_utf8_key_file_reports_clear_error(
        tmp_path, monkeypatch):
    key_file = tmp_path / "service.key"
    key_file.write_bytes(b"\xff\xfe\x00")
    monkeypatch.delenv("ADADMIN_SERVICE_KEY", raising=False)
    monkeypatch.setenv("ADADMIN_SERVICE_KEY_FILE", str(key_file))
    with pytest.raises(ad_service.AdServiceError) as exc:
        ad_service._fernet_protect(b"SvcSecret!9")
    assert "tidak valid" in exc.value.message


def test_default_key_file_is_in_data_dir(isolated_data_dir, monkeypatch):
    monkeypatch.delenv("ADADMIN_SERVICE_KEY_FILE", raising=False)
    assert ad_service.service_key_path() == isolated_data_dir / "ad_service.key"


def test_load_credentials_rejects_scheme_blob_mismatch(
        isolated_data_dir, monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("ADADMIN_SERVICE_KEY", key)
    token = Fernet(key.encode("ascii")).encrypt(b"SvcSecret!9")
    payload = {
        "version": 1,
        "scheme": "dpapi",
        "username": "svc_adreset",
        "secret": base64.b64encode(ad_service._FERNET_MAGIC + token).decode(
            "ascii"),
    }
    ad_service.service_path().write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(ad_service, "_is_windows", lambda: False)
    monkeypatch.setattr(ad_service, "_unprotect", ad_service._platform_unprotect)
    with pytest.raises(ad_service.AdServiceError):
        ad_service.load_credentials()


def test_load_credentials_rejects_fernet_scheme_on_windows(
        isolated_data_dir, monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("ADADMIN_SERVICE_KEY", key)
    token = Fernet(key.encode("ascii")).encrypt(b"SvcSecret!9")
    payload = {
        "version": 1,
        "scheme": "fernet",
        "username": "svc_adreset",
        "secret": base64.b64encode(
            ad_service._FERNET_MAGIC + token).decode("ascii"),
    }
    ad_service.service_path().write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(ad_service, "_is_windows", lambda: True)
    monkeypatch.setattr(ad_service, "_unprotect", ad_service._platform_unprotect)
    with pytest.raises(ad_service.AdServiceError) as exc:
        ad_service.load_credentials()
    assert "Linux" in exc.value.message or "Windows" in exc.value.message


def test_fernet_storage_end_to_end(isolated_data_dir, monkeypatch):
    monkeypatch.setenv("ADADMIN_SERVICE_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(ad_service, "_is_windows", lambda: False)
    monkeypatch.setattr(ad_service, "_protect", ad_service._platform_protect)
    monkeypatch.setattr(ad_service, "_unprotect", ad_service._platform_unprotect)
    ad_service.save_credentials("svc_adreset", "SvcSecret!9")
    raw = ad_service.service_path().read_text(encoding="utf-8")
    assert "SvcSecret!9" not in raw
    assert json.loads(raw)["scheme"] == "fernet"
    assert ad_service.load_credentials() == ("svc_adreset", "SvcSecret!9")


def test_load_credentials_reports_missing_fernet_key_specifically(
        isolated_data_dir, tmp_path, monkeypatch):
    monkeypatch.setenv("ADADMIN_SERVICE_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(ad_service, "_is_windows", lambda: False)
    monkeypatch.setattr(ad_service, "_protect", ad_service._platform_protect)
    monkeypatch.setattr(ad_service, "_unprotect", ad_service._platform_unprotect)
    ad_service.save_credentials("svc_adreset", "SvcSecret!9")
    monkeypatch.delenv("ADADMIN_SERVICE_KEY", raising=False)
    monkeypatch.setenv("ADADMIN_SERVICE_KEY_FILE", str(tmp_path / "missing.key"))
    with pytest.raises(ad_service.AdServiceError) as exc:
        ad_service.load_credentials()
    assert "Kunci enkripsi" in exc.value.message


def test_load_credentials_reports_dpapi_incompatibility_specifically(
        isolated_data_dir, monkeypatch):
    payload = {
        "version": 1,
        "scheme": "dpapi",
        "username": "svc_adreset",
        "secret": base64.b64encode(b"windows-dpapi-blob").decode("ascii"),
    }
    ad_service.service_path().write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(ad_service, "_is_windows", lambda: False)
    monkeypatch.setattr(ad_service, "_unprotect", ad_service._platform_unprotect)
    with pytest.raises(ad_service.AdServiceError) as exc:
        ad_service.load_credentials()
    assert "Windows" in exc.value.message


def test_unprotect_dpapi_blob_on_non_windows_is_reported(
        isolated_data_dir, monkeypatch):
    monkeypatch.setattr(ad_service, "_is_windows", lambda: False)
    with pytest.raises(ad_service.AdServiceError) as exc:
        ad_service._platform_unprotect(ad_service._DPAPI_MAGIC + b"blob")
    assert "Windows" in exc.value.message


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI only")
def test_legacy_unprefixed_dpapi_blob_still_unprotects():
    blob = ad_service._dpapi_protect(b"OldSecret!9")
    assert ad_service._platform_unprotect(blob) == b"OldSecret!9"


def test_windows_magic_blob_roundtrips_on_windows_only():
    if sys.platform != "win32":
        pytest.skip("Windows DPAPI only")
    token = ad_service._platform_protect(b"NewSecret!9")
    assert token.startswith(ad_service._DPAPI_MAGIC)
    assert ad_service._platform_unprotect(token) == b"NewSecret!9"
