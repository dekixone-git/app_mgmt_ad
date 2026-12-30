"""Encrypted storage for the delegated AD service account.

Windows uses DPAPI (CryptProtectData, CurrentUser scope, fixed application
entropy). Linux/Docker uses Fernet with a key supplied through
ADADMIN_SERVICE_KEY or ADADMIN_SERVICE_KEY_FILE. The username is plain
metadata; the password is encrypted. Everything fails closed: no plaintext
fallback.
"""

import base64
import ctypes
import importlib
import json
import os
import sys
from pathlib import Path

from app import config

_VERSION = 1
_ENTROPY = b"ADAdminTool.service-account.v1"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1
_DPAPI_DESCRIPTION = "ADAdminTool service account"
_DPAPI_MAGIC = b"ADP1:"
_FERNET_MAGIC = b"AFN1:"
_KEY_ENV = "ADADMIN_SERVICE_KEY"
_KEY_FILE_ENV = "ADADMIN_SERVICE_KEY_FILE"
_KEY_FILENAME = "ad_service.key"
_BELUM_DIATUR = "Akun layanan AD belum diatur"
_RUSAK = "File kredensial service account rusak; isi ulang di Settings"
_GAGAL_DEKRIPSI = (
    "Kredensial service account tidak dapat didekripsi di mesin ini; "
    "isi ulang di Settings"
)
_TIDAK_KOMPATIBEL = (
    "File kredensial dibuat di Windows (DPAPI) dan tidak dapat didekripsi "
    "di server ini; isi ulang di Settings"
)
_FERNET_TIDAK_KOMPATIBEL = (
    "File kredensial dibuat di Linux/Docker (Fernet) dan tidak dapat "
    "didekripsi di Windows; isi ulang di Settings"
)
_KUNCI_TIDAK_ADA = (
    "Kunci enkripsi service account belum tersedia; set "
    "ADADMIN_SERVICE_KEY atau file kunci (ADADMIN_SERVICE_KEY_FILE)"
)
_KUNCI_TIDAK_VALID = "Kunci enkripsi service account tidak valid"
_KOMPONEN_TIDAK_ADA = (
    "Paket cryptography belum terpasang; kredensial service account "
    "tidak dapat dienkripsi"
)


class AdServiceError(Exception):
    """Safe-to-display service-account storage error (never contains secrets)."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.c_uint32),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def service_path() -> Path:
    return config.data_dir() / "ad_service.json"


def _blob_from_bytes(data: bytes):
    buffer = ctypes.create_string_buffer(data, len(data))
    blob = _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    return blob, buffer


def _win32_functions():
    if sys.platform != "win32":
        raise AdServiceError(
            "Penyimpanan kredensial aman (DPAPI) hanya tersedia di Windows")
    from ctypes import wintypes

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob), wintypes.LPCWSTR, ctypes.POINTER(_DataBlob),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.POINTER(_DataBlob),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    return crypt32, kernel32


def _dpapi_protect(data: bytes) -> bytes:
    crypt32, kernel32 = _win32_functions()
    in_blob, in_buf = _blob_from_bytes(data)
    entropy, entropy_buf = _blob_from_bytes(_ENTROPY)
    out_blob = _DataBlob()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob), _DPAPI_DESCRIPTION, ctypes.byref(entropy),
        None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out_blob))
    if not ok:
        raise AdServiceError(
            "Gagal melindungi kredensial service account "
            f"(DPAPI error {ctypes.get_last_error()})")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)
        del in_buf, entropy_buf


def _dpapi_unprotect(blob: bytes) -> bytes:
    crypt32, kernel32 = _win32_functions()
    in_blob, in_buf = _blob_from_bytes(blob)
    entropy, entropy_buf = _blob_from_bytes(_ENTROPY)
    out_blob = _DataBlob()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, ctypes.byref(entropy),
        None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out_blob))
    if not ok:
        raise AdServiceError(_GAGAL_DEKRIPSI)
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)
        del in_buf, entropy_buf


def _is_windows() -> bool:
    return sys.platform == "win32"


def _scheme() -> str:
    return "dpapi" if _is_windows() else "fernet"


def service_key_path() -> Path:
    explicit = os.environ.get(_KEY_FILE_ENV, "").strip()
    if explicit:
        return Path(explicit)
    return config.data_dir() / _KEY_FILENAME


def _fernet_key_text() -> str:
    inline = os.environ.get(_KEY_ENV, "").strip()
    if inline:
        return inline
    path = service_key_path()
    try:
        key = path.read_text(encoding="utf-8").strip()
    except OSError:
        raise AdServiceError(_KUNCI_TIDAK_ADA) from None
    except UnicodeError:
        raise AdServiceError(_KUNCI_TIDAK_VALID) from None
    if not key:
        raise AdServiceError(_KUNCI_TIDAK_ADA)
    return key


def _fernet(key: str):
    try:
        fernet_module = importlib.import_module("cryptography.fernet")
    except ImportError:
        raise AdServiceError(_KOMPONEN_TIDAK_ADA) from None
    try:
        return fernet_module.Fernet(key.encode("ascii"))
    except Exception:
        raise AdServiceError(_KUNCI_TIDAK_VALID) from None


def _fernet_protect(data: bytes) -> bytes:
    fernet = _fernet(_fernet_key_text())
    try:
        return _FERNET_MAGIC + fernet.encrypt(data)
    except AdServiceError:
        raise
    except Exception:
        raise AdServiceError(
            "Gagal melindungi kredensial service account") from None


def _fernet_unprotect(payload: bytes) -> bytes:
    if not payload.startswith(_FERNET_MAGIC):
        raise AdServiceError(_GAGAL_DEKRIPSI)
    fernet = _fernet(_fernet_key_text())
    try:
        return fernet.decrypt(payload[len(_FERNET_MAGIC):])
    except Exception:
        raise AdServiceError(_GAGAL_DEKRIPSI) from None


def _platform_protect(data: bytes) -> bytes:
    if _is_windows():
        return _DPAPI_MAGIC + _dpapi_protect(data)
    return _fernet_protect(data)


def _platform_unprotect(payload: bytes) -> bytes:
    if payload.startswith(_DPAPI_MAGIC):
        if not _is_windows():
            raise AdServiceError(_TIDAK_KOMPATIBEL)
        return _dpapi_unprotect(payload[len(_DPAPI_MAGIC):])
    if payload.startswith(_FERNET_MAGIC):
        if _is_windows():
            raise AdServiceError(_FERNET_TIDAK_KOMPATIBEL)
        return _fernet_unprotect(payload)
    # Version-1 Windows files stored the raw DPAPI blob without a prefix.
    if _is_windows():
        return _dpapi_unprotect(payload)
    raise AdServiceError(_TIDAK_KOMPATIBEL)


def _protect(data: bytes) -> bytes:
    return _platform_protect(data)


def _unprotect(data: bytes) -> bytes:
    return _platform_unprotect(data)


def _read_payload() -> dict:
    path = service_path()
    if not path.is_file():
        raise AdServiceError(_BELUM_DIATUR)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise AdServiceError(_RUSAK) from None
    if not isinstance(data, dict):
        raise AdServiceError(_RUSAK)
    username = data.get("username")
    secret = data.get("secret")
    scheme = data.get("scheme")
    if (not isinstance(username, str) or not username.strip()
            or not isinstance(secret, str) or not secret
            or (scheme is not None and scheme not in {"dpapi", "fernet"})):
        raise AdServiceError(_RUSAK)
    return data


def current_username() -> str | None:
    try:
        return _read_payload()["username"].strip()
    except AdServiceError:
        return None


def load_credentials() -> tuple[str, str]:
    payload = _read_payload()
    scheme = payload.get("scheme")
    if scheme is not None and scheme != _scheme():
        if scheme == "dpapi":
            raise AdServiceError(_TIDAK_KOMPATIBEL)
        raise AdServiceError(_FERNET_TIDAK_KOMPATIBEL)
    try:
        blob = base64.b64decode(payload["secret"], validate=True)
        raw = _unprotect(blob)
        password = raw.decode("utf-8")
    except AdServiceError:
        raise
    except Exception:
        raise AdServiceError(_GAGAL_DEKRIPSI) from None
    if not password:
        raise AdServiceError(_GAGAL_DEKRIPSI)
    return payload["username"].strip(), password


def is_configured() -> bool:
    try:
        load_credentials()
    except AdServiceError:
        return False
    return True


def save_credentials(username: str, password: str) -> None:
    username = (username or "").strip()
    if not username:
        raise AdServiceError("Username service account wajib diisi")
    if not password:
        raise AdServiceError("Password service account wajib diisi")
    try:
        blob = _protect(password.encode("utf-8"))
    except AdServiceError:
        raise
    except Exception:
        raise AdServiceError("Gagal melindungi kredensial service account") from None
    payload = {
        "version": _VERSION,
        "scheme": _scheme(),
        "username": username,
        "secret": base64.b64encode(blob).decode("ascii"),
    }
    path = service_path()
    tmp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
    except OSError as e:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise AdServiceError(
            f"Gagal menyimpan kredensial service account: {e}") from None
