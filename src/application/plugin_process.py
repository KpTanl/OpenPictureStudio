"""插件进程：启动、交接照片、超时、取消和回收。不认识工作流，也不认识界面。"""

from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import CancelledError
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import json
import math
from multiprocessing import shared_memory
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import subprocess
import sys
from threading import Condition, Thread, Timer
from time import monotonic, sleep
import uuid

import numpy as np

from .plugin_runner import LARGE_SEGMENT, arrays
from .system_profile import disable_power_throttling

IDLE_SECONDS = 30   # 空闲这么久就结束进程
PROCESSES = 2       # 一个插件最多同时开几个：导出占着一个时，编辑还能用另一个
STARTUP_SECONDS = 60
LOG_BYTES = 1024 ** 2


class PluginFailure(RuntimeError):
    """插件自己出的错；内容是错误的最后一行，直接给用户看。"""


class PluginTimeout(PluginFailure):
    pass


class PluginStopped(CancelledError):
    """取消时进程还要算很久，得把它结束掉。"""


def runner_command(mode, root, entry):
    arguments = [mode, str(root), str(entry)]
    if getattr(sys, "frozen", False):
        return [sys.executable, "--ops-plugin-runner", *arguments]
    from . import plugin_runner
    return [sys.executable, "-I", plugin_runner.__file__, *arguments]


def packed(pixels):
    """在内存里排成连续的 H×W×3。从显卡读回的照片三个通道是分开放的。"""
    if pixels.flags.c_contiguous:
        return pixels
    import cv2
    return cv2.merge([np.ascontiguousarray(pixels[..., channel]) for channel in range(3)])


class _Job:
    """Windows 的作业对象：插件连同它自己再开的进程一起结束。OPS 意外退出时，系统也会结束它们。"""

    class _Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION，这里只用到 flags
        _fields_ = [("before", ctypes.c_byte * 16), ("flags", wintypes.DWORD), ("after", ctypes.c_byte * 124)]

    class _Counts(ctypes.Structure):  # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION，这里只用到 active
        _fields_ = [("before", ctypes.c_byte * 40), ("active", wintypes.DWORD), ("after", wintypes.DWORD)]

    def __init__(self, process):
        self._api = api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.CreateJobObjectW.restype = wintypes.HANDLE
        limits = self._Limits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        self._handle = wintypes.HANDLE(api.CreateJobObjectW(None, None))
        api.SetInformationJobObject(self._handle, 9, ctypes.byref(limits), ctypes.sizeof(limits))
        api.AssignProcessToJobObject(self._handle, wintypes.HANDLE(int(process._handle)))

    def stop(self):
        self._api.TerminateJobObject(self._handle, 1)
        counts, deadline = self._Counts(), monotonic() + 5
        while (self._api.QueryInformationJobObject(self._handle, 1, ctypes.byref(counts), ctypes.sizeof(counts), None)
               and counts.active and monotonic() < deadline):
            sleep(.002)
        self._api.CloseHandle(self._handle)


def _spawn(command, folder, log, **streams):
    try:
        process = subprocess.Popen(command, cwd=folder, stderr=log,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **streams)
    except OSError as error:
        raise PluginFailure(str(error)) from None
    process.job = _Job(process) if os.name == "nt" else None
    disable_power_throttling(process)
    return process


def _stop(process):
    if process.job is not None:
        process.job.stop()
        process.job = None
    elif process.poll() is None:
        process.kill()
    process.wait()


def _last_line(path):
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - 4096))
        lines = [line.strip() for line in stream.read().decode("utf-8", "replace").splitlines() if line.strip()]
    return lines[-1][:300] if lines else ""


def _check_running(started, timeout, cancelled, *logs):
    if cancelled():
        raise CancelledError()
    if monotonic() - started > timeout:
        raise PluginTimeout(f"{timeout:g}")
    if any(path.stat().st_size > LOG_BYTES for path in logs):
        raise PluginFailure("the plugin printed more than 1 MB")


def run_script(command, folder, request, timeout, cancelled):
    """运行一次脚本或程序：请求从标准输入给，答复从标准输出取。"""
    log, output = folder / "plugin.log", folder / "stdout.json"
    with ((folder / "request.json").open("w+", encoding="utf-8") as stdin, output.open("wb") as stdout,
            log.open("wb") as stderr):
        json.dump(request, stdin, allow_nan=False)
        stdin.flush()
        stdin.seek(0)
        started = monotonic()
        process = _spawn(command, folder, stderr, stdin=stdin, stdout=stdout)
        try:
            while True:
                try:
                    process.wait(.02)
                    break
                except subprocess.TimeoutExpired:
                    _check_running(started, timeout, cancelled, output, log)
        finally:
            _stop(process)
    if process.returncode:
        raise PluginFailure(_last_line(log) or f"exit code {process.returncode}")
    try:
        return json.loads(output.read_bytes())
    except ValueError:
        raise PluginFailure("the plugin did not answer with JSON") from None


class _Segment:
    """一块重复用的共享内存，照片和结果先后都放在里面；不够大时换一块。"""

    def __init__(self):
        self._memory = None

    def write(self, values, results):
        """放进照片，留得下结果；返回这块内存的名字。"""
        shapes = [value.shape for value in values]
        size = max(sum(math.prod(shape) for shape in group) * 4 for group in (shapes, results))
        if self._memory is None or self._memory.size < size:
            self.close()
            self._memory = shared_memory.SharedMemory(create=True, size=size)
        for view, value in zip(arrays(self._memory.buf, shapes), values):
            np.copyto(view, value)
        return self._memory.name

    def read(self, shapes):
        return [view.copy() for view in arrays(self._memory.buf, shapes)]

    def trim(self):
        if self._memory is not None and self._memory.size > LARGE_SEGMENT:
            self.close()

    def close(self):
        if self._memory is not None:
            self._memory.close()
            self._memory = None


class PluginProcess:
    """留着重复用的插件进程，一次算一张。"""

    def __init__(self, command, folder, cancelled):
        started = monotonic()
        self._log = folder / f"{uuid.uuid4().hex}.log"
        with self._log.open("wb") as log:
            self._process = _spawn(command, folder, log, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   encoding="utf-8", bufsize=1)
        self._replies = SimpleQueue()
        self._segment = _Segment()
        self._seconds = OrderedDict()  # 每个工具每种尺寸上一次用了多久
        Thread(target=self._read, name="ops-plugin-replies", daemon=True).start()
        try:
            self._receive(STARTUP_SECONDS, cancelled)
        except BaseException:
            self.close()
            raise
        self.startup_seconds = monotonic() - started

    def _read(self):
        for line in self._process.stdout:
            self._replies.put(line)
        self._replies.put(None)

    def _receive(self, timeout, cancelled):
        started = monotonic()
        while True:
            try:
                line = self._replies.get(timeout=.02)
                break
            except Empty:
                _check_running(started, timeout, cancelled, self._log)
        if line is None:
            raise PluginFailure(_last_line(self._log) or f"exit code {self._process.wait()}")
        reply = json.loads(line)
        if "error" in reply:
            raise PluginFailure(reply["error"][:300])
        return reply

    def run(self, pixels, alpha, params, info, size, timeout, cancelled):
        """返回 (像素, 透明度或 None, 插件自己用的秒数)。"""
        values = [pixels] if alpha is None else [pixels, alpha]
        shapes = [(size[1], size[0], 3), (size[1], size[0])]
        try:
            job = {"memory": self._segment.write(values, shapes), "input": [value.shape for value in values],
                   "output": shapes, "params": params, "info": info}
            started, key = monotonic(), (info["node_id"], pixels.shape)
            self._process.stdin.write(json.dumps(job, allow_nan=False) + "\n")
            self._process.stdin.flush()
            try:
                reply = self._receive(timeout, cancelled)
            except CancelledError:
                self._finish_or_stop(self._seconds.get(key, math.inf) - (monotonic() - started))
                raise
            self._seconds[key] = monotonic() - started
            self._seconds.move_to_end(key)
            if len(self._seconds) > 16:
                self._seconds.popitem(last=False)
            values = self._segment.read(shapes if reply["alpha"] else shapes[:1])
            return values[0], values[1] if reply["alpha"] else None, reply["seconds"]
        except OSError:
            raise PluginFailure(_last_line(self._log) or "the plugin process ended") from None
        finally:
            self._segment.trim()

    def _finish_or_stop(self, left):
        """取消后，剩下的时间比重开一个进程还短就等它算完，进程留给下一次用；否则结束它。"""
        if left > self.startup_seconds:
            raise PluginStopped()
        try:
            self._receive(max(left, 0) + self.startup_seconds, lambda: False)
        except PluginFailure:
            raise PluginStopped() from None

    def close(self):
        _stop(self._process)
        for stream in (self._process.stdin, self._process.stdout):
            try:
                stream.close()
            except OSError:
                pass
        self._segment.close()


class PluginHost:
    """一个插件包的进程：留一个空闲的重复用，一段时间没用就结束。command 每次启动进程时调用，返回命令行。"""

    def __init__(self, command, folder):
        self._command, self._folder = command, Path(folder)
        self._condition = Condition()
        self._idle, self._running, self._closed = None, 0, False
        self._timer = None

    @contextmanager
    def borrow(self, cancelled):
        process, keep = self._take(cancelled), False
        try:
            if process is None:
                process = PluginProcess(self._command(), self._folder, cancelled)
            yield process
            keep = True
        except PluginStopped:
            raise CancelledError() from None
        except CancelledError:
            keep = True
            raise
        finally:
            self._give(process, keep)

    def _take(self, cancelled):
        with self._condition:
            while True:
                if self._closed or cancelled():
                    raise CancelledError()
                if self._idle is not None:
                    process, self._idle = self._idle, None
                    self._running += 1
                    return process
                if self._running < PROCESSES:
                    self._running += 1
                    return None
                self._condition.wait(.02)

    def _give(self, process, keep):
        with self._condition:
            self._running -= 1
            if process is not None and keep and not self._closed and self._idle is None:
                self._idle, process = process, None
                if self._timer is not None:
                    self._timer.cancel()
                self._timer = Timer(IDLE_SECONDS, self._expire, (self._idle,))
                self._timer.daemon = True
                self._timer.start()
            self._condition.notify_all()
        if process is not None:
            process.close()

    def _expire(self, process):
        with self._condition:
            if self._idle is not process:
                return
            self._idle = None
        process.close()

    def close(self):
        with self._condition:
            self._closed = True
            process, self._idle = self._idle, None
            if self._timer is not None:
                self._timer.cancel()
            self._condition.notify_all()
        if process is not None:
            process.close()
