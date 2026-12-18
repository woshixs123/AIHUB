"""Queue safety at commit, restart and cancellation boundaries."""

from datetime import UTC, datetime

import pytest

from app.models import TrainingRun
from app.services import training, training_slot
from app.services import training_queue as queue


async def test_fifo_ties_and_running_slot(db_session, monkeypatch, tmp_path):
    monkeypatch.setattr(training, "run_dir", lambda rid: tmp_path / str(rid))
    when = datetime.now(UTC)
    runs = [TrainingRun(name=str(i), status="queued", created_at=when) for i in range(3)]
    db_session.add_all(runs)
    await db_session.flush()
    assert (await queue.claim(db_session)).id == runs[0].id
    assert await queue.claim(db_session) is None
    await training.cancel_run(db_session, runs[0])
    assert runs[0].phase == "stopping"
    assert await queue.claim(db_session) is None
    await training.sync_run(db_session, runs[0])
    assert runs[0].phase == "cancelled"
    assert (await queue.claim(db_session)).id == runs[1].id
    assert runs[2].phase == "waiting"


async def test_restarted_dispatcher_does_not_spawn_twice(db_session, monkeypatch, tmp_path):
    monkeypatch.setattr(training, "run_dir", lambda rid: tmp_path)
    run = TrainingRun(
        name="restart",
        status="running",
        phase="starting",
        config={
            "token": "original",
            "queue_version": 1,
            "launch_at": datetime.now(UTC).isoformat(),
        },
    )
    db_session.add(run)
    await db_session.flush()
    training._write_state(
        tmp_path / "identity.json", {"token": "other", "pid": 2, "pid_created": 42}
    )
    await training.sync_run(db_session, run)
    assert run.status == "running" and "pid" not in run.config
    training._write_state(
        tmp_path / "identity.json", {"token": "original", "pid": 123, "pid_created": 42}
    )
    monkeypatch.setattr(training, "_identity", lambda cfg: "unknown")
    with pytest.raises(RuntimeError, match="cannot verify"):
        await training.sync_run(db_session, run)
    assert run.status == "running"
    monkeypatch.setattr(training, "_identity", lambda cfg: "alive")
    await training.sync_run(db_session, run)
    assert run.config["pid"] == 123
    training._write_state(tmp_path / "state.json", {"token": "original", "status": "finished"})
    await training.sync_run(db_session, run)
    assert run.phase == "finalizing"
    await training.cancel_run(db_session, run)
    assert run.cancel_requested_at is None
    monkeypatch.setattr(training, "_identity", lambda cfg: "gone")
    monkeypatch.setattr(queue, "drained", lambda cfg: True)
    await training.sync_run(db_session, run)
    assert run.phase == "done" and run.status == "finished"


async def test_crash_and_late_cancel(db_session, monkeypatch, tmp_path):
    monkeypatch.setattr(training, "run_dir", lambda rid: tmp_path)
    run = TrainingRun(
        name="crash",
        status="running",
        phase="training",
        config={"token": "t", "queue_version": 1, "pid": 42, "pid_created": 0.1},
    )
    db_session.add(run)
    await db_session.flush()
    monkeypatch.setattr(training, "_identity", lambda cfg: "gone")
    monkeypatch.setattr(queue, "drained", lambda cfg: False)
    with pytest.raises(RuntimeError, match="waiting for child"):
        await training.sync_run(db_session, run)
    assert run.status == "running"
    monkeypatch.setattr(queue, "drained", lambda cfg: True)
    await training.sync_run(db_session, run)
    await training.cancel_run(db_session, run)
    assert run.termination_reason == "process_gone" and run.phase == "error"


def test_slot_exclusion(tmp_path):
    with training_slot.acquire(tmp_path):
        assert not training_slot.available(tmp_path)
    assert training_slot.available(tmp_path)
