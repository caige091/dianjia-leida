"""本机高德 Web 服务 Key。只将当前 Windows 用户的 DPAPI 密文写入数据目录。"""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import tempfile


_FILE = "amap-key.dpapi"
_KEY = re.compile(r"[a-zA-Z0-9]{32}")
_UI_FORBIDDEN = 0x01  # 不使用 CRYPTPROTECT_LOCAL_MACHINE，禁止弹出交互式提示。


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def _dpapi(data: bytes, *, protect: bool) -> bytes:
    if os.name != "nt" or not data:
        raise ValueError("无法调用 Windows 凭据保护。")
    crypt = ctypes.WinDLL("crypt32.dll")
    transform = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    blob_ptr = ctypes.POINTER(_Blob)
    # 描述参数在加密与解密时类型不同，两种调用均传 NULL。
    transform.argtypes = [blob_ptr, ctypes.c_void_p, blob_ptr, ctypes.c_void_p,
                          ctypes.c_void_p, wintypes.DWORD, blob_ptr]
    transform.restype = wintypes.BOOL
    release = ctypes.WinDLL("kernel32.dll").LocalFree
    release.argtypes = [ctypes.c_void_p]
    release.restype = ctypes.c_void_p
    buf = ctypes.create_string_buffer(data, len(data))
    src = _Blob(len(data), ctypes.addressof(buf))
    dst = _Blob()
    try:
        if not transform(ctypes.byref(src), None, None, None, None, _UI_FORBIDDEN,
                         ctypes.byref(dst)):
            raise ValueError("Windows 凭据保护操作失败。")
        return ctypes.string_at(dst.data, dst.size)
    finally:
        ctypes.memset(src.data, 0, src.size)
        if dst.data:
            ctypes.memset(dst.data, 0, dst.size)
            release(dst.data)


def has_key(home: Path) -> bool:
    """仅检查配置是否存在，状态轮询不读取或解密 Key。"""
    try:
        return (home / _FILE).is_file()
    except (OSError, TypeError, ValueError):
        raise ValueError("无法检查本机高德 Key。") from None


def save_key(home: Path, value: str) -> None:
    value = value.strip() if isinstance(value, str) else ""
    if not _KEY.fullmatch(value):
        raise ValueError("高德 Web 服务 Key 应为 32 位英文字母或数字。")
    try:
        encrypted = _dpapi(value.encode("ascii"), protect=True)
        home.mkdir(parents=True, exist_ok=True)
        # 临时文件也只含密文。写入失败时保留原配置。
        out = tempfile.NamedTemporaryFile(dir=home, prefix=".amap-key-", delete=False)
        temp = Path(out.name)
        try:
            with out:
                out.write(encrypted)
                out.flush()
                os.fsync(out.fileno())
            temp.replace(home / _FILE)
        finally:
            temp.unlink(missing_ok=True)
    except Exception:
        raise ValueError("无法保存高德 Key，请检查 Windows 用户和数据目录权限。") from None


def read_key(home: Path) -> str | None:
    try:
        try:
            with (home / _FILE).open("rb") as f:
                encrypted = f.read(65536)
        except FileNotFoundError:
            return None
        value = _dpapi(encrypted, protect=False).decode("ascii")
        if not _KEY.fullmatch(value):
            raise ValueError()
        return value
    except Exception:
        raise ValueError("无法读取本机高德 Key，请使用原 Windows 用户或重新配置。") from None


def clear_key(home: Path) -> None:
    try:
        (home / _FILE).unlink(missing_ok=True)
    except (OSError, TypeError, ValueError):
        raise ValueError("无法清除本机高德 Key，请检查数据目录权限。") from None
