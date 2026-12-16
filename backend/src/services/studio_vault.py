"""User-scoped credential storage for the single-user development launcher."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
from ctypes import wintypes
from pathlib import Path
from uuid import uuid4

from settings import PROJECT_ROOT


class VaultError(RuntimeError):
    pass


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(data: bytes, *, encrypt: bool) -> bytes:
    """Protect data for the logged-in Windows user. Never use machine-wide fallback."""
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    func = crypt.CryptProtectData if encrypt else crypt.CryptUnprotectData
    func.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                     ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    func.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    src, dest = _Blob(len(data), buf), _Blob()
    try:
        # CRYPTPROTECT_UI_FORBIDDEN. The server never prompts the interactive desktop.
        if not func(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dest)):
            raise VaultError("无法使用当前 Windows 账户读写密钥，请检查账户权限。")
        return ctypes.string_at(dest.data, dest.size)
    finally:
        ctypes.memset(buf, 0, len(buf))
        if dest.data:
            ctypes.memset(dest.data, 0, dest.size)
            kernel.LocalFree(dest.data)


def default_vault_path() -> Path | None:
    home = os.getenv("LOCALAPPDATA")
    if os.name != "nt" or not home or os.getenv("STUDIO_MEMORY_ONLY") == "1":
        return None
    identity = hashlib.sha256(os.path.normcase(str(PROJECT_ROOT.resolve())).encode()).hexdigest()[:20]
    path = (Path(home) / "ZZLK" / "Studio" / (identity + ".dpapi")).resolve()
    if path.is_relative_to(PROJECT_ROOT.resolve()):
        return None
    return path


class StudioVault:
    """One encrypted file per checkout. Non-Windows servers keep new keys in memory."""
    def __init__(self, path: Path | None):
        self.path = path
        self._memory: dict = {}

    def read(self) -> dict:
        if self.path is None:
            return self._memory
        if not self.path.exists():
            return {}
        try:
            return json.loads(_dpapi(self.path.read_bytes(), encrypt=False))
        except (OSError, ValueError) as exc:
            raise VaultError("无法读取本机密钥文件，已停止修改。") from exc

    def write(self, data: dict):
        if self.path is None:
            self._memory = data
            return
        temp = self.path.with_name(uuid4().hex + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            ciphertext = _dpapi(json.dumps(data, ensure_ascii=False).encode(), encrypt=True)
            temp.write_bytes(ciphertext)
            temp.replace(self.path)
        except OSError as exc:
            raise VaultError("无法写入本机密钥，原配置未修改。") from exc
        finally:
            temp.unlink(missing_ok=True)
