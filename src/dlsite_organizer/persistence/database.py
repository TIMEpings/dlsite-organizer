"""SQLAlchemy schema and lifecycle for local metadata observations."""

from __future__ import annotations
# ruff: noqa

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class WorkObservation(Base):
    """Minimal historical core metadata row for future repository work."""

    __tablename__ = "work_observations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workno: Mapped[str] = mapped_column(String(16), index=True)
    title: Mapped[str] = mapped_column(String)
    maker_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    maker_name: Mapped[str | None] = mapped_column(String, nullable=True)
    source_section: Mapped[str | None] = mapped_column(String(32), nullable=True)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
    )


class RenameTransactionRecord(Base):
    """Durable header for one confirmed rename batch."""

    __tablename__ = "rename_transactions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    root: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    recovery_stage: Mapped[str | None] = mapped_column(String(64), nullable=True)
    recovery_error: Mapped[str | None] = mapped_column(String, nullable=True)
    recovery_sequence: Mapped[int | None] = mapped_column(Integer, nullable=True)
    undo_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    undo_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    undo_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RenameOperationRecord(Base):
    """Durable intent and outcome for one operation in a rename transaction."""

    __tablename__ = "rename_operations"
    __table_args__ = (
        UniqueConstraint(
            "transaction_id", "sequence", name="uq_rename_operation_transaction_sequence"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    transaction_id: Mapped[str] = mapped_column(ForeignKey("rename_transactions.id"), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    source_path: Mapped[str] = mapped_column(String)
    target_path: Mapped[str] = mapped_column(String)
    # File indices can exceed the signed 64-bit range of SQLite INTEGER.
    source_identity: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    error: Mapped[str | None] = mapped_column(String, nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    undo_status: Mapped[str] = mapped_column(String(32), index=True)
    undo_error: Mapped[str | None] = mapped_column(String, nullable=True)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Database:
    """Own the SQLite engine and initialize the small application schema."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._engine = create_engine(
            f"sqlite:///{path.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        self._initialized = False

    def initialize(self) -> None:
        """Create the data directory and missing schema without writing observations."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        core_tables = [
            t
            for t in Base.metadata.tables.values()
            if t.name
            not in {
                "work_metadata_cache",
                "metadata_observations",
                "manual_relation_reviews",
                "limited_bonus_relations",
            }
        ]
        Base.metadata.create_all(self._engine, tables=core_tables)
        # Lightweight forward migration for development databases created by v0.4.
        with self._engine.begin() as connection:
            columns = {
                row[1] for row in connection.execute(text("PRAGMA table_info(rename_transactions)"))
            }
            for name, definition in (
                ("recovery_stage", "VARCHAR(64)"),
                ("recovery_error", "VARCHAR"),
                ("recovery_sequence", "INTEGER"),
                ("undo_state", "VARCHAR(32)"),
                ("undo_started_at", "DATETIME"),
                ("undo_completed_at", "DATETIME"),
            ):
                if name not in columns:
                    connection.execute(
                        text(f"ALTER TABLE rename_transactions ADD COLUMN {name} {definition}")
                    )
            # Existing operations have no trustworthy identity to backfill.
            self._add_missing_columns(
                connection, "rename_operations", {"source_identity": "VARCHAR"}
            )
            # Both fresh and upgraded databases need the same lookup path. A
            # status-only index can scan all successful operations per batch.
            connection.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_rename_operations_undoable "
                "ON rename_operations (transaction_id, status, undo_status)"
            ))
            # Both history and undo read newest first, using id to break ties.
            connection.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_rename_transactions_recent "
                "ON rename_transactions (created_at, id)"
            ))
        self._initialized = True

    def initialize_metadata(self) -> None:
        """Create metadata tables after the core/journal schema is initialized."""
        if not self._initialized:
            raise RuntimeError("Database has not been initialized")
        Base.metadata.create_all(
            self._engine,
            tables=[
                t
                for t in Base.metadata.tables.values()
                if t.name in {
                    "work_metadata_cache", "metadata_observations", "limited_bonus_relations"
                }
            ],
        )
        # Additive migration for metadata history created before transient
        # bonus evidence was retained.  Existing rows remain NULL/unknown.
        with self._engine.begin() as connection:
            self._add_missing_columns(
                connection,
                "work_metadata_cache",
                {
                    "work_regist_datetime": "DATETIME",
                    "age_category": "VARCHAR(32)",
                    "language": "VARCHAR(32)",
                    "translation_attribution_json": "TEXT",
                    "core_source": "VARCHAR(64)",
                    "metadata_source": "VARCHAR(64)",
                },
            )
            self._add_missing_columns(
                connection,
                "metadata_observations",
                {
                    "bonus_evidence_json": "TEXT",
                    "bonus_listing_json": "TEXT",
                    "series_name": "VARCHAR",
                    "cvs_json": "TEXT",
                    "tags_json": "TEXT",
                    "language": "VARCHAR(32)",
                    "translation_attribution_json": "TEXT",
                    "core_source": "VARCHAR(64)",
                    "metadata_source": "VARCHAR(64)",
                },
            )
            # The composite primary key serves main → bonus. The lookup page
            # also opens bonus works directly, so index the reverse direction.
            connection.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_limited_bonus_relations_bonus "
                "ON limited_bonus_relations (bonus_workno)"
            ))
            # The same maker can appear in the current cache or only in older
            # observations. Both contribute to the local candidate search.
            for table in ("work_metadata_cache", "metadata_observations"):
                connection.execute(text(
                    f"CREATE INDEX IF NOT EXISTS ix_{table}_maker "
                    f"ON {table} (maker_id, workno)"
                ))
            # Most works have no translation metadata. Keep the history scan
            # ordered without visiting those rows or indexing the JSON itself.
            connection.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_metadata_observations_translations "
                "ON metadata_observations (observed_at, id) WHERE translation_json IS NOT NULL"
            ))
            connection.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_work_metadata_cache_translations "
                "ON work_metadata_cache (workno) WHERE translation_json IS NOT NULL"
            ))
        # Manual review events are initialized with the metadata subsystem so
        # the v0.7 minimum-core schema remains backwards compatible.
        from dlsite_organizer.persistence.manual_reviews import ManualRelationReviewRecord

        Base.metadata.create_all(self._engine, tables=[ManualRelationReviewRecord.__table__])  # pyright: ignore[reportArgumentType]

    @property
    def initialized(self) -> bool:
        """Whether all required tables were successfully initialized."""
        return self._initialized

    def session(self):
        """Create a short-lived session for one durable journal operation."""
        if not self._initialized:
            raise RuntimeError("Database has not been initialized")
        from sqlalchemy.orm import Session

        return Session(self._engine)

    @staticmethod
    def _add_missing_columns(connection, table_name: str, definitions: dict[str, str]) -> None:
        """Apply only nullable additive migrations to old local databases."""
        columns = {
            row[1] for row in connection.execute(text(f"PRAGMA table_info({table_name})"))
        }
        for name, definition in definitions.items():
            if name not in columns:
                connection.execute(
                    text(f"ALTER TABLE {table_name} ADD COLUMN {name} {definition}")
                )

    def dispose(self) -> None:
        """Release pooled SQLite connections."""
        self._engine.dispose()
