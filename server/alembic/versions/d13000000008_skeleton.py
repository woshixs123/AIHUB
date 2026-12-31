"""Persist ordered CVAT skeletons and cascade point removal."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "d13000000008"
down_revision = "c73100000007"


def constraints(enabled):
    types = ["rectangle", "polygon", "polyline", "points", "ellipse", "mask"]
    if enabled:
        types.append("skeleton")
    for table, check, allowed in [
        ("labels", "ck_labels_type", ["any", *types, "tag"]),
        ("labeled_shapes", "ck_shapes_type", types),
    ]:
        op.drop_constraint(check, table, type_="check")
        op.create_check_constraint(check, table, f"type IN {tuple(allowed)}")
    name = "labeled_shapes_parent_id_fkey"
    op.drop_constraint(name, "labeled_shapes", type_="foreignkey")
    op.create_foreign_key(
        name,
        "labeled_shapes",
        "labeled_shapes",
        ["parent_id"],
        ["id"],
        ondelete="CASCADE" if enabled else "SET NULL",
    )


def upgrade():
    constraints(True)
    op.create_table(
        "skeletons",
        sa.Column(
            "label_id",
            sa.BigInteger(),
            sa.ForeignKey("labels.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("svg", sa.String(), nullable=False),
        sa.Column("point_ids", JSONB(), nullable=False),
        sa.Column("flip_idx", JSONB()),
    )
    op.create_index("uq_shape_point", "labeled_shapes", ["parent_id", "label_id"], unique=True)


def downgrade():
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS(SELECT 1 FROM labels WHERE type='skeleton') "
            "OR EXISTS(SELECT 1 FROM labeled_shapes WHERE type='skeleton')"
        )
    ):
        raise RuntimeError("Cannot downgrade while skeleton labels or annotations exist")
    op.drop_index("uq_shape_point", table_name="labeled_shapes")
    op.drop_table("skeletons")
    constraints(False)
