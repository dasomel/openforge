"""What happens when a detached agent or test run finishes: classify, cool down, count, validate, complete."""
from . import classify, executor, models

RETRY = "retry"
MODEL_ERR = ("invalid model selection", "model not found", "unknown model", "does not exist")
TRANSIENT_STREAK = 3  # R6: consecutive transient failures on one agent group before it is cooled down


class Outcomes:
    """Mixin for Loop: needs self.cfg, self.runner, self.store."""

    def _agent_finished(self, state, rec, run, code, out, now):
        key = state["current"]
        kind, reset = classify.classify(code, out, now)
        att = rec["attempts"][-1]
        att.update(ended=now, classification=kind, exit_code=code)
        self.store.event("result", key=key, agent=run["agent"], model=run["model"], classification=kind, exit_code=code)
        if kind != "transient":
            rec["streak"] = None
        if kind == "quota":  # not counted: cooldown the whole quota group, next candidate takes over
            reset = reset or models.probe_reset(self.runner, self.cfg, run["group"], now)
            until = reset if reset and reset > now else now + self.cfg["backoff_base_s"]
            state["models"][run["group"]] = {"until": until, "reason": "quota"}
            self.store.event("quota_exhausted", group=run["group"], until=until)
            return RETRY
        if kind == "auth_config":  # not counted: disable the model (or agent) until `reset-model`
            target = f"{run['agent']}/{run['model']}" if any(m in out.lower() for m in MODEL_ERR) else run["agent"]
            state["models"][target] = {"disabled": True, "reason": out.strip()[-200:]}
            self.store.event("auth_error", target=target)
            return RETRY
        if kind == "transient":
            return self._transient(state, rec, run, code, now)
        if kind == "failed":
            return self._count(state, rec, now, f"agent failed (exit {code})")
        return self._validate(state, rec, now)

    def _transient(self, state, rec, run, code, now):
        """R6: infrastructure trouble is not the issue's fault: bounded by max_transient, never by max_attempts."""
        rec["transient"] = rec.get("transient", 0) + 1
        streak = rec.get("streak") or {}
        n = streak["n"] + 1 if streak.get("group") == run["group"] else 1
        rec["streak"] = {"group": run["group"], "n": n}
        self.store.event("transient_error", key=state["current"], exit_code=code, total=rec["transient"], streak=n)
        if rec["transient"] >= self.cfg["max_transient"]:
            return self._fail(state, rec, now, f"{rec['transient']} transient failures (last exit {code})")
        if n >= TRANSIENT_STREAK:  # let another agent take over instead of hammering a sick one
            until = now + self.cfg["transient_cooldown_s"]
            state["models"][run["group"]] = {"until": until, "reason": "transient"}
            rec["streak"], rec["retry_after"] = None, 0
            self.store.event("transient_cooldown", group=run["group"], until=until)
        else:
            rec["retry_after"] = now + min(self.cfg["transient_backoff_s"] * 2 ** (rec["transient"] - 1),
                                           self.cfg["backoff_max_s"])
        return RETRY

    def _validate(self, state, rec, now):
        key = state["current"]
        result, problems = executor.parse_result(rec["worktree"]["path"])
        if result and result["status"] != "resolved":
            rec.update(status="blocked", reason=result["blocker"], blocked_at=now, summary=result["summary"])
            state["current"] = None
            self.store.event("status_change", key=key, status="blocked", reason=result["blocker"])
            return RETRY
        if result:
            rec.update(selected=result["selected"], options=result["options"], summary=result["summary"],
                       worker_tests=result["tests"])
            problems = executor.git_problems(self.runner, rec["worktree"])
        if problems:
            return self._count(state, rec, now, "; ".join(problems))
        rec["status"] = "validating"
        self.store.event("result_accepted", key=key, selected=result["selected"]["name"])
        return self._launch_tests(state, rec, now)

    def _tests_finished(self, state, rec, run, code, out, now):
        key = state["current"]
        test = {"command": " ".join(run["command"]), "exit_code": code, "tail": out[-1500:]}
        self.store.event("test_result", key=key, exit_code=code)
        if code == 0:
            return self._done(state, rec, now, "full", test)
        return self._count(state, rec, now, f"loop-run tests failed (exit {code}): {out[-800:]}")

    def _done(self, state, rec, now, validation, test):
        rec.update(status="done", validation=validation, tests=test, ended=now)
        self.store.event("validated", key=state["current"], validation=validation)
        self.store.event("status_change", key=state["current"], status="done")
        state["current"], state["discovery_at"] = None, 0  # next pick re-discovers (new criticals jump)
        return RETRY

    def _count(self, state, rec, now, feedback):
        """An attempt that failed through no quota/auth/infrastructure fault: counted, bounded by max_attempts."""
        rec["counted"] += 1
        rec["feedback"] = feedback
        rec["status"] = "in_progress"
        if rec["counted"] >= self.cfg["max_attempts"]:
            return self._fail(state, rec, now, feedback)
        self.store.event("attempt_failed", key=state["current"], counted=rec["counted"], reason=feedback)
        return RETRY

    def _fail(self, state, rec, now, reason):
        rec.update(status="failed", reason=reason, ended=now)
        self.store.event("status_change", key=state["current"], status="failed", reason=reason)
        state["current"] = None
        return RETRY
