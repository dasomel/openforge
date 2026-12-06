"""Persistent state: atomic JSON, fcntl single-writer lock, append-only JSONL history."""
import fcntl
import json
import os
from pathlib import Path

VERSION = 1


class LockError(Exception):
    """Another orca-loop process holds the state lock."""


def default_dir():
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return Path(base) / "openforge" / "orca-loop"


def fresh():
    return {"version": VERSION, "issues": {}, "models": {}, "usage": {}, "pause": None, "current": None,
            "run": None, "discovery_at": 0, "backoff": 0, "seq": 0, "login": None, "retry_after": 0}


class Store:
    def __init__(self, directory, clock):
        self.dir = Path(directory)
        self.clock = clock
        self.runs = self.dir / "runs"
        self._lock = None

    def _ensure(self):
        self.runs.mkdir(parents=True, exist_ok=True)  # lazy: read-only commands leave no trace

    def acquire(self):
        """D2: one writer per state dir; a second process fails fast instead of racing."""
        self._ensure()
        handle = open(self.dir / "lock", "a+")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            raise LockError(f"state dir {self.dir} is locked by another orca-loop process") from None
        handle.seek(0)
        handle.truncate()
        handle.write(str(os.getpid()))
        handle.flush()
        self._lock = handle

    def release(self):
        if self._lock:
            fcntl.flock(self._lock, fcntl.LOCK_UN)
            self._lock.close()
            self._lock = None

    def load(self, recover=False):
        """recover=True (mutating ticks only): a corrupt state.json is set aside and rebuilt from history (R17)."""
        path = self.dir / "state.json"
        if not path.exists():
            return fresh()
        try:
            state = json.loads(path.read_text())
            if not isinstance(state, dict):
                raise ValueError("state.json is not an object")
        except ValueError:
            if not recover:
                raise
            return self._recover(path)
        if state.get("version") != VERSION:
            raise ValueError(f"unsupported state version {state.get('version')}")
        return state

    def _recover(self, path):
        """R17: keep the broken file, start fresh, and rebuild done/has_pr keys so nothing is processed twice."""
        aside = path.with_name(f"state.json.corrupt-{int(self.clock.now())}")
        os.replace(path, aside)
        state = fresh()
        last = {}
        for ev in self.history():
            if ev.get("kind") == "status_change" and "key" in ev:
                last[ev["key"]] = ev.get("status")
        for key, status in last.items():
            if status in ("done", "has_pr"):
                repo, _, number = key.rpartition("#")
                state["issues"][key] = {"status": status, "repo": repo, "number": int(number), "attempts": [],
                                        "counted": 0, "restored": True}
        self.event("state_recovered", moved_to=str(aside), restored=sorted(state["issues"]))
        return state

    def save(self, state):
        self.write_json("state.json", state)

    def write_json(self, name, data):
        self._ensure()
        path = self.dir / name
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w") as handle:
            json.dump(data, handle, indent=1, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)

    def read_json(self, name, default):
        path = self.dir / name
        return json.loads(path.read_text()) if path.exists() else default

    def event(self, kind, **data):
        self._ensure()
        record = {"ts": self.clock.now(), "kind": kind, **data}
        with open(self.dir / "history.jsonl", "a") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")

    def history(self):
        path = self.dir / "history.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
