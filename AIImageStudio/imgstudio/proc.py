"""Child processes that end together: each command and everything it starts share one job object."""
import ctypes
import subprocess
import threading
from ctypes import wintypes

CREATE_NO_WINDOW = 0x08000000


class _BasicLimits(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _BasicLimits), ("IoInfo", ctypes.c_uint64 * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


_JOB_EXTENDED_LIMITS = 9
_KILL_ON_JOB_CLOSE = 0x2000
_PROCESS_SET_QUOTA_AND_TERMINATE = 0x0100 | 0x0001
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateJobObjectW.restype = wintypes.HANDLE
_kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
_kernel32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
_kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
_kernel32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
_kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)


def job_for(pid):
    """A job object holding the process, so it and everything it starts end together; None if Windows refuses.

    Closing the job (close_job) ends whatever is still in it, and so does Windows when Cinema 4D exits."""
    job = _kernel32.CreateJobObjectW(None, None)
    if not job:
        return None
    limits = _ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
    process = _kernel32.OpenProcess(_PROCESS_SET_QUOTA_AND_TERMINATE, False, pid)
    ok = bool(process) and bool(_kernel32.SetInformationJobObject(job, _JOB_EXTENDED_LIMITS, ctypes.byref(limits),
                                                                   ctypes.sizeof(limits)))
    ok = ok and bool(_kernel32.AssignProcessToJobObject(job, process))
    if process:
        _kernel32.CloseHandle(process)
    if not ok:
        _kernel32.CloseHandle(job)
        return None
    return job


def end_job(job):
    """Ends every process in the job now; the job itself stays open."""
    _kernel32.TerminateJobObject(job, 1)


def close_job(job):
    """Lets go of the job, which ends every process still in it."""
    _kernel32.CloseHandle(job)


def _drain(pipe, chunks):
    try:
        for chunk in iter(lambda: pipe.read1(65536), b""):
            chunks.append(chunk)
    except (OSError, ValueError):
        pass


def run(args, timeout, env=None, cwd=None):
    """Runs a short command; returns (exit code, stdout bytes, stderr bytes).

    Once the command exits, whatever it left running ends too, so a helper that inherited its output cannot keep the
    caller waiting. Past `timeout` seconds the command ends as well, and subprocess.TimeoutExpired is raised.
    """
    process = subprocess.Popen(list(args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               env=env, cwd=cwd, creationflags=CREATE_NO_WINDOW)
    job = job_for(process.pid)
    out, err = [], []
    readers = [threading.Thread(target=_drain, args=(process.stdout, out), daemon=True),
               threading.Thread(target=_drain, args=(process.stderr, err), daemon=True)]
    for reader in readers:
        reader.start()
    try:
        process.wait(timeout)
        timed_out = False
    except subprocess.TimeoutExpired:
        timed_out = True
    if job:
        close_job(job)
    elif process.poll() is None:
        process.kill()
    try:
        process.wait(5)
    except subprocess.TimeoutExpired:
        pass
    for reader, pipe in zip(readers, (process.stdout, process.stderr)):
        reader.join(1.0)
        if not reader.is_alive():
            # Still reading means a process outside the job holds the pipe; closing it under the reader could block.
            pipe.close()
    stdout, stderr = b"".join(out), b"".join(err)
    if timed_out:
        raise subprocess.TimeoutExpired(process.args, timeout, output=stdout, stderr=stderr)
    return process.returncode, stdout, stderr
