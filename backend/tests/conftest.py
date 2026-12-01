import os
import sys
import tempfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

# 必须在导入 src.config.settings 之前设置环境变量
_TMP = Path(tempfile.mkdtemp(prefix="weave-tests-"))
os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6379/15")
os.environ.setdefault("JWT_SECRET", "test-secret")
os.environ.setdefault("JWT_ISSUER", "weave-tests")
os.environ.setdefault("ARTIFACTS_DIR", str(_TMP / "artifacts"))
os.environ.setdefault("SEED_DEMO", "false")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from migrations.bootstrap import migrate  # noqa: E402
from src.config import settings  # noqa: E402
from src.models.account import Account  # noqa: E402
from src.models.calibration import Calibration  # noqa: E402
from src.models.dataset import Dataset  # noqa: E402
from src.models.review import Review  # noqa: E402
from src.models.run import Run  # noqa: E402
from src.utils.csv_data import parse_csv, render_csv  # noqa: E402
from src.utils.passwords import hash_password  # noqa: E402

ALL_TABLES = (Account, Dataset, Run, Review, Calibration)
SEED_RANGES = {"tension": [-0.5, 0.5], "opening": [-1.5, 1.5]}


@pytest.fixture()
def db():
    # 每个测试一个全新的内存库；Session 是全局同一工厂，切换绑定即可让所有服务生效
    test_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    previous = settings.bind_engine(test_engine)
    migrate(test_engine)
    yield settings.Session
    settings.Session.configure(bind=previous)
    test_engine.dispose()


@pytest.fixture()
def seed_accounts(db):
    with db.begin() as session:
        for role, email in (
            ("analyst", "analyst@demo.local"),
            ("reviewer", "reviewer@demo.local"),
            ("viewer", "viewer@demo.local"),
        ):
            session.add(Account(email=email, role=role, password_hash=hash_password("pw-2026-demo")))


@pytest.fixture()
def seed_calibrations(db):
    with db.begin() as session:
        for loom in ("ZS-1", "ZS-2", "ZS-3"):
            session.add(Calibration(loom=loom, ranges=dict(SEED_RANGES), version=1, updated_by="test"))


@pytest.fixture()
def demo_dataset(db):
    from src.business.demo import demo_rows
    from src.business.profile import PROFILE
    from src.utils.csv_data import digest

    columns = PROFILE["columns"]
    rows = parse_csv(render_csv(demo_rows(), [c["key"] for c in columns]), columns)
    with db.begin() as session:
        item = Dataset(
            name="demo.csv", checksum=digest(rows), rows=rows, author="analyst@demo.local",
        )
        session.add(item)
        session.flush()
        return item.id


@pytest.fixture()
def client(seed_accounts, seed_calibrations, demo_dataset):
    from fastapi.testclient import TestClient

    from src.main import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def tokens(client):
    def login(email):
        response = client.post(
            "/api/auth/login", json={"email": email, "password": "pw-2026-demo"}
        )
        assert response.status_code == 200, response.text
        return response.json()["token"]

    return {
        "analyst": login("analyst@demo.local"),
        "reviewer": login("reviewer@demo.local"),
        "viewer": login("viewer@demo.local"),
    }


def auth(token):
    return {"Authorization": f"Bearer {token}"}
