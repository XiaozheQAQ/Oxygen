"""Windows x64. Run from workspace: python -B src/limited.py python -B src/train.py

The job limits committed bytes across all descendants. The separate host RAM
and project file-size monitors are sampled safeguards, not OS-level quotas.
"""
import ctypes as ct
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import psutil

WORK = Path(__file__).resolve().parents[1]
GB = 1_000_000_000
JOB_LIMIT = 32 * GB
RAM_STOP = 31 * GB
DISK_STOP = 80 * GB


def project_bytes():
    total = 0
    pending = [WORK.parent]
    while pending:
        try:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    try:
                        stat = entry.stat(follow_symlinks=False)
                        if stat.st_file_attributes & 0x400:  # no reparse points
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(entry.path)
                        else:
                            total += stat.st_size
                    except FileNotFoundError:
                        pass
        except FileNotFoundError:
            pass
    return total


def run(args):
    import _winapi
    from ctypes import wintypes as w

    class Basic(ct.Structure):
        _fields_ = [('times', ct.c_int64 * 2), ('flags', w.DWORD),
                    ('working_sets', ct.c_size_t * 2), ('processes', w.DWORD),
                    ('affinity', ct.c_size_t), ('priority', w.DWORD), ('schedule', w.DWORD)]

    class Extended(ct.Structure):
        _fields_ = [('basic', Basic), ('io', ct.c_uint64 * 6),
                    ('process_limit', ct.c_size_t), ('job_limit', ct.c_size_t),
                    ('process_peak', ct.c_size_t), ('job_peak', ct.c_size_t)]

    kernel = ct.WinDLL('kernel32', use_last_error=True)
    def api(name, result, *params):
        f = getattr(kernel, name)
        f.restype, f.argtypes = result, params
        return f

    def check(ok):
        if not ok:
            raise ct.WinError(ct.get_last_error())
        return ok

    create = api('CreateJobObjectW', w.HANDLE, w.LPVOID, w.LPCWSTR)
    configure = api('SetInformationJobObject', w.BOOL, w.HANDLE, ct.c_int, w.LPVOID, w.DWORD)
    query = api('QueryInformationJobObject', w.BOOL, w.HANDLE, ct.c_int, w.LPVOID, w.DWORD, w.LPVOID)
    assign = api('AssignProcessToJobObject', w.BOOL, w.HANDLE, w.HANDLE)
    resume = api('ResumeThread', w.DWORD, w.HANDLE)
    stats = Extended()
    stats.basic.flags = 0x200 | 0x2000  # JOB_MEMORY | KILL_ON_JOB_CLOSE
    stats.job_limit = JOB_LIMIT
    env = os.environ.copy()
    for key, folder in [('TEMP','tmp'), ('TMP','tmp'), ('HF_HOME','cache/hf'),
                        ('HF_HUB_CACHE','cache/hf/hub'), ('TORCH_HOME','cache/torch'),
                        ('PIP_CACHE_DIR','cache/pip')]:
        path = WORK / folder
        path.mkdir(exist_ok=True, parents=True)
        env[key] = str(path)
    log = WORK / 'logs' / 'resources.jsonl'
    log.parent.mkdir(exist_ok=True, parents=True)
    start = time.monotonic()
    record = dict(start_utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                  program=Path(args[0]).name, script=next((Path(a).name for a in args[1:]
                  if a.endswith('.py')), None), limit_commit_bytes=JOB_LIMIT,
                  host_used_peak_bytes=0, project_peak_bytes=0, job_commit_peak_bytes=0)
    job = check(create(None, None))
    proc = thread = None
    attached = False
    try:
        check(configure(job, 9, ct.byref(stats), ct.sizeof(stats)))
        executable = shutil.which(args[0])
        if not executable:
            raise FileNotFoundError(args[0])
        # Keep the initial thread suspended until the entire process tree is bound.
        proc, thread, _, _ = _winapi.CreateProcess(
            executable, subprocess.list2cmdline(args), None, None, True,
            0x00000004, env, None, subprocess.STARTUPINFO())
        check(assign(job, proc))
        attached = True
        next_disk = 0
        started = done = False
        while True:
            used = psutil.virtual_memory().used
            record['host_used_peak_bytes'] = max(record['host_used_peak_bytes'], used)
            check(query(job, 9, ct.byref(stats), ct.sizeof(stats), None))
            record['job_commit_peak_bytes'] = stats.job_peak
            if done or time.monotonic() >= next_disk:
                size = project_bytes()
                record['project_peak_bytes'] = max(record['project_peak_bytes'], size)
                next_disk = time.monotonic() + 1
            if used >= RAM_STOP or size >= DISK_STOP:
                record['stop'] = 'host_ram' if used >= RAM_STOP else 'project_disk'
                print('Oxygen limit reached:', record['stop'], file=sys.stderr)
                record['exit_code'] = 75
                return 75
            if done:
                record['exit_code'] = _winapi.GetExitCodeProcess(proc)
                return record['exit_code']
            if not started:
                check(resume(thread) != 0xffffffff)
                started = True
            done = _winapi.WaitForSingleObject(proc, 200) == 0
    finally:
        if proc and not attached:
            _winapi.TerminateProcess(proc, 1)
        for handle in (job, thread, proc):
            if handle:
                _winapi.CloseHandle(handle)
        record['seconds'] = round(time.monotonic()-start, 3)
        with log.open('a', encoding='utf8') as output:
            output.write(json.dumps(record, ensure_ascii=False)+'\n')


if __name__ == '__main__':
    if len(sys.argv) < 2 or sys.platform != 'win32' or ct.sizeof(ct.c_void_p) != 8:
        sys.exit('Windows x64: python -B src/limited.py python -B src/train.py')
    sys.exit(run(sys.argv[1:]))
