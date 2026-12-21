"""Resource monitoring contracts across NVML, the watchdog, and multiple API workers."""

import asyncio
import json
import sys
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import deps
from app.api.v1 import admin
from app.models import TrainingRun
from app.services import system_monitor as sm
from app.services import training, training_log


def test_disk_capacity_cache_no_nvml_and_cpu_warmup(monkeypatch):
    import psutil

    sampler = sm.Sampler()
    monkeypatch.setitem(sys.modules, "pynvml", None)
    disk = Mock(return_value=SimpleNamespace(total=100, used=60, free=40, percent=60))
    monkeypatch.setattr(psutil, "disk_usage", disk)
    monkeypatch.setattr(psutil, "cpu_percent", Mock(side_effect=[0, 42, 10]))
    counters = Mock()
    monkeypatch.setattr(psutil, "disk_io_counters", counters)
    monkeypatch.setattr(sm, "time", SimpleNamespace(monotonic=Mock(side_effect=[0, 4, 31])))
    first = sampler.sample()
    assert not {"gpu_pct", "cpu_pct"} & first.keys()
    assert first["disk_free"] == 40
    disk.assert_called_once_with(str(sm.settings.data_root))
    disk.return_value = SimpleNamespace(total=100, used=75, free=25, percent=75)
    second = sampler.sample()
    assert second["cpu_pct"] == 42
    assert second["disk_free"] == 40
    assert disk.call_count == 1
    third = sampler.sample()
    assert (third["disk_total"], third["disk_used"], third["disk_free"]) == (100, 75, 25)
    snapshot = json.loads(sm.History().record(datetime.now(UTC), third))
    assert snapshot["peaks"]["900"]["disk_pct"]["value"] == 75
    assert not {"read_bps", "write_bps"} & snapshot["current"].keys()
    counters.assert_not_called()
    assert disk.call_count == 2


def test_gpu_disconnect_and_reconnect(monkeypatch):
    nv = Mock(NVML_TEMPERATURE_GPU=0, NVMLError_NotSupported=NotImplementedError)
    nv.nvmlDeviceGetName.return_value = "board"
    nv.nvmlSystemGetDriverVersion.return_value = "1"
    nv.nvmlDeviceGetUtilizationRates.return_value = SimpleNamespace(gpu=80)
    nv.nvmlDeviceGetTemperature.return_value = 56
    mem = SimpleNamespace(used=6, total=8)
    nv.nvmlDeviceGetMemoryInfo.side_effect = [mem, mem, RuntimeError("driver lost"), mem]
    monkeypatch.setitem(sys.modules, "pynvml", nv)
    gpu = sm.GPU()
    assert gpu.read(0)["vram_pct"] == 75
    assert gpu.read(2)["gpu_pct"] == 80
    assert nv.nvmlDeviceGetName.call_count == 1
    assert gpu.read(4) == gpu.read(63) == {}
    assert nv.nvmlInit.call_count == nv.nvmlShutdown.call_count == 1
    assert gpu.read(64)["gpu_temp"] == 56
    gpu.close()
    assert nv.nvmlInit.call_count == nv.nvmlShutdown.call_count == 2


def test_window_timestamps_expire_independently():
    history = sm.History()
    start = datetime.now(UTC)
    invalid = json.loads(history.record(start, {"cpu_pct": float("nan"), "gpu_pct": 101}))
    assert invalid["current"] == invalid["peaks"]["runtime"] == {}
    history.record(start, {"gpu_pct": 98, "gpu_temp": 41})
    later = start + timedelta(seconds=899)
    history.record(later, {"gpu_pct": 65, "gpu_temp": 50})
    peaks = json.loads(history.record(start + timedelta(seconds=900), {}))["peaks"]
    assert peaks["900"]["gpu_pct"] == {"value": 65, "at": later.isoformat()}
    assert peaks["3600"]["gpu_pct"]["value"] == 98
    assert peaks["runtime"]["gpu_temp"]["at"] == later.isoformat()
    peaks = json.loads(history.record(start + timedelta(seconds=4500), {}))["peaks"]
    assert not peaks["900"] and not peaks["3600"]
    assert peaks["runtime"]["gpu_pct"]["value"] == 98


def test_log_counters_exclude_cached_bytes(tmp_path):
    log = tmp_path / "train.log"
    log.write_bytes(b"a" * 100000)
    before = training_log.read_bytes()
    for _ in range(10):
        training_log.tail_log(log)
    assert training_log.read_bytes() - before == 65536


def test_superuser_read_only_snapshots(monkeypatch):
    monitor = sm.Monitor()
    monitor.accept(sm.History().record(datetime.now(UTC), {"gpu_pct": 55}))
    monkeypatch.setattr(admin, "monitor", monitor)
    app = FastAPI()
    app.include_router(admin.router, prefix="/api")
    url = "/api/admin/system-metrics"
    with TestClient(app) as client:
        assert client.get(url).status_code == 401
        app.dependency_overrides[deps.get_current_user] = lambda: SimpleNamespace(role="user")
        assert client.get(url).status_code == 403
        app.dependency_overrides[deps.get_current_user] = lambda: SimpleNamespace(role="superuser")
        monitor.snapshot()["current"].clear()
        for _ in range(10):
            assert client.get(url).json()["current"]["gpu_pct"] == 55
        monitor.received -= 12
        assert client.get(url).json()["current"] == {}


@pytest.mark.parametrize("status", ["finished", "failed", "cancelled"])
async def test_checkpoint_restart_and_final_write(db_session, monkeypatch, status):
    now = datetime.now(UTC)
    run = TrainingRun(name="monitor", started_at=now - timedelta(seconds=65), status="running")
    db_session.add(run)
    await db_session.commit()
    m = sm.Monitor()
    monkeypatch.setattr(training, "monitor", m)
    monkeypatch.setattr(
        training, "read_state", lambda _: {"status": "running", "metrics": {"loss": 0.4}}
    )
    history = sm.History()
    m.accept(history.record(now - timedelta(seconds=80), {"gpu_pct": 99}))
    m.accept(history.record(now - timedelta(seconds=20), {"gpu_pct": 75}))
    await training.sync_run(db_session, run)
    await db_session.refresh(run)
    assert run.resource_peaks["gpu_pct"]["value"] == 75
    assert run.metrics["loss"] == 0.4
    m.accept(history.record(now, {"gpu_pct": 90}))
    assert not m.checkpoint(run)
    restarted = sm.Monitor()
    monkeypatch.setattr(training, "monitor", restarted)
    restarted.accept(history.record(now - timedelta(seconds=2), {"gpu_pct": 38, "cpu_pct": 63}))
    if status == "cancelled":
        await training.cancel_run(db_session, run)
        assert run.termination_reason == "cancelled"
    else:
        restarted.accept(history.record(now, {"gpu_pct": 100}))
        monkeypatch.setattr(
            training,
            "read_state",
            lambda _: {"status": status, "updated_at": (now - timedelta(seconds=1)).isoformat()},
        )
        await training.sync_run(db_session, run)
        assert run.status == status
    await db_session.refresh(run)
    assert run.resource_peaks["gpu_pct"]["value"] == 75
    assert run.resource_peaks["cpu_pct"]["value"] == 63
    other = TrainingRun(name="next", started_at=run.ended_at + timedelta(seconds=1))
    assert restarted.for_run(other) == {}


async def test_two_postgres_connections_share_one_sampler(pg_engine, monkeypatch):
    import uuid

    monkeypatch.setattr(sm, "CHANNEL", "test_" + uuid.uuid4().hex)
    monkeypatch.setattr(sm, "INTERVAL", 0.1)
    workers = set()

    def sample(self):
        workers.add(threading.get_ident())
        return {"gpu_pct": 70}

    monkeypatch.setattr(sm.Sampler, "sample", sample)
    a, b = sm.Monitor(), sm.Monitor()
    tasks = [asyncio.create_task(m.coordinate()) for m in (a, b)]
    try:
        async with asyncio.timeout(5):
            while not a.samples or not b.samples:
                for task in tasks:
                    if task.done():
                        task.result()
                await asyncio.sleep(0.05)
        assert len(workers) == 1 and threading.get_ident() not in workers
        assert a.snapshot()["current"] == b.snapshot()["current"] == {"gpu_pct": 70}
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.parametrize("group", ["ram", "disk", "vram"])
def test_capacity_stays_with_first_matching_peak(group):
    history = sm.History()
    start = datetime.now(UTC)
    key = group + "_pct"

    def record(offset, used, total):
        return json.loads(history.record(start + timedelta(seconds=offset), {
            key: used * 100 / total, group + "_used": used, group + "_total": total,
        }))["peaks"]

    record(0, 8, 10)
    record(100, 16, 20)
    peaks = record(200, 21, 30)
    for window in ("900", "3600", "runtime"):
        assert peaks[window][key] == dict(value=80, used=8, total=10, at=start.isoformat())
    peaks = record(900, 6, 10)
    assert peaks["900"][key]["used"] == 16
    assert peaks["3600"][key]["total"] == 10
    peaks = record(3600, 3, 10)
    assert peaks["3600"][key]["used"] == 16
    assert peaks["runtime"][key]["used"] == 8
    assert peaks["900"][key]["used"] == 3
    training_peaks = {}
    sm.update_peaks(training_peaks, start.isoformat(), {key: 80, group + "_total": 10,
                                                       group + "_used": 8}, (key,))
    assert training_peaks[key] == {"value": 80, "at": start.isoformat()}
