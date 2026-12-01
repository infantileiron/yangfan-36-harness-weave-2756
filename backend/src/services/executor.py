import json
import logging
import math
from datetime import timedelta

from sqlalchemy import and_, or_, select

from src.business.algorithm import analyze
from src.business.profile import PROFILE
from src.config.settings import ARTIFACTS, Session
from src.constants.workflow import Stage
from src.models.base import new_id, utcnow
from src.models.calibration import Calibration
from src.models.dataset import Dataset
from src.models.run import Run
from src.services import calibrations
from src.services.audit import record
from src.services.exports import result_keys
from src.utils.csv_data import render_csv
from src.utils.locking import row_lock, row_lock_skip_locked

log = logging.getLogger(__name__)
LEASE = timedelta(minutes=10)
MAX_ATTEMPTS = 3


def claim():
    expired = utcnow() - LEASE
    stale = and_(Run.status == Stage.RUNNING.value, Run.started_at < expired)
    available = or_(Run.status == Stage.QUEUED.value, stale)
    with Session.begin() as db:
        exhausted = db.scalars(row_lock_skip_locked(
            select(Run).where(stale, Run.attempts >= MAX_ATTEMPTS), db))
        for run in exhausted:
            run.status = Stage.FAILED.value
            run.error = "后台任务多次中断。请提交新的计算单。"
            run.finished_at = utcnow()
            record(db, "worker", "run_failed", run.id)
        run = db.scalar(row_lock_skip_locked(
            select(Run).where(available, Run.attempts < MAX_ATTEMPTS)
            .order_by(Run.created_at, Run.id).limit(1), db))
        if run is None:
            return None
        run.status = Stage.RUNNING.value
        run.lease = new_id()
        run.started_at = utcnow()
        run.attempts += 1
        dataset = db.get(Dataset, run.dataset_id)
        looms = sorted({row["loom"] for row in dataset.rows})
        calibration_map, calibration_versions = calibrations.calibration_map(db, looms)
        if set(looms) - set(calibration_map):
            run.status = Stage.FAILED.value
            run.error = "涉及织台缺少校表数据，请先完成校表再提交计算。"
            run.finished_at = utcnow()
            record(db, "worker", "run_failed", run.id)
            return None
        return run.id, run.lease, run.parameter, dataset.rows, calibration_map, calibration_versions


def verify_result(result):
    if not result["rows"]:
        raise ValueError("当前参数没有得到可交接的结果。请检查数据并调整参数。")
    samples = set()
    chart = PROFILE["chart"]["key"]
    required = set(result_keys())
    for row in result["rows"]:
        if not required.issubset(row) or row["sample_id"] in samples:
            raise ValueError("算法结果包含重复样本或缺少导出列。")
        if not isinstance(row[chart], (float, int)) or not math.isfinite(row[chart]):
            raise ValueError("算法结果包含无效的图表数值。")
        samples.add(row["sample_id"])
    json.dumps(result, ensure_ascii=False, allow_nan=False)
    return result


def execute(job):
    run_id, lease, parameter, rows, calibration_map, calibration_versions = job
    artifact = None
    result = None
    error = None
    try:
        result = verify_result(analyze(rows, parameter, calibration_map, calibration_versions))
        artifact = f"{run_id}-{lease}.csv"
        ARTIFACTS.mkdir(parents=True, exist_ok=True)
        path = ARTIFACTS / artifact
        temporary = path.with_suffix(".tmp")
        temporary.write_text("\ufeff" + render_csv(result["rows"], result_keys(), protect=True), encoding="utf-8")
        temporary.replace(path)
    except ValueError as exc:
        error = str(exc)
    except Exception:
        log.exception("Run %s failed", run_id)
        error = "计算或导出失败。请检查输入并重新提交。"
    if error:
        result = None
    with Session.begin() as db:
        run = db.scalar(row_lock(select(Run).where(Run.id == run_id, Run.lease == lease), db))
        if run is None:
            stage = None
        elif run.status != Stage.RUNNING.value:
            # 计算期间校表被改，该单已被标记失效，结果与产物一并丢弃
            stage = run.status
            error = None
        else:
            current_versions = {
                item.loom: item.version
                for item in db.scalars(select(Calibration).where(Calibration.loom.in_(calibration_versions)))
            }
            if current_versions != calibration_versions:
                run.status = Stage.INVALIDATED.value
                run.invalidation_reason = "计算期间校表数据发生变化，本单未按生效校表出具，请重新计算。"
                run.artifact = None
                run.finished_at = utcnow()
                record(db, "worker", "run_invalidated", run_id)
                stage = Stage.INVALIDATED.value
                error = None
            else:
                stage = Stage.FAILED.value if error else Stage.SUCCEEDED.value
                run.status = stage
                run.result = result
                run.artifact = artifact if not error else None
                run.error = error
                run.calibration_version = calibration_versions
                run.finished_at = utcnow()
                record(db, "worker", f"run_{stage}", run_id)
    if artifact and (error or stage != Stage.SUCCEEDED.value):
        (ARTIFACTS / artifact).unlink(missing_ok=True)
