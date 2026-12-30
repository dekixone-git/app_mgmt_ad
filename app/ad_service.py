"""Encrypted storage for the delegated AD service account (Windows DPAPI).

The username is stored as plain metadata; the password is encrypted with
CryptProtectData (CurrentUser scope) plus a fixed application entropy, so the
file cannot be decrypted by another Windows account or on another laptop.
Everything fails closed: no plaintext fallback.
"""

import base64
import ctypes
import json
import os
import sys
from pathlib import Path

from app import config

_VERSION = 1
_ENTROPY = b"ADAdminTool.service-account.v1"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1
_DPAPI_DESCRIPTION = "ADAdminTool service account"
_BELUM_DIATUR = "Akun layanan AD belum diatur"
_RUSAK = "File kredensial service account rusak; isi ulang di Settings"
_GAGAL_DEKRIPSI = (
    "Kredensial service account tidak dapat didekripsi di laptop/akun "
    "Windows ini; isi ulang di Settings"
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


def _protect(data: bytes) -> bytes:
    return _dpapi_protect(data)


def _unprotect(data: bytes) -> bytes:
    return _dpapi_unprotect(data)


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
    if (not isinstance(username, str) or not username.strip()
            or not isinstance(secret, str) or not secret):
        raise AdServiceError(_RUSAK)
    return data


def current_username() -> str | None:
    try:
        return _read_payload()["username"].strip()
    except AdServiceError:
        return None


def load_credentials() -> tuple[str, str]:
    payload = _read_payload()
    try:
        blob = base64.b64decode(payload["secret"], validate=True)
        raw = _unprotect(blob)
        password = raw.decode("utf-8")
    except AdServiceError:
        raise AdServiceError(_GAGAL_DEKRIPSI) from None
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
        "username": username,
        "secret": base64.b64encode(blob).decode("ascii"),
    }
    path = service_path()
    tmp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as e:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise AdServiceError(
            f"Gagal menyimpan kredensial service account: {e}") from None
