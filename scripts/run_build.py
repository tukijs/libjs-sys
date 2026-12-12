#!/usr/bin/env python3
"""Run one incremental build with four jobs and a system memory cutoff.

Usage: python scripts/run_build.py cargo check --workspace
On Windows the supervisor and all descendants belong to a kill-on-close Job Object.
Cancellation uses that job, never taskkill or a subprocess tree walk.
"""

import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def windows_memory():
    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
            (name, ctypes.c_uint64) for name in
            ("physical", "available", "commit", "commit_available", "virtual", "virtual_available", "extended")
        ]

    status = Status()
    status.length = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise ctypes.WinError()
    return {
        "physical_percent": round(100 * (1 - status.available / status.physical), 1),
        "commit_percent": round(100 * (1 - status.commit_available / status.commit), 1),
    }


def windows_job():
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]

    class Basic(ctypes.Structure):
        _fields_ = [
            ("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
            ("flags", wintypes.DWORD), ("minimum", ctypes.c_size_t),
            ("maximum", ctypes.c_size_t), ("active", wintypes.DWORD),
            ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
            ("scheduling", wintypes.DWORD),
        ]

    class Extended(ctypes.Structure):
        _fields_ = [
            ("basic", Basic), ("io", ctypes.c_uint64 * 6),
            ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
            ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t),
        ]

    job = kernel.CreateJobObjectW(None, None)
    limits = Extended()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not job or not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
        raise ctypes.WinError(ctypes.get_last_error())
    # Assign this dedicated supervisor before spawning, so children cannot escape
    # between process creation and assignment. Nested jobs require Windows 8+.
    if not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
        raise ctypes.WinError(ctypes.get_last_error())

    def abort(code):
        sys.stdout.flush()
        sys.stderr.flush()
        if not kernel.TerminateJobObject(job, code):
            raise ctypes.WinError(ctypes.get_last_error())

    # Keep the handle open for the lifetime of this dedicated process. On exit,
    # Windows closes it and terminates any descendants still holding resources.
    return abort


def critical(memory):
    return memory["physical_percent"] >= 85 or memory["commit_percent"] >= 90


def main(repository=None):
    command = sys.argv[1:]
    if not command:
        raise SystemExit(__doc__)
    repository = repository or Path(__file__).resolve().parents[1]
    target = repository / "target"
    target.mkdir(exist_ok=True)
    # OS locks release even after a crash. Never delete artifacts or trust a stale PID.
    with (target / "build-supervisor.lock").open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            if os.fstat(lock.fileno()).st_size == 0:
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise SystemExit("Another supervised build is running")
            abort = windows_job()
            memory = windows_memory()
            if critical(memory):
                raise SystemExit(f"Build refused at critical memory usage: {memory}")
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

        environment = os.environ | {
            "CARGO_BUILD_JOBS": "4", "CMAKE_BUILD_PARALLEL_LEVEL": "4",
            "TUKI_BUILD_SUPERVISED": "1",
        }
        print(f"Build supervisor: four jobs, command {command}", flush=True)
        child = subprocess.Popen(command, env=environment, start_new_session=os.name != "nt")
        with (target / "build-resources.jsonl").open("a", encoding="utf-8") as log:
            try:
                while child.poll() is None:
                    if os.name == "nt":
                        memory = windows_memory()
                        log.write(json.dumps({"time": time.time(), "pid": child.pid, **memory}) + "\n")
                        log.flush()
                        if critical(memory):
                            print(f"Aborting build at memory cutoff: {memory}", file=sys.stderr, flush=True)
                            abort(125)
                    time.sleep(1)
            except BaseException:
                if os.name == "nt":
                    abort(130)
                else:
                    import signal
                    os.killpg(child.pid, signal.SIGKILL)
                raise
        return child.returncode


if __name__ == "__main__":
    sys.exit(main())
