"""Training notification contracts. No external delivery or GPU access."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.models import TrainingRun, User
from app.services import mailer, training


@pytest.fixture
async def recipient(db_session, monkeypatch):
    user = User(username="notify-" + uuid4().hex, password_hash="x", email="demo@example.org")
    db_session.add(user)
    await db_session.commit()

    @asynccontextmanager
    async def session():
        yield db_session

    async def settings(_db):
        return {"mail_address": "sender@example.org", "mail_auth_code": "mock"}

    monkeypatch.setattr(mailer, "async_session_factory", session)
    monkeypatch.setattr(mailer.system_settings, "load", settings)
    monkeypatch.setattr(mailer, "_send_sync", Mock())
    # The test transaction uses a single connection, reserved for the mail task after commit.
    monkeypatch.setattr(training.reclaim, "cleanup_run_export", AsyncMock())
    monkeypatch.setattr(training, "_schedule_onnx_export", Mock())
    return user


@pytest.mark.parametrize("epoch", [288, 600])
async def test_completion_uses_locked_snapshot_only_once(db_session, recipient, monkeypatch, epoch):
    run = TrainingRun(name="Train <A>", assignee_id=recipient.id,
                      started_at=datetime.now(UTC) - timedelta(minutes=87), status="running")
    db_session.add(run)
    await db_session.commit()
    monkeypatch.setattr(training, "read_state", lambda _: {
        "status": "finished", "epoch": epoch, "epochs": 600,
    })
    await training.sync_run(db_session, run)
    run.name = "later"
    run.assignee_id = None
    await asyncio.gather(*training._MAIL_TASKS)
    await training.sync_run(db_session, run)
    assert run.status == "finished"
    training._schedule_onnx_export.assert_called_once_with(run.id)
    mailer._send_sync.assert_called_once()
    _, to, subject, body, plain = mailer._send_sync.call_args.args
    assert to == recipient.email and "Train <A>" in subject
    assert "Train &lt;A&gt;" in body and "Train <A>" in plain
    assert f"{epoch} / 600" in plain and "1 小时 27 分" in plain


@pytest.mark.parametrize("case", ["missing", "inactive", "no_config", "no_address"])
async def test_unavailable_mail_is_skipped(db_session, recipient, monkeypatch, case):
    uid = recipient.id
    if case == "missing":
        await db_session.delete(recipient)
    elif case == "inactive":
        recipient.is_active = False
    elif case == "no_address":
        recipient.email = " "
    elif case == "no_config":
        async def unconfigured(_db):
            return {}
        monkeypatch.setattr(mailer.system_settings, "load", unconfigured)
    await db_session.commit()
    await mailer.send_training_finished(
        assignee_id=uid, name="sample", epoch=3, epochs=9, seconds=10, locale="en"
    )
    mailer._send_sync.assert_not_called()


@pytest.mark.parametrize("status,reason", [("failed", "error"), ("failed", "cancelled"),
                                          ("finished", None)])
async def test_no_notification_on_failure_or_without_recipient(db_session, recipient, status, reason):
    run = TrainingRun(name="empty", status=status,
                      assignee_id=recipient.id if status == "failed" else None)
    db_session.add(run)
    await training._finish(db_session, run, reason)
    assert not training._MAIL_TASKS
    mailer._send_sync.assert_not_called()


async def test_smtp_failure_does_not_change_result(db_session, recipient, caplog):
    mailer._send_sync.side_effect = mailer.MailSendError("mail.auth_code_invalid")
    run = TrainingRun(name="sample", assignee_id=recipient.id, status="finished",
                      config={"locale": "en"})
    db_session.add(run)
    await training._finish(db_session, run)
    await asyncio.gather(*training._MAIL_TASKS, return_exceptions=True)
    assert run.status == "finished" and run.onnx_status == "pending"
    assert "notification failed" in caplog.text
    assert "completed" in mailer._send_sync.call_args.args[2]
    mailer._send_sync.assert_called_once()
