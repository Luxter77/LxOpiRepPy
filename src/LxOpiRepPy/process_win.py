import os

import ctypes
from ctypes import wintypes

import subprocess

class WinProcessHandle:
    """Minimal Popen-compatible wrapper around a Windows process handle."""

    _SYNCHRONIZE = 0x00100000
    _PROCESS_TERMINATE = 0x0001
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _WAIT_OBJECT_0 = 0x00000000
    _WAIT_TIMEOUT = 0x00000102

    def __init__(self, pid):
        self.pid = pid
        self.returncode = None
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self._kernel32.OpenProcess.restype = wintypes.HANDLE
        self._kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self._kernel32.WaitForSingleObject.restype = wintypes.DWORD
        self._kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        self._kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        self._kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        self._kernel32.TerminateProcess.restype = wintypes.BOOL
        self._kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel32.CloseHandle.restype = wintypes.BOOL

        access = self._SYNCHRONIZE | self._PROCESS_TERMINATE | self._PROCESS_QUERY_LIMITED_INFORMATION
        self._handle = self._kernel32.OpenProcess(access, False, pid)
        if not self._handle:
            raise ctypes.WinError(ctypes.get_last_error())

    def _close_handle(self):
        if self._handle:
            self._kernel32.CloseHandle(self._handle)
            self._handle = None

    def _latch_exit_code(self):
        code = wintypes.DWORD(0)
        if self._handle and self._kernel32.GetExitCodeProcess(self._handle, ctypes.byref(code)):
            self.returncode = code.value
        else:
            self.returncode = 0
        self._close_handle()
        return self.returncode

    def poll(self):
        if self.returncode is not None:
            return self.returncode
        if not self._handle:
            self.returncode = 0
            return 0
        if self._kernel32.WaitForSingleObject(self._handle, 0) == self._WAIT_OBJECT_0:
            return self._latch_exit_code()
        return None

    def wait(self, timeout: float = None) -> int: # pyright: ignore[reportArgumentType]
        if self.returncode is not None:
            return self.returncode
        if not self._handle:
            self.returncode = 0
            return 0
        ms = 0xFFFFFFFF if timeout is None else max(0, int(timeout * 1000))
        res = self._kernel32.WaitForSingleObject(self._handle, ms)
        if res == self._WAIT_TIMEOUT:
            raise subprocess.TimeoutExpired(cmd=f"pid:{self.pid}", timeout=timeout)
        if res == self._WAIT_OBJECT_0:
            return self._latch_exit_code()
        raise ctypes.WinError(ctypes.get_last_error())

    def terminate(self):
        if self.returncode is None and self._handle:
            self._kernel32.TerminateProcess(self._handle, 1)

    kill = terminate

    def __del__(self):
        self._close_handle()

class MEMORY_PRIORITY_INFORMATION(ctypes.Structure):
    _fields_ = [("MemoryPriority", wintypes.ULONG)]

def restrict_current_process_priority():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")

    kernel32.GetCurrentProcess.restype = wintypes.HANDLE

    kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.SetPriorityClass.restype = wintypes.BOOL

    kernel32.SetProcessInformation.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel32.SetProcessInformation.restype = wintypes.BOOL

    kernel32.SetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.c_size_t]
    kernel32.SetProcessAffinityMask.restype = wintypes.BOOL

    ntdll.NtSetInformationProcess.argtypes = [
        wintypes.HANDLE,
        wintypes.ULONG,
        ctypes.c_void_p,
        wintypes.ULONG,
    ]
    ntdll.NtSetInformationProcess.restype = wintypes.LONG

    handle = kernel32.GetCurrentProcess()

    # 1. CPU priority: Below Normal (avoids complete starvation unlike Idle)
    BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
    if not kernel32.SetPriorityClass(handle, BELOW_NORMAL_PRIORITY_CLASS):
        raise ctypes.WinError(ctypes.get_last_error())

    ProcessMemoryPriority = 0
    MEMORY_PRIORITY_VERY_LOW = 1
    mem_prio = MEMORY_PRIORITY_INFORMATION(MEMORY_PRIORITY_VERY_LOW)
    if not kernel32.SetProcessInformation(
        handle,
        ProcessMemoryPriority,
        ctypes.byref(mem_prio),
        ctypes.sizeof(mem_prio),
    ):
        raise ctypes.WinError(ctypes.get_last_error())

    ProcessIoPriority = 33
    io_prio = wintypes.ULONG(1) # 1 = Low
    status = ntdll.NtSetInformationProcess(
        handle,
        ProcessIoPriority,
        ctypes.byref(io_prio),
        ctypes.sizeof(io_prio),
    )
    if status != 0:
        raise OSError(f"NtSetInformationProcess failed with NTSTATUS 0x{status & 0xFFFFFFFF:08X}")

    num_cores = os.cpu_count() or 1
    if num_cores > 2:
        affinity_mask = ((1 << num_cores) - 1) & ~0b11
        if not kernel32.SetProcessAffinityMask(handle, affinity_mask):
            raise ctypes.WinError(ctypes.get_last_error())
    else:
        raise RuntimeError("System does not have more than 2 logical cores to exclude.") # Damn Bitch, You Live Like This?