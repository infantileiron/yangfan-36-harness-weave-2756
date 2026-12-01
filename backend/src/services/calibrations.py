from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.config.settings import Session
from src.constants.workflow import Stage
from src.models.calibration import Calibration
from src.models.dataset import Dataset
from src.models.review import Review
from src.models.run import Run
from src.schemas.resources import calibration_view
from src.services.audit import record
from src.utils.locking import row_lock

TENSION_DELTA_LIMIT = 2.0
OPENING_DELTA_LIMIT = 5.0


def _validate_ranges(loom, tension_min, tension_max, opening_min, opening_max):
    pairs = (
        ("张力计零点偏差", tension_min, tension_max, TENSION_DELTA_LIMIT),
        ("开口尺零点偏差", opening_min, opening_max, OPENING_DELTA_LIMIT),
    )
    for label, low, high, limit in pairs:
        if low > high:
            raise HTTPException(422, f"{label}的下限不能大于上限。")
        if abs(low) > limit or abs(high) > limit:
            raise HTTPException(422, f"{label}超出仪器允许范围（±{limit:g}）。")
    return {
        "tension": [float(tension_min), float(tension_max)],
        "opening": [float(opening_min), float(opening_max)],
    }


def snapshot(db, looms=None, lock=False):
    """取生效校表；lock=True 时加行锁，与校表更新互斥。"""
    statement = select(Calibration)
    if looms is not None:
        statement = statement.where(Calibration.loom.in_(looms))
    if lock:
        statement = row_lock(statement, db)
    return list(db.scalars(statement))


def calibration_map(db, looms=None, lock=False):
    items = snapshot(db, looms, lock=lock)
    return {item.loom: item.ranges for item in items}, {item.loom: item.version for item in items}


def run_looms(db, run):
    dataset = db.get(Dataset, run.dataset_id)
    return sorted({row["loom"] for row in dataset.rows})


def list_calibrations():
    with Session() as db:
        return [calibration_view(item) for item in db.scalars(select(Calibration).order_by(Calibration.loom))]


def invalidate_unsigned(db, loom, reason):
    """校表改动后，涉及该织台且尚未签发的计算单一律失效，需按新校表重算。"""
    candidates = db.scalars(
        select(Run).where(Run.status.in_((Stage.QUEUED.value, Stage.RUNNING.value, Stage.SUCCEEDED.value)))
    ).all()
    invalidated = []
    for run in candidates:
        if db.scalar(select(Review.id).where(Review.run_id == run.id)) is not None:
            continue
        if loom not in run_looms(db, run):
            continue
        run.status = Stage.INVALIDATED.value
        run.invalidation_reason = reason
        invalidated.append(run.id)
    return invalidated


def update_calibration(loom, body, actor):
    ranges = _validate_ranges(
        loom, body.tension_min, body.tension_max, body.opening_min, body.opening_max
    )
    reason = f"织台 {loom} 校表数据已更新，旧校表下的未签计算单失效。"
    with Session.begin() as db:
        item = db.scalar(row_lock(select(Calibration).where(Calibration.loom == loom), db))
        if item is None:
            item = Calibration(loom=loom, ranges=ranges, version=1, updated_by=actor)
            db.add(item)
            try:
                db.flush()
            except IntegrityError as exc:
                raise HTTPException(409, "该织台校表已存在，请改用更新。") from exc
        else:
            item.ranges = ranges
            item.version += 1
            item.updated_by = actor
        invalidated = invalidate_unsigned(db, loom, reason)
        record(db, actor, "calibration_updated", loom)
        for run_id in invalidated:
            record(db, actor, "run_invalidated", run_id)
        return calibration_view(item), invalidated
