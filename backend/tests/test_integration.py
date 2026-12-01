import pytest
from fastapi import HTTPException
from sqlalchemy import select

from src.config.settings import Session
from src.constants.workflow import Decision, Stage
from src.models.calibration import Calibration
from src.models.review import Review
from src.models.run import Run
from src.schemas.requests import CalibrationRequest, ReviewRequest, RunRequest
from src.services import calibrations, executor, reviews, runs

from conftest import auth


def _submit(dataset_id, label="班次复穿计算", parameter=0.7, actor="analyst@demo.local"):
    return runs.submit(RunRequest(dataset_id=dataset_id, label=label, parameter=parameter), actor)


def _submit_and_run(dataset_id, **kwargs):
    _submit(dataset_id, **kwargs)
    job = executor.claim()
    assert job is not None
    executor.execute(job)
    return job[0]


def test_end_to_end_run_sign_and_handoff(client, tokens, demo_dataset):
    run_id = _submit_and_run(demo_dataset)
    with Session() as db:
        stored = db.get(Run, run_id)
        assert stored.status == Stage.SUCCEEDED.value
        assert stored.calibration_version == {"ZS-1": 1, "ZS-2": 1, "ZS-3": 1}
        decisions = {row["sample_id"]: row["decision"] for row in stored.result["rows"]}
        assert decisions["ZS-P01"] == "当班复穿"
        assert decisions["ZS-P04"] == "候补复穿"
        assert decisions["ZS-P06"] == "保留织样"
        signable = [row["sample_id"] for row in stored.result["rows"] if row["signable"]]

    headers = auth(tokens["reviewer"])
    response = client.get(f"/api/domain/rethread-board/{run_id}", headers=headers)
    assert response.status_code == 200
    board = response.json()
    assert set(board["looms"]["ZS-1"]["rethread"]) == {"ZS-P01", "ZS-P03"}
    assert board["looms"]["ZS-1"]["overflow"] == ["ZS-P04"]

    reviews.sign(
        run_id,
        ReviewRequest(decision=Decision.APPROVE, samples=signable, note="四角稳进，同意签发。"),
        "reviewer@demo.local",
    )
    response = client.get(f"/api/runs/{run_id}/handoff.csv", headers=headers)
    assert response.status_code == 200
    assert "ZS-P01" in response.text


def test_review_rejects_non_signable_sample(client, demo_dataset):
    run_id = _submit_and_run(demo_dataset)
    with pytest.raises(HTTPException) as exc:
        reviews.sign(
            run_id,
            ReviewRequest(decision=Decision.APPROVE, samples=["ZS-P04"], note="尝试签发候补样。"),
            "reviewer@demo.local",
        )
    assert exc.value.status_code == 422


def test_calibration_update_invalidates_unsigned_run(client, demo_dataset):
    run_id = _submit_and_run(demo_dataset)
    body = CalibrationRequest(tension_min=-0.9, tension_max=0.9, opening_min=-2.5, opening_max=2.5)
    item, invalidated = calibrations.update_calibration("ZS-1", body, "analyst@demo.local")
    assert item["version"] == 2
    assert invalidated == [run_id]
    with Session() as db:
        stored = db.get(Run, run_id)
        assert stored.status == Stage.INVALIDATED.value
        assert "校表" in stored.invalidation_reason

    # 失效单不能签发
    with pytest.raises(HTTPException) as exc:
        reviews.sign(
            run_id,
            ReviewRequest(decision=Decision.APPROVE, samples=["ZS-P01"], note="试图签发失效单。"),
            "reviewer@demo.local",
        )
    assert exc.value.status_code == 409

    # 按新校表重算后恢复可签，并记录新版本
    new_id = _submit_and_run(demo_dataset, label="按新校表重算")
    with Session() as db:
        renewed = db.get(Run, new_id)
        assert renewed.status == Stage.SUCCEEDED.value
        assert renewed.calibration_version["ZS-1"] == 2


def test_signed_run_keeps_original_judgement(client, demo_dataset):
    run_id = _submit_and_run(demo_dataset)
    reviews.sign(
        run_id,
        ReviewRequest(decision=Decision.APPROVE, samples=["ZS-P01", "ZS-P03"], note="已签发返穿。"),
        "reviewer@demo.local",
    )
    body = CalibrationRequest(tension_min=-1.0, tension_max=1.0, opening_min=-3.0, opening_max=3.0)
    _, invalidated = calibrations.update_calibration("ZS-1", body, "analyst@demo.local")
    assert invalidated == []
    with Session() as db:
        stored = db.get(Run, run_id)
        assert stored.status == Stage.SUCCEEDED.value
        assert db.scalar(select(Review).where(Review.run_id == run_id)) is not None


def test_sign_against_stale_calibration_is_invalidated(client, demo_dataset):
    run_id = _submit_and_run(demo_dataset)
    # 模拟计算完成后、签发前校表被改：生效版本已高于计算依据版本
    with Session.begin() as session:
        calib = session.scalar(select(Calibration).where(Calibration.loom == "ZS-1"))
        calib.version = 2
        calib.ranges = {"tension": [-1.1, 1.1], "opening": [-3.2, 3.2]}

    with pytest.raises(HTTPException) as exc:
        reviews.sign(
            run_id,
            ReviewRequest(decision=Decision.APPROVE, samples=["ZS-P01"], note="旧校表下签发。"),
            "reviewer@demo.local",
        )
    assert exc.value.status_code == 409
    with Session() as db:
        assert db.get(Run, run_id).status == Stage.INVALIDATED.value


def test_run_fails_without_calibration(db, seed_calibrations, demo_dataset):
    with db.begin() as session:
        session.query(Calibration).delete()
    _submit(demo_dataset)
    assert executor.claim() is None
    with Session() as session:
        run = session.query(Run).one()
        assert run.status == Stage.FAILED.value
        assert "校表" in run.error


def test_calibration_api_permissions_and_validation(client, tokens):
    viewer_headers = auth(tokens["viewer"])
    response = client.put(
        "/api/calibrations/ZS-2",
        headers=viewer_headers,
        json={"tension_min": 0.2, "tension_max": 0.1, "opening_min": -1.0, "opening_max": 1.0},
    )
    assert response.status_code == 403

    analyst_headers = auth(tokens["analyst"])
    response = client.put(
        "/api/calibrations/ZS-2",
        headers=analyst_headers,
        json={"tension_min": 0.2, "tension_max": 0.1, "opening_min": -1.0, "opening_max": 1.0},
    )
    assert response.status_code == 422  # 下限大于上限

    response = client.put(
        "/api/calibrations/ZS-9",
        headers=analyst_headers,
        json={"tension_min": -0.2, "tension_max": 0.2, "opening_min": -1.0, "opening_max": 1.0},
    )
    assert response.status_code == 422  # 非法织台

    response = client.get("/api/calibrations", headers=viewer_headers)
    assert response.status_code == 200
    assert len(response.json()) == 3


def test_executor_detects_calibration_change_during_run(db, seed_calibrations, demo_dataset):
    _submit(demo_dataset)
    job = executor.claim()
    assert job is not None
    run_id, lease, versions = job[0], job[1], job[5]

    # 计算进行中（未落库）校表被改：执行器落库前复查版本，转失效并丢弃结果
    with Session.begin() as session:
        calib = session.scalar(select(Calibration).where(Calibration.loom == "ZS-2"))
        calib.version = versions["ZS-2"] + 1
        calib.ranges = {"tension": [-0.8, 0.8], "opening": [-2.2, 2.2]}
        run = session.get(Run, run_id)
        run.status = Stage.RUNNING.value
        run.lease = lease

    executor.execute(job)
    with Session() as session:
        stored = session.get(Run, run_id)
        assert stored.status == Stage.INVALIDATED.value
        assert stored.result is None
        assert stored.artifact is None
