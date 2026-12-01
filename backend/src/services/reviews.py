from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.config.settings import Session
from src.constants.workflow import Decision, Stage
from src.models.calibration import Calibration
from src.models.review import Review
from src.schemas.resources import review_view
from src.services import runs
from src.services.audit import record
from src.utils.locking import row_lock


def lookup(db, run_id):
    return db.scalar(select(Review).where(Review.run_id == run_id))


def list_reviews():
    with Session() as db:
        return [review_view(review) for review in db.scalars(select(Review).order_by(Review.created_at.desc()))]


def sign(run_id, body, reviewer):
    stale = False
    with Session.begin() as db:
        run = runs.require(db, run_id)
        if run.status == Stage.INVALIDATED.value:
            raise HTTPException(409, "校表数据已变更，本计算单已失效，请按新生效校表重新计算后再签发。")
        if run.status != Stage.SUCCEEDED.value:
            raise HTTPException(409, "计算成功后才能签审。")
        if lookup(db, run_id) is not None:
            raise HTTPException(409, "此计算单已有交接决定。")
        # 锁定涉及织台的校表行，与校表更新互斥；签发以此刻生效的校表数据为准
        looms = sorted({row["loom"] for row in run.result["rows"]})
        current = {
            item.loom: item.version
            for item in db.scalars(row_lock(select(Calibration).where(Calibration.loom.in_(looms)), db))
        }
        if set(looms) - set(current):
            raise HTTPException(409, "涉及织台缺少生效校表数据，无法签发。")
        if current != (run.calibration_version or {}):
            # 先在事务内落定失效状态，事务正常提交后再向外抛错
            run.status = Stage.INVALIDATED.value
            run.invalidation_reason = "签发时校表数据已不是计算所依据的版本，本单失效，请重新计算。"
            record(db, reviewer, "run_invalidated", run_id)
            stale = True
        else:
            valid = {row["sample_id"] for row in run.result["rows"]}
            samples = list(dict.fromkeys(body.samples))
            if set(samples) - valid:
                raise HTTPException(422, "签审样本不属于这次计算。")
            if body.decision == Decision.APPROVE and not samples:
                raise HTTPException(422, "签发至少需要勾选一条结果。")
            if body.decision == Decision.APPROVE:
                signable = {row["sample_id"] for row in run.result["rows"] if row["signable"]}
                if set(samples) - signable:
                    raise HTTPException(422, "仅四角偏差下稳进且过线、并处于本台前两席的样片才可签发。")
            review = Review(run_id=run_id, decision=body.decision.value, samples=samples,
                            note=body.note, reviewer=reviewer)
            db.add(review)
            record(db, reviewer, f"review_{body.decision.value}", run_id)
            try:
                db.flush()
            except IntegrityError as exc:
                raise HTTPException(409, "此计算单已有交接决定。") from exc
            view = review_view(review)
    if stale:
        raise HTTPException(409, "校表数据已变更，本计算单已失效，请重新计算后再签发。")
    return view
