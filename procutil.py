"""子程序管理：辨識伺服器跟著 UI 一起結束、只清理自己留下的程序。

- Job Object（JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE）：UI 的 Python 不論怎麼結束（含當掉、被工作管理員關掉），
  系統都會把放進 Job 的伺服器一起結束，模型佔用的顯示卡記憶體跟著釋放。
- 清理殘留：只結束執行檔位於本專案 bin\\ 底下的同名程序，不碰其他程式各自啟動的 whisper-server／llama-server。
"""
from __future__ import annotations

import ctypes
import socket
from ctypes import wintypes
from pathlib import Path

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_psapi = ctypes.WinDLL("psapi", use_last_error=True)

_k32.CreateJobObjectW.restype = wintypes.HANDLE
_k32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
_k32.SetInformationJobObject.restype = wintypes.BOOL
_k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
_k32.AssignProcessToJobObject.restype = wintypes.BOOL
_k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
_k32.OpenProcess.restype = wintypes.HANDLE
_k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
_k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_k32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                            ctypes.POINTER(wintypes.DWORD))
_k32.TerminateProcess.restype = wintypes.BOOL
_k32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
_k32.WaitForSingleObject.restype = wintypes.DWORD
_k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
_k32.CloseHandle.argtypes = (wintypes.HANDLE,)
_psapi.EnumProcesses.restype = wintypes.BOOL
_psapi.EnumProcesses.argtypes = (ctypes.POINTER(wintypes.DWORD), wintypes.DWORD,
                                 ctypes.POINTER(wintypes.DWORD))

_JOB_EXTENDED_LIMIT = 9
_KILL_ON_JOB_CLOSE = 0x2000
_PROCESS_TERMINATE = 0x0001
_PROCESS_QUERY_LIMITED = 0x1000
_SYNCHRONIZE = 0x00100000


class _BasicLimit(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD)]


class _IoCounters(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class _ExtendedLimit(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _BasicLimit),
                ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t)]


_job = None


def _get_job():
    global _job
    if _job is None:
        h = _k32.CreateJobObjectW(None, None)
        if not h:
            raise ctypes.WinError(ctypes.get_last_error())
        info = _ExtendedLimit()
        info.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
        if not _k32.SetInformationJobObject(h, _JOB_EXTENDED_LIMIT, ctypes.byref(info),
                                            ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        _job = h
    return _job


def bind_to_me(proc) -> bool:
    """把 subprocess.Popen 的子程序放進本程序的 Job：本程序結束時系統一併結束它。"""
    try:
        return bool(_k32.AssignProcessToJobObject(_get_job(), int(proc._handle)))
    except Exception:
        return False


def _image_path(pid: int) -> tuple[int, str]:
    h = _k32.OpenProcess(_PROCESS_QUERY_LIMITED | _PROCESS_TERMINATE | _SYNCHRONIZE, False, pid)
    if not h:
        return 0, ""
    buf = ctypes.create_unicode_buffer(1024)
    n = wintypes.DWORD(len(buf))
    if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
        return h, buf.value
    _k32.CloseHandle(h)
    return 0, ""


def kill_same_exe(exe: Path, *, wait_ms: int = 5000) -> int:
    """結束執行檔路徑等於 exe 的所有程序（上次沒關乾淨的伺服器），等它們真的結束。回傳結束的數量。"""
    want = str(Path(exe).resolve()).lower()
    arr = (wintypes.DWORD * 4096)()
    got = wintypes.DWORD()
    if not _psapi.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(got)):
        return 0
    killed = 0
    for pid in arr[:got.value // ctypes.sizeof(wintypes.DWORD)]:
        if not pid:
            continue
        h, path = _image_path(pid)
        if not h:
            continue
        try:
            if path.lower() == want and _k32.TerminateProcess(h, 1):
                _k32.WaitForSingleObject(h, wait_ms)
                killed += 1
        finally:
            _k32.CloseHandle(h)
    return killed


def port_in_use(host: str, port: int) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind((host, port))
        return False
    except OSError:
        return True
    finally:
        s.close()
