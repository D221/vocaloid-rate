"""link collaboration producers to tracks

Revision ID: c4d9a71e38b2
Revises: 3f7b1d92a6c4
Create Date: 2026-12-15 12:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "c4d9a71e38b2"
down_revision: str | Sequence[str] | None = "3f7b1d92a6c4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Re-sync track relationships so collaboration credits
    (e.g. "picco × VOLTA") also link each individual producer."""
    # Imported here: the data migration reuses the current sync logic, and
    # app imports are only safe once Alembic's env has configured the bind.
    from sqlalchemy.orm import Session

    from app import models
    from app.crud import _sync_track_relationships

    session = Session(bind=op.get_bind())
    try:
        for track in session.query(models.Track).all():
            _sync_track_relationships(session, track)
        session.commit()
    finally:
        session.close()


def downgrade() -> None:
    """No-op: part links are additive; removing them (and any part
    producers created for them) is left to manual cleanup if ever needed."""
