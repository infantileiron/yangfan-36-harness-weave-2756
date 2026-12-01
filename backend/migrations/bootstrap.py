"""Initial schema for a fresh Compose volume."""
from sqlalchemy import inspect, text

from src.models.account import Account
from src.models.audit import Event
from src.models.calibration import Calibration
from src.models.dataset import Dataset
from src.models.review import Review
from src.models.run import Run

SCHEMA = (Account, Dataset, Run, Review, Event, Calibration)


def _upgrade_columns(engine):
    """给早期数据卷补齐后续版本新增的列，幂等执行。"""
    inspector = inspect(engine)
    if "runs" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("runs")}
    ddl = {
        "calibration_version": "ALTER TABLE runs ADD COLUMN calibration_version JSON NULL",
        "invalidation_reason": "ALTER TABLE runs ADD COLUMN invalidation_reason TEXT NULL",
    }
    with engine.begin() as connection:
        for column, statement in ddl.items():
            if column not in existing:
                connection.execute(text(statement))


def migrate(engine):
    tables = [model.__table__ for model in SCHEMA]
    Account.metadata.create_all(engine, tables=tables)
    _upgrade_columns(engine)
