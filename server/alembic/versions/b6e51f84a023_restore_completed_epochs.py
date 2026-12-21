"""Restore completed epoch counts overwritten by the previous trainer."""

import csv
from pathlib import Path

import sqlalchemy as sa

from alembic import op
from app.core.config import settings

revision = "b6e51f84a023"
down_revision = "a9c4e7b2d610"


def _completed_epochs(path: Path, total: int) -> int | None:
    # Only accept a contiguous, one-based series of complete Ultralytics rows.
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = csv.reader(handle)
            header = [name.strip() for name in next(rows, [])]
            if len(header) < 2 or header[0] != "epoch":
                return None
            done = 0
            for row in rows:
                if len(row) != len(header) or int(row[0]) != done + 1 or not row[-1].strip():
                    return None
                done += 1
                if done >= total:
                    return None
            return done or None
    except (OSError, ValueError, csv.Error):
        return None


def upgrade():
    # Read historical curves once at upgrade, never on the list or SSE paths.
    db = op.get_bind()
    root = Path(settings.training_root)
    if not root.is_dir():
        return
    query = sa.text("""
        SELECT id, metrics->'epochs' FROM training_runs
        WHERE status = 'finished' AND metrics->'epoch' = metrics->'epochs'
          AND metrics->'epochs' = config->'epochs'
    """)
    update = sa.text("""
        UPDATE training_runs SET metrics = jsonb_set(metrics, '{epoch}', to_jsonb(CAST(:done AS integer)))
        WHERE id = :id AND status = 'finished' AND metrics->'epoch' = metrics->'epochs'
    """)
    for run_id, total in db.execute(query):
        if not isinstance(total, int) or total <= 1:
            continue
        done = _completed_epochs(root / f"run_{run_id}" / "train" / "results.csv", total)
        if done:
            db.execute(update, {"id": run_id, "done": done})


def downgrade():
    # The corrected metrics are valid for older releases as well.
    pass
