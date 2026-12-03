"""复核任务：检查点重放、取消、幂等、并发与预算。"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

from test_review import FakeReviewModel, _problem_record

from frame_pick.app import review as review_mod
from frame_pick.app import review_task
from frame_pick.ports.model_client import ModelError

CONFIG = {"base_url": "https://api.example.com/v1", "model": "fake-model", "api_key": "sk-test"}


class FlakyModel(FakeReviewModel):
    def __init__(self, fail_times: int = 1) -> None:
        self.fail_times = fail_times
        self.plan_calls = 0

    def plan_trace(self, context, history):
        self.plan_calls += 1
        if self.plan_calls <= self.fail_times:
            raise ModelError("timeout", "模型请求超时")
        return super().plan_trace(context, history)


class CountingModel(FakeReviewModel):
    def __init__(self) -> None:
        self.calls = 0

    def plan_trace(self, context, history):
        self.calls += 1
        return super().plan_trace(context, history)

    def judge_trace(self, context, history):
        self.calls += 1
        return super().judge_trace(context, history)

    def explain_trace(self, context, history, judgment):
        self.calls += 1
        return super().explain_trace(context, history, judgment)

    def generate_memo(self, context, history, judgment, explanation):
        self.calls += 1
        return super().generate_memo(context, history, judgment, explanation)


def _rec() -> dict:
    rec = _problem_record()
    
    return rec


def _save(state: dict, expected: int) -> None:
    review_task.save_task(state, expected)


def _drive(state: dict, rec: dict, client) -> dict:
    state = review_task.drive(state, rec, client, CONFIG, _save)
    expected = int(state["version"])
    state["version"] = expected + 1
    review_task.save_task(state, expected)
    return state


def _task(rec: dict, key: str) -> dict:
    state = review_task.new_task(rec, CONFIG, key, "1")
    created, _ = review_task.create_task(state)
    return created


def test_failure_resumes_without_replaying_finished_tool(monkeypatch):
    rec = _rec()
    executed: list[str] = []
    real = review_mod.execute_tool

    def spy(name, args, context):
        executed.append(name)
        return real(name, args, context)

    monkeypatch.setattr(review_mod, "execute_tool", spy)
    model = FlakyModel(fail_times=1)
    state = _task(rec, "resume-key")

    state = _drive(state, rec, model)
    assert state["status"] == "paused"
    assert "超时" in state["last_error"]
    assert executed == ["record_context"]
    assert len(state["journal"]) == 1

    state["status"] = "running"
    state["last_error"] = ""
    state = _drive(state, rec, model)
    assert state["status"] == "done"
    assert executed.count("record_context") == 1
    assert state["result"]["tool_trace"][-1]["tool"] == "finish"


def test_cancel_stops_before_next_call():
    rec = _rec()
    state = _task(rec, "cancel-key")
    state = _drive(state, rec, FlakyModel(fail_times=1))
    cancelled = review_task.cancel_task(state, int(state["version"]))
    model = CountingModel()
    after = _drive(cancelled, rec, model)
    assert after["status"] == "cancelled"
    assert model.calls == 0


def test_idempotency_key_reuses_task():
    rec = _rec()
    first = _task(rec, "same-key")
    again, is_new = review_task.create_task(review_task.new_task(rec, CONFIG, "same-key", "1"))
    assert is_new is False
    assert again["task_id"] == first["task_id"]


def test_concurrent_checkpoint_single_writer():
    rec = _rec()
    state = _task(rec, "concurrent-key")
    state = review_task.drive(state, rec, FlakyModel(fail_times=1), CONFIG, _save)
    expected = int(state["version"])

    def write(mark: str):
        copy = json.loads(json.dumps(state))
        copy["last_error"] = mark
        copy["version"] = expected + 1
        try:
            review_task.save_task(copy, expected)
            return "ok"
        except review_task.TaskConflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(write, ["a", "b"]))
    assert sorted(results) == ["conflict", "ok"]


def test_budget_stops_before_model_call():
    rec = _rec()
    state = _task(rec, "budget-key")
    state["model_calls"] = review_task.MAX_MODEL_CALLS
    model = CountingModel()
    state = _drive(state, rec, model)
    assert state["status"] == "paused"
    assert "上限" in state["last_error"]
    assert model.calls == 0


