from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Base(DeclarativeBase):
    pass


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(
            f"sqlite:///{path}",
            connect_args={"check_same_thread": False, "timeout": 30},
        )

        @event.listens_for(self.engine, "connect")
        def enable_sqlite_safety(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.close()

        self.sessions = sessionmaker(self.engine, expire_on_commit=False)

    def initialize(self) -> None:
        from . import repository

        Base.metadata.create_all(self.engine)
        with self.engine.begin() as connection:
            project_columns = {
                row[1] for row in connection.exec_driver_sql("PRAGMA table_info(projects)")
            }
            if "history_tip_revision_id" not in project_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE projects ADD COLUMN history_tip_revision_id VARCHAR(36)"
                )
            revision_columns = {
                row[1] for row in connection.exec_driver_sql("PRAGMA table_info(revisions)")
            }
            if "history_label" not in revision_columns:
                connection.exec_driver_sql("ALTER TABLE revisions ADD COLUMN history_label TEXT")
            run_columns = {
                row[1] for row in connection.exec_driver_sql("PRAGMA table_info(agent_runs)")
            }
            if "trace_json" not in run_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE agent_runs ADD COLUMN trace_json TEXT NOT NULL DEFAULT '[]'"
                )

    def dispose(self) -> None:
        self.engine.dispose()
