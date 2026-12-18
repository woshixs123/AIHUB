"""One NVML owner per installation. Only immutable JSON crosses worker boundaries."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import UTC, datetime

import asyncpg
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.services import task_state, training_log

logger = logging.getLogger(__name__)
INTERVAL = 2
CHANNEL = "aihub_system_metrics_v1"
TRAINING_KEYS = ("cpu_pct", "ram_used", "ram_pct", "gpu_pct", "vram_used", "vram_pct", "gpu_temp")
PEAK_KEYS = (*TRAINING_KEYS, "read_bps", "write_bps", "disk_pct")


class GPU:
    """All NVML calls including shutdown happen on the same thread."""

    def __init__(self):
        self.api = None
        self.retry_at = 0

    def close(self):
        if self.api is not None:
            with suppress(Exception):
                self.api.nvmlShutdown()
            self.api = None

    def read(self, now):
        if now < self.retry_at:
            return {}
        try:
            if self.api is None:
                import pynvml

                pynvml.nvmlInit()
                self.api = pynvml
                self.device = pynvml.nvmlDeviceGetHandleByIndex(0)
                self.name = pynvml.nvmlDeviceGetName(self.device)
                self.driver = pynvml.nvmlSystemGetDriverVersion()
            api = self.api
            mem = api.nvmlDeviceGetMemoryInfo(self.device)
            values = dict(gpu_name=self.name, driver=self.driver)
            if 0 <= mem.used <= mem.total and mem.total:
                values.update(
                    vram_used=mem.used,
                    vram_total=mem.total,
                    vram_pct=round(100 * mem.used / mem.total, 2),
                )
            with suppress(api.NVMLError_NotSupported):
                util = api.nvmlDeviceGetUtilizationRates(self.device).gpu
                if 0 <= util <= 100:
                    values["gpu_pct"] = util
            with suppress(api.NVMLError_NotSupported):
                temp = api.nvmlDeviceGetTemperature(self.device, api.NVML_TEMPERATURE_GPU)
                if 0 <= temp < 150:
                    values["gpu_temp"] = temp
            return values
        except Exception as exc:
            self.close()
            self.retry_at = now + 60
            logger.warning("GPU monitoring unavailable, retrying in 60s: %s", exc)
            return {}


class Sampler:
    def __init__(self):
        self.gpu = GPU()
        self.primed = False
        self.next_disk = 0
        self.disk = {}
        self.previous = None

    def close(self):
        self.gpu.close()

    def sample(self):
        now = time.monotonic()
        values = self.gpu.read(now)
        try:
            import psutil
        except ImportError:
            return values
        with suppress(OSError, psutil.Error, NotImplementedError, TypeError, ValueError):
            cpu = psutil.cpu_percent(interval=None)
            if self.primed and 0 <= cpu <= 100:
                values["cpu_pct"] = cpu
            self.primed = True
        with suppress(OSError, psutil.Error, NotImplementedError, TypeError, ValueError):
            mem = psutil.virtual_memory()
            values.update(
                ram_total=mem.total, ram_used=mem.total - mem.available, ram_pct=mem.percent
            )
        if now >= self.next_disk:
            self.next_disk = now + 30
            self.disk = {}
            with suppress(OSError, psutil.Error, NotImplementedError, TypeError, ValueError):
                disk = psutil.disk_usage(str(settings.data_root))
                self.disk = dict(
                    disk_total=disk.total,
                    disk_used=disk.used,
                    disk_free=disk.free,
                    disk_pct=disk.percent,
                )
        values.update(self.disk)
        with suppress(OSError, psutil.Error, NotImplementedError, TypeError, ValueError):
            counters = psutil.disk_io_counters()
            stamp = time.monotonic()
            if counters and self.previous:
                before, old = self.previous
                if stamp > before:
                    for key in ("read", "write"):
                        field = key + "_bytes"
                        delta = getattr(counters, field) - getattr(old, field)
                        if delta >= 0:
                            values[key + "_bps"] = round(delta / (stamp - before))
            self.previous = (stamp, counters) if counters else None
        return values


def update_peaks(target, at, values, keys):
    for key in keys:
        value = values.get(key)
        if value is None or not math.isfinite(value) or value < 0:
            continue
        if key not in target or value > target[key]["value"]:
            target[key] = {"value": value, "at": at}


class History:
    """Bounded monotonic queues retain the first occurrence of tied peaks."""

    def __init__(self):
        self.lifetime = {}
        self.windows = {
            duration: {key: deque(maxlen=1800) for key in PEAK_KEYS} for duration in (900, 3600)
        }

    def record(self, at, values):
        values = {
            key: val
            for key, val in values.items()
            if isinstance(val, str)
            or (
                isinstance(val, (float, int))
                and math.isfinite(val)
                and val >= 0
                and (not key.endswith("_pct") or val <= 100)
            )
        }
        stamp = at.timestamp()
        iso = at.isoformat()
        update_peaks(self.lifetime, iso, values, PEAK_KEYS)
        peaks = {"runtime": self.lifetime}
        for duration, queues in self.windows.items():
            window = {}
            for key, queue in queues.items():
                while queue and queue[0][0] <= stamp - duration:
                    queue.popleft()
                value = values.get(key)
                if value is not None and math.isfinite(value) and value >= 0:
                    while queue and queue[-1][1] < value:
                        queue.pop()
                    queue.append((stamp, value, iso))
                if queue:
                    window[key] = {"value": queue[0][1], "at": queue[0][2]}
            peaks[str(duration)] = window
        return json.dumps(
            dict(at=iso, current=values, peaks=peaks), separators=(",", ":"), allow_nan=False
        )


class Monitor:
    def __init__(self):
        self.payload = None
        self.received = 0
        self.samples = deque(maxlen=1800)
        self.loop_lag = None
        self.last_save = None

    def accept(self, payload):
        data = json.loads(payload)
        at = datetime.fromisoformat(data["at"])
        self.samples.append((at, data["current"]))
        self.payload = payload
        self.received = time.monotonic()

    def snapshot(self):
        if self.payload is None or time.monotonic() - self.received > 10:
            data = dict(at=None, current={}, peaks={})
        else:
            data = json.loads(self.payload)
        data["disk_io_scope"] = "host"
        data["diagnostics"] = dict(
            loop_lag_ms=self.loop_lag,
            log_read_bytes=training_log.read_bytes(),
            task_ms={
                k: v["duration_ms"] for k, v in task_state.snapshot().items() if "duration_ms" in v
            },
        )
        return data

    def for_run(self, run, cutoff=None):
        # The watchdog holds the run row lock. Merge durable peaks after a restart,
        # and exclude samples from earlier and later runs even on rapid cancellation.
        peaks = dict(run.resource_peaks or {})
        if not run.started_at:
            return peaks
        cutoff = cutoff or run.ended_at
        for at, values in reversed(self.samples):
            if at < run.started_at:
                break
            if not cutoff or at <= cutoff:
                update_peaks(peaks, at.isoformat(), values, TRAINING_KEYS)
        return peaks

    def checkpoint(self, run):
        if not run.started_at:
            return False
        period = int((datetime.now(UTC) - run.started_at).total_seconds() // 60)
        key = (run.id, run.started_at, period)
        if period < 1 or self.last_save == key:
            return False
        peaks = self.for_run(run)
        self.last_save = key
        if peaks == run.resource_peaks:
            return False
        run.resource_peaks = peaks
        return True

    async def measure_lag(self):
        loop = asyncio.get_running_loop()
        while True:
            due = loop.time() + 1
            await asyncio.sleep(1)
            self.loop_lag = max(0, round((loop.time() - due) * 1000, 2))

    async def lead(self, conn):
        loop = asyncio.get_running_loop()
        pool = ThreadPoolExecutor(1, thread_name_prefix="aihub-monitor")
        sampler = Sampler()
        history = History()
        try:
            while not conn.is_closed():
                start = loop.time()
                values = await loop.run_in_executor(pool, sampler.sample)
                payload = history.record(datetime.now(UTC), values)
                self.accept(payload)
                await conn.execute("SELECT pg_notify($1, $2)", CHANNEL, payload)
                await asyncio.sleep(max(0, start + INTERVAL - loop.time()))
        finally:
            await loop.run_in_executor(pool, sampler.close)
            pool.shutdown(wait=False)

    async def coordinate(self):
        # A dedicated connection owns the session lock. Never return it to a pool.
        dsn = make_url(settings.database_url).set(drivername="postgresql")
        conn = await asyncpg.connect(
            dsn.render_as_string(hide_password=False), timeout=5, command_timeout=5
        )

        def on_sample(connection, pid, channel, payload):
            if pid != connection.get_server_pid():
                self.accept(payload)

        try:
            await conn.add_listener(CHANNEL, on_sample)
            while not conn.is_closed():
                if await conn.fetchval(
                    "SELECT pg_try_advisory_lock(hashtextextended($1,0))", CHANNEL
                ):
                    await self.lead(conn)
                    return
                await asyncio.sleep(5)
        finally:
            await conn.close(timeout=3)

    async def run(self):
        lag = asyncio.create_task(self.measure_lag())
        try:
            while True:
                try:
                    await self.coordinate()
                except Exception:
                    logger.exception("Monitor coordination interrupted")
                await asyncio.sleep(5)
        finally:
            lag.cancel()
            await asyncio.gather(lag, return_exceptions=True)


monitor = Monitor()
