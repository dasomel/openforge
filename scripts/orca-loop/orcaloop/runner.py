"""Injectable process runner and clock: the only place that touches subprocess, signals or time."""
import os
import signal
import subprocess
import time
from collections import namedtuple

Result = namedtuple("Result", "code out")

# D2: wrapper survives the parent (start_new_session) and records the exit code atomically.
WRAPPER = 'log=$0; ef=$1; shift; "$@" >"$log" 2>&1 </dev/null; echo $? >"$ef.tmp"; mv "$ef.tmp" "$ef"'


class Clock:
    def now(self):
        return time.time()

    def sleep(self, seconds):
        time.sleep(seconds)


class Runner:
    def __init__(self):
        self._children = {}  # Popen handles of runs started by this process (reaped via poll)

    def run(self, argv, cwd=None, timeout=120):
        """Run to completion; code 127 if missing, 124 on timeout. Stdout and stderr are merged."""
        try:
            proc = subprocess.run(argv, cwd=cwd, timeout=timeout, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
        except FileNotFoundError as exc:
            return Result(127, f"command not found: {exc}")
        except subprocess.TimeoutExpired:
            return Result(124, f"timeout after {timeout}s")
        return Result(proc.returncode, proc.stdout)

    def spawn(self, argv, log, exit_file, cwd):
        proc = subprocess.Popen(["sh", "-c", WRAPPER, str(log), str(exit_file), *argv], cwd=cwd,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)
        self._children[proc.pid] = proc
        return proc.pid

    @staticmethod
    def start_time(pid):
        """R5: `ps` start stamp; with the pid it identifies a process even after the OS recycles the pid."""
        res = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             stdin=subprocess.DEVNULL, text=True)
        return res.stdout.strip() or None

    def alive(self, pid, start=None):
        child = self._children.get(pid)
        if child:
            if child.poll() is not None:
                del self._children[pid]
                return False
            return True
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return False  # not ours: our own detached runs are always signalable
        return start is None or self.start_time(pid) == start

    def kill(self, pid, start=None, force=False):
        """R5: signal the run's process group, but only if the pid still belongs to the recorded process."""
        if not self.alive(pid, start):
            return
        try:
            os.killpg(pid, signal.SIGKILL if force else signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
