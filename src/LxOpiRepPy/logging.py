import subprocess, threading, logging, sys, os, tempfile, shutil, errno, time, sys
from queue import Queue, Empty

from pprint import pformat
from typing import Any

import ctypes
import uuid

if sys.platform == "win32":
    from ctypes import wintypes
    import msvcrt

from tqdm.auto import tqdm # pylint: disable=import-error # bug

# COLORS!
try:
    import colorama as col

    # see https://github.com/tartley/col/issues/21
    # breaks some windows systems but fixes other windows systems
    col.deinit()
    col.init(strip=False)

    COL_IMPORTED = True
except ImportError:
    COL_IMPORTED = False

from termcolor import colored

def log(obj: Any):
    """
    Formats and logs the given object with color-coded prefixes indicating log levels.

    Args:
    - obj (object): The object to be logged.

    The function uses the `pformat` method from the `pprint` module to format the object.
    The formatted output is color-coded based on predefined prefixes in the string representation
    of the object. These prefixes are used to identify different log levels and apply corresponding colors:

    - 'DBG_' (Debug): Logs the object with a light black foreground and black background.
    - 'INFO' (Informational): Logs the object with a white foreground and black background.
    - 'WARN' (Warning): Logs the object with a yellow foreground and black background.
    - 'ERR_' (Error): Logs the object with a red foreground and black background.
    - 'FATA' (Fatal): Logs the object with a black foreground and red background.

    If the object's string representation doesn't match any of these prefixes, it defaults to INFO level logging.

    Note:
    - The function relies on the 'colorama' library for terminal coloring.
    - Different log levels are represented by different colors for better visibility and distinction.
    - In case 'colorama' is not installed or fails to initialize, logging will occur without color formatting.

    Example:
    >>> log("INFO: This is an informational message.")
    >>> log("ERR_: This is an error message.")
    >>> log("Custom log message.")
    """
    out = pformat(obj, indent=4, width=sys.maxsize)

    s = out[:4].upper()

    pre = ""

    if   s == 'DBG_':
        if COL_IMPORTED: pre = col.Fore.LIGHTBLACK_EX + col.Back.BLACK # pyright: ignore[reportPossiblyUnboundVariable]
        logging.log(logging.DEBUG, pre + out)
    elif s == 'INFO':
        if COL_IMPORTED: pre = col.Fore.WHITE + col.Back.BLACK # pyright: ignore[reportPossiblyUnboundVariable]
        logging.log(logging.INFO,  pre + out)
    elif s == 'WARN':
        if COL_IMPORTED: pre = col.Fore.YELLOW + col.Back.BLACK # pyright: ignore[reportPossiblyUnboundVariable]
        logging.log(logging.WARN,  pre + out)
    elif s == 'ERR_':
        if COL_IMPORTED: pre = col.Fore.RED + col.Back.BLACK # pyright: ignore[reportPossiblyUnboundVariable]
        logging.log(logging.ERROR, pre + out)
    elif s == 'FATA':
        if COL_IMPORTED: pre = col.Fore.BLACK + col.Back.RED # pyright: ignore[reportPossiblyUnboundVariable]
        logging.log(logging.FATAL, pre + out)
    elif s == 'NOCO':
        if COL_IMPORTED: pre = "" # pyright: ignore[reportPossiblyUnboundVariable]
        logging.log(logging.INFO,  out)
    else:
        if COL_IMPORTED: pre = col.Fore.WHITE + col.Back.BLACK # pyright: ignore[reportPossiblyUnboundVariable]
        logging.log(logging.INFO,  pre + out)

class TqdmLoggingHandler(logging.Handler):
    """Custom logging handler that redirects log messages to tqdm progress bar.

    This class extends the logging.Handler class to redirect log messages to a tqdm progress bar.
    It is specifically designed to integrate logging output with tqdm's progress bar display.

    Attributes:
        level (int): The logging level for the handler (default is logging.INFO).
    
    Methods:
        emit(record): Overrides the base class's emit method to redirect log messages to tqdm.

    Usage:
        To use this handler, create an instance of TqdmLoggingHandler and add it to the logger:
        ```
        import logging
        from tqdm.auto import tqdm

        logger = logging.getLogger(__name__)
        handler = TqdmLoggingHandler()
        logger.addHandler(handler)
        ```
    """
    def __init__(self, level=logging.INFO):
        super().__init__(level)

    def emit(self, record):
        try:
            msg = self.format(record)
            tqdm.write(msg)
        except Exception: # pylint: disable=broad-exception-caught
            self.handleError(record)

class WindowLogger:
    """
    A custom logger that redirects output to a new terminal window on Windows.
    """

    def __init__(self, name, level=logging.DEBUG, set_as_default=False):
        self.logger = logging.getLogger(name)
        self.logger.setLevel(level)
        self.subprocess = None
        self.log_queue = Queue()
        self.fallback_mode = False
        self.lock = threading.Lock()

        # Resolve the path to log_viewer.py located in the same directory as this file
        current_dir = os.path.dirname(os.path.abspath(__file__))
        viewer_script_path = os.path.join(current_dir, 'log_viewer.py')

        try:
            # Use 'wt.exe' and point it to the resolved script path
            self.subprocess = subprocess.Popen(
                [sys.executable, viewer_script_path],
                stdin=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                creationflags=subprocess.CREATE_NEW_CONSOLE
            )
            print(f"New terminal process started with PID: {self.subprocess.pid}")

        except FileNotFoundError:
            print("Error: 'wt.exe' not found. Is Windows Terminal installed and in your PATH?")
            print("Falling back to standard output logging.")
            self.fallback_mode = True
        except Exception as e:
            print(f"An unexpected error occurred: {e}")
            print("Falling back to standard output logging.")
            self.fallback_mode = True

        handler = logging.StreamHandler(self)
        formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
        handler.setFormatter(formatter)

        if self.logger.hasHandlers():
            self.logger.handlers.clear()
        self.logger.addHandler(handler)

        if set_as_default:
            root_logger = logging.getLogger()
            root_logger.setLevel(level)
            if root_logger.hasHandlers():
                root_logger.handlers.clear()
            root_logger.addHandler(handler)

        self.writer_thread = threading.Thread(target=self._process_queue, daemon=True)
        self.writer_thread.start()

    def _process_queue(self):
        while True:
            try:
                record = self.log_queue.get(timeout=1)
                self._write(record)
                self.log_queue.task_done()
            except Empty:
                self._check_subprocess_health()

    def _check_subprocess_health(self):
        with self.lock:
            if not self.fallback_mode and (self.subprocess is None or self.subprocess.poll() is not None):
                print("\n--- DETECTED BROKEN PIPE OR CLOSED WINDOW ---")
                print("--- Reattaching logger to the main terminal. ---")
                self.fallback_mode = True
                self.subprocess = None

    def _write(self, record, end="\n"):
        with self.lock:
            if self.fallback_mode:
                sys.stdout.write(record + end)
                sys.stdout.flush()
            else:
                try:
                    if self.subprocess and self.subprocess.stdin:
                        self.subprocess.stdin.write(record + end)
                        self.subprocess.stdin.flush()
                except (IOError, BrokenPipeError) as e:
                    print(f"\n--- ERROR WRITING TO PIPE: {e} ---")
                    self._check_subprocess_health()
                    sys.stdout.write(record + end)
                    sys.stdout.flush()

    def write(self, message):
        if message.strip():
            self.log_queue.put(message)

    def flush(self):
        pass

    def close(self):
        print("Closing the logger and terminating the subprocess.")
        if self.subprocess and self.subprocess.poll() is None:
            try:
                if self.subprocess.stdin is not None:
                    self.subprocess.stdin.close()
                self.subprocess.terminate()
                self.subprocess.wait(timeout=2)
            except (IOError, BrokenPipeError):
                pass
            except subprocess.TimeoutExpired:
                self.subprocess.kill()
        self.logger.handlers.clear()

class ColoredTerminalFormatter(logging.Formatter):
    """
    Formats log records into aligned, color-coded terminal columns using termcolor.
    Preserves existing ANSI color sequences inside log messages.
    """

    LEVEL_STYLES = {
        logging.DEBUG: ("cyan", None, None),
        logging.INFO: ("green", None, ["bold"]),
        logging.WARNING: ("yellow", None, ["bold"]),
        logging.ERROR: ("red", None, ["bold"]),
        logging.CRITICAL: ("white", "on_red", ["bold"]),
    }

    MESSAGE_STYLES = {
        logging.DEBUG: ("dark_grey", None, None),
        logging.ERROR: ("red", None, None),
        logging.CRITICAL: ("red", None, ["bold"]),
    }

    def __init__(self, force_color=True, source_width=20):
        super().__init__()
        self.force_color = force_color
        self.source_width = source_width

    def _paint(self, text, color=None, on_color=None, attrs=None):
        if color is None and on_color is None and not attrs:
            return text
        return colored(
            text,
            color=color,
            on_color=on_color,
            attrs=attrs,
            force_color=True if self.force_color else None,
        )

    def formatTime(self, record, datefmt=None):
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S", self.converter(record.created))
        return f"{timestamp}.{int(record.msecs):03d}"

    def format(self, record):
        timestamp = self._paint(self.formatTime(record), "dark_grey")
        sep = self._paint("|", "dark_grey")

        level_color, level_bg, level_attrs = self.LEVEL_STYLES.get(
            record.levelno, (None, None, None)
        )
        level_label = self._paint(
            f"{record.levelname:<8}", level_color, level_bg, level_attrs
        )

        source_raw = f"{record.name}:{record.lineno}"
        source = self._paint(f"{source_raw:<{self.source_width}}", "magenta")

        message = record.getMessage()
        if "\x1b[" not in message:
            msg_style = self.MESSAGE_STYLES.get(record.levelno)
            if msg_style is not None:
                message = self._paint(message, *msg_style)

        lines = [f"{timestamp} {sep} {level_label} {sep} {source} {sep} {message}"]

        if record.exc_info:
            exc_text = record.exc_text or self.formatException(record.exc_info)
            lines.append(self._paint(exc_text, "red"))

        if record.stack_info:
            stack_text = self.formatStack(record.stack_info)
            lines.append(self._paint(stack_text, "dark_grey"))

        return "\n".join(lines)

class _WinProcessHandle:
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

    def wait(self, timeout=None):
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

class NewWindowHandler(logging.Handler):
    """
    A logging.Handler that streams colored records to a new terminal window.

    Uses Windows Terminal (wt.exe) on Windows and Ghostty with a local FIFO
    on Linux. Integrates with Python's logging.shutdown() so explicit close()
    calls are not required.
    """

    def __init__(self, level=logging.NOTSET, startup_timeout=5.0, formatter=None):
        super().__init__(level=level)

        self.subprocess = None
        self._pipe_writer = None
        self._startup_timeout = startup_timeout
        self.log_queue = Queue()
        self.fallback_mode = False
        self._closed = False
        self._state_lock = threading.Lock()
        self._stop_sentinel = object()
        self._writer_thread = None

        self._windows_viewer_script = """
import ctypes
from ctypes import wintypes
import msvcrt
import os
import sys

pipe_name = sys.argv[1]

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

PIPE_ACCESS_INBOUND = 0x00000001
FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
PIPE_TYPE_BYTE = 0x00000000
PIPE_READMODE_BYTE = 0x00000000
PIPE_WAIT = 0x00000000
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
ERROR_PIPE_CONNECTED = 535

kernel32.CreateNamedPipeW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.LPVOID,
]
kernel32.CreateNamedPipeW.restype = wintypes.HANDLE

kernel32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
kernel32.ConnectNamedPipe.restype = wintypes.BOOL

kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL

kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
kernel32.GetStdHandle.restype = wintypes.HANDLE

kernel32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
kernel32.GetConsoleMode.restype = wintypes.BOOL

kernel32.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.SetConsoleMode.restype = wintypes.BOOL

kernel32.SetConsoleOutputCP.argtypes = [wintypes.UINT]
kernel32.SetConsoleOutputCP.restype = wintypes.BOOL

kernel32.SetConsoleOutputCP(65001)
stdout_handle = kernel32.GetStdHandle(wintypes.DWORD(-11))
mode = wintypes.DWORD()
if kernel32.GetConsoleMode(stdout_handle, ctypes.byref(mode)):
    kernel32.SetConsoleMode(stdout_handle, mode.value | 0x0004)

h_pipe = kernel32.CreateNamedPipeW(
    pipe_name,
    PIPE_ACCESS_INBOUND | FILE_FLAG_FIRST_PIPE_INSTANCE,
    PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT,
    1,
    0,
    65536,
    0,
    None,
)
if h_pipe == INVALID_HANDLE_VALUE:
    raise ctypes.WinError(ctypes.get_last_error())

if not kernel32.ConnectNamedPipe(h_pipe, None):
    err = ctypes.get_last_error()
    if err != ERROR_PIPE_CONNECTED:
        kernel32.CloseHandle(h_pipe)
        raise ctypes.WinError(err)

print("\\x1b[90m--- Log Viewer Initialized (PID: " + str(os.getpid()) + ") ---\\x1b[0m")
sys.stdout.flush()

fd = msvcrt.open_osfhandle(h_pipe, os.O_RDONLY | os.O_BINARY)
try:
    with os.fdopen(fd, "r", encoding="utf-8", errors="replace", newline="\\n") as pipe:
        while True:
            line = pipe.readline()
            if not line:
                break
            sys.stdout.write(line)
            sys.stdout.flush()
except KeyboardInterrupt:
    print("\\x1b[90m--- Log Viewer Terminated ---\\x1b[0m")
except OSError as e:
    print(f"\\x1b[31m--- Log Viewer Error: {e} ---\\x1b[0m")
        """

        self._linux_viewer_script = """
import os
import sys

fifo_path = sys.argv[1]
print("\\x1b[90m--- Log Viewer Initialized (PID: " + str(os.getpid()) + ") ---\\x1b[0m")
sys.stdout.flush()

try:
    with open(fifo_path, "r", encoding="utf-8", errors="replace") as pipe:
        while True:
            line = pipe.readline()
            if not line:
                break
            sys.stdout.write(line)
            sys.stdout.flush()
except KeyboardInterrupt:
    print("\\x1b[90m--- Log Viewer Terminated ---\\x1b[0m")
except OSError as e:
    print(f"\\x1b[31m--- Log Viewer Error: {e} ---\\x1b[0m")
        """

        self._launch_terminal()
        self.setFormatter(
            formatter or ColoredTerminalFormatter(force_color=not self.fallback_mode)
        )

        if not self.fallback_mode:
            self._writer_thread = threading.Thread(target=self._process_queue, daemon=True)
            self._writer_thread.start()

    @classmethod
    def install_as_default(cls, level=logging.DEBUG, startup_timeout=5.0, formatter=None):
        """Attaches a NewWindowHandler to the root logger, replacing existing root handlers."""
        handler = cls(level=level, startup_timeout=startup_timeout, formatter=formatter)
        logging.basicConfig(level=level, handlers=[handler], force=True)
        return handler

    def _launch_terminal(self):
        try:
            if sys.platform == "win32":
                self._start_windows()
            elif sys.platform.startswith("linux"):
                self._start_linux()
            else:
                self._write_fallback(
                    f"Unsupported platform '{sys.platform}'. Falling back to standard output logging.\n"
                )
                self.fallback_mode = True
                return

            self._write_fallback(f"New terminal process started with PID: {self.subprocess.pid}\n")
        except FileNotFoundError as e:
            missing = e.filename or ("wt.exe" if sys.platform == "win32" else "ghostty")
            self._write_fallback(
                f"Error: '{missing}' not found in PATH.\nFalling back to standard output logging.\n"
            )
            self.fallback_mode = True
        except (OSError, TimeoutError) as e:
            self._write_fallback(
                f"Failed to start terminal viewer: {e}\nFalling back to standard output logging.\n"
            )
            self.fallback_mode = True

    def _start_windows(self):
        temp_dir = tempfile.mkdtemp(prefix="log_viewer_")
        viewer_path = os.path.join(temp_dir, "viewer.py")
        pipe_name = rf"\\.\pipe\log_viewer_{os.getpid()}_{uuid.uuid4().hex}"
        fd = None

        try:
            with open(viewer_path, "w", encoding="utf-8") as script_file:
                script_file.write(self._windows_viewer_script)

            launcher = subprocess.Popen(
                ["wt.exe", "-w", "new", "--", sys.executable, viewer_path, pipe_name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

            deadline = time.monotonic() + self._startup_timeout
            while time.monotonic() < deadline:
                rc = launcher.poll()
                if rc not in (None, 0):
                    raise OSError(f"wt.exe exited early with code {rc}")
                try:
                    fd = os.open(pipe_name, os.O_WRONLY | os.O_BINARY)
                    break
                except FileNotFoundError:
                    time.sleep(0.05)
                except OSError as e:
                    if getattr(e, "winerror", None) == 231:
                        time.sleep(0.05)
                    else:
                        raise

            if fd is None:
                raise TimeoutError("Timed out waiting for Windows Terminal viewer to open the pipe.")

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetNamedPipeServerProcessId.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG)]
            kernel32.GetNamedPipeServerProcessId.restype = wintypes.BOOL

            viewer_pid = wintypes.ULONG(0)
            if not kernel32.GetNamedPipeServerProcessId(msvcrt.get_osfhandle(fd), ctypes.byref(viewer_pid)):
                raise ctypes.WinError(ctypes.get_last_error())

            self._pipe_writer = os.fdopen(fd, "w", encoding="utf-8", buffering=1, newline="\n")
            fd = None
            self.subprocess = _WinProcessHandle(viewer_pid.value)
        except BaseException:
            if fd is not None:
                os.close(fd)
            if self._pipe_writer is not None:
                try:
                    self._pipe_writer.close()
                except OSError:
                    pass
                self._pipe_writer = None
            self._terminate_subprocess_locked()
            raise
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)
    
    def _start_linux(self):
        temp_dir = tempfile.mkdtemp(prefix="log_viewer_")
        fifo_path = os.path.join(temp_dir, "log.fifo")
        viewer_path = os.path.join(temp_dir, "viewer.py")

        try:
            os.mkfifo(fifo_path, 0o600)
            with open(viewer_path, "w", encoding="utf-8") as script_file:
                script_file.write(self._linux_viewer_script)

            self.subprocess = subprocess.Popen(
                [
                    "ghostty",
                    "--gtk-single-instance=false",
                    "--wait-after-command=false",
                    "--confirm-close-surface=false",
                    "-e",
                    sys.executable,
                    viewer_path,
                    fifo_path,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                start_new_session=True,
            )

            deadline = time.monotonic() + self._startup_timeout
            fd = None
            while time.monotonic() < deadline:
                if self.subprocess.poll() is not None:
                    raise OSError(f"ghostty exited early with code {self.subprocess.returncode}")
                try:
                    fd = os.open(fifo_path, os.O_WRONLY | os.O_NONBLOCK)
                    break
                except OSError as e:
                    if e.errno == errno.ENXIO:
                        time.sleep(0.05)
                    else:
                        raise

            if fd is None:
                raise TimeoutError("Timed out waiting for Ghostty viewer to open the FIFO.")

            os.set_blocking(fd, True)
            self._pipe_writer = os.fdopen(fd, "w", encoding="utf-8", buffering=1)
        except BaseException:
            self._terminate_subprocess_locked()
            raise
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    @staticmethod
    def _write_fallback(text):
        if sys.stdout is not None:
            try:
                sys.stdout.write(text)
                sys.stdout.flush()
            except (OSError, ValueError):
                pass

    def _enter_fallback_locked(self):
        if not self.fallback_mode:
            self._write_fallback(
                "\n--- DETECTED BROKEN PIPE OR CLOSED WINDOW ---\n"
                "--- Reattaching logger to the main terminal. ---\n"
            )
            self.fallback_mode = True
            if isinstance(self.formatter, ColoredTerminalFormatter):
                self.formatter.force_color = False
            if self._pipe_writer is not None:
                try:
                    self._pipe_writer.close()
                except OSError:
                    pass
                self._pipe_writer = None
            self.subprocess = None

    def _process_queue(self):
        while True:
            try:
                item = self.log_queue.get(timeout=0.5)
            except Empty:
                self._check_subprocess_health()
                continue

            try:
                if item is self._stop_sentinel:
                    return
                if isinstance(item, threading.Event):
                    item.set()
                else:
                    self._write_to_target(item)
            finally:
                self.log_queue.task_done()

    def _check_subprocess_health(self):
        with self._state_lock:
            if not self.fallback_mode and (self.subprocess is None or self.subprocess.poll() is not None):
                self._enter_fallback_locked()

    def _write_to_target(self, record_text):
        with self._state_lock:
            if self.fallback_mode:
                self._write_fallback(record_text)
                return

            try:
                if self._pipe_writer is not None:
                    self._pipe_writer.write(record_text)
                    self._pipe_writer.flush()
                else:
                    self._enter_fallback_locked()
                    self._write_fallback(record_text)
            except (OSError, BrokenPipeError, ValueError) as e:
                self._write_fallback(f"\n--- ERROR WRITING TO PIPE: {e} ---\n")
                self._enter_fallback_locked()
                self._write_fallback(record_text)

    def _write(self, record, end="\n"):
        self._write_to_target(record + end)

    def emit(self, record):
        if not record.getMessage().strip() and not record.exc_info and not record.stack_info:
            return

        msg = self.format(record)
        line = msg if msg.endswith("\n") else msg + "\n"
        if not self._closed and self._writer_thread is not None and self._writer_thread.is_alive():
            self.log_queue.put(line)
        else:
            self._write_fallback(line)

    def flush(self):
        if not self._closed and self._writer_thread is not None and self._writer_thread.is_alive():
            barrier = threading.Event()
            self.log_queue.put(barrier)
            barrier.wait(timeout=2.0)

    def _terminate_subprocess_locked(self):
        if self.subprocess is not None and self.subprocess.poll() is None:
            try:
                self.subprocess.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                try:
                    self.subprocess.terminate()
                    self.subprocess.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    self.subprocess.kill()
                except OSError:
                    pass
        self.subprocess = None

    def close(self):
        with self._state_lock:
            if self._closed:
                return
            self._closed = True

        if self._writer_thread is not None and self._writer_thread.is_alive():
            self.log_queue.put(self._stop_sentinel)
            self._writer_thread.join(timeout=2.0)

        with self._state_lock:
            if self._pipe_writer is not None:
                try:
                    self._pipe_writer.close()
                except (OSError, BrokenPipeError):
                    pass
                self._pipe_writer = None

            self._terminate_subprocess_locked()

        super().close()