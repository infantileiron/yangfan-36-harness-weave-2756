import json

from sqlalchemy import func, select

from migrations.bootstrap import migrate
from src.business.demo import demo_rows
from src.business.profile import PROFILE
from src.config.settings import Session, engine
from src.constants.workflow import Role
from src.models.account import Account
from src.models.calibration import Calibration
from src.models.dataset import Dataset
from src.services.datasets import save_in
from src.utils.csv_data import parse_csv, render_csv
from src.utils.passwords import hash_password

PASSWORD = "Yangfan-demo-2026"
SEED_CALIBRATION = {
    "ZS-1": {"tension": [-0.5, 0.5], "opening": [-1.5, 1.5]},
    "ZS-2": {"tension": [-0.5, 0.5], "opening": [-1.5, 1.5]},
    "ZS-3": {"tension": [-0.5, 0.5], "opening": [-1.5, 1.5]},
}


def seed():
    columns = PROFILE["columns"]
    rows = parse_csv(render_csv(demo_rows(), [column["key"] for column in columns]), columns)
    with Session.begin() as db:
        for role in Role:
            email = f"{role.value}@demo.local"
            if db.get(Account, email) is None:
                db.add(Account(email=email, role=role.value, password_hash=hash_password(PASSWORD)))
        db.flush()
        for loom, ranges in SEED_CALIBRATION.items():
            if db.scalar(select(Calibration.id).where(Calibration.loom == loom)) is None:
                db.add(Calibration(loom=loom, ranges=ranges, version=1, updated_by="seed"))
        item, created = save_in(db, PROFILE["seed_name"], rows, "seed", audit=False)
        return {
            "accounts": db.scalar(select(func.count()).select_from(Account)),
            "datasets": db.scalar(select(func.count()).select_from(Dataset)),
            "calibrations": db.scalar(select(func.count()).select_from(Calibration)),
            "rows": len(item.rows), "checksum": item.checksum, "created": created,
        }


if __name__ == "__main__":
    migrate(engine)
    print(json.dumps(seed(), ensure_ascii=False))
