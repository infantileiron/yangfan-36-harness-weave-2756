from sqlalchemy import select

from src.config.settings import Session
from src.constants.workflow import Decision, Stage
from src.models.audit import Event
from src.models.review import Review
from src.models.run import Run
from src.schemas.requests import CalibrationRequest, RunRequest
from src.services import calibrations, executor, runs

from conftest import auth


def _submit_and_run(dataset_id):
    runs.submit(RunRequest(dataset_id=dataset_id, label="http 测试", parameter=0.7), "analyst@demo.local")
    job = executor.claim()
    assert job is not None
    executor.execute(job)
    return job[0]


def test_http_review_flow_and_permissions(client, tokens, demo_dataset):
    run_id = _submit_and_run(demo_dataset)
    signable = None
    with Session() as db:
        signable = [row["sample_id"] for row in db.get(Run, run_id).result["rows"] if row["signable"]]

    # 未登录拒绝
    response = client.post(
        f"/api/runs/{run_id}/review",
        json={"decision": "approve", "samples": signable, "note": "无令牌签发。"},
    )
    assert response.status_code == 401

    # 分析员无权签发
    response = client.post(
        f"/api/runs/{run_id}/review",
        headers=auth(tokens["analyst"]),
        json={"decision": "approve", "samples": signable, "note": "越权签发。"},
    )
    assert response.status_code == 403

    # 复核员正常签发
    response = client.post(
        f"/api/runs/{run_id}/review",
        headers=auth(tokens["reviewer"]),
        json={"decision": "approve", "samples": signable, "note": "复核通过，签发。"},
    )
    assert response.status_code == 201
    assert response.json()["decision"] == Decision.APPROVE.value

    # 重复签发被拒
    response = client.post(
        f"/api/runs/{run_id}/review",
        headers=auth(tokens["reviewer"]),
        json={"decision": "hold", "samples": [], "note": "再次决定。"},
    )
    assert response.status_code == 409

    # 复核记录与审计可查
    response = client.get("/api/reviews", headers=auth(tokens["viewer"]))
    assert response.status_code == 200
    assert any(item["run_id"] == run_id for item in response.json())
    response = client.get("/api/audit", headers=auth(tokens["viewer"]))
    actions = {event["action"] for event in response.json()}
    assert "review_approve" in actions and "calibration_updated" not in actions


def test_http_calibration_update_returns_invalidated(client, tokens, demo_dataset):
    run_id = _submit_and_run(demo_dataset)
    response = client.put(
        "/api/calibrations/ZS-3",
        headers=auth(tokens["analyst"]),
        json={"tension_min": -0.7, "tension_max": 0.7, "opening_min": -2.0, "opening_max": 2.0},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["calibration"]["version"] == 2
    assert run_id in payload["invalidated_run_ids"]

    response = client.get("/api/calibrations", headers=auth(tokens["viewer"]))
    zs3 = next(item for item in response.json() if item["loom"] == "ZS-3")
    assert zs3["ranges"] == {"tension": [-0.7, 0.7], "opening": [-2.0, 2.0]}

    with Session() as db:
        assert db.get(Run, run_id).status == Stage.INVALIDATED.value
        assert db.scalar(select(Event).where(Event.action == "run_invalidated")) is not None


def test_http_run_detail_exposes_invalidation_state(client, tokens, demo_dataset):
    run_id = _submit_and_run(demo_dataset)
    calibrations.update_calibration(
        "ZS-2",
        CalibrationRequest(tension_min=-0.4, tension_max=0.4, opening_min=-1.0, opening_max=1.0),
        "analyst@demo.local",
    )
    response = client.get(f"/api/runs/{run_id}", headers=auth(tokens["viewer"]))
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == Stage.INVALIDATED.value
    assert body["invalidation_reason"]
    assert body["review"] is None


def test_hold_decision_does_not_require_samples(client, tokens, demo_dataset):
    run_id = _submit_and_run(demo_dataset)
    response = client.post(
        f"/api/runs/{run_id}/review",
        headers=auth(tokens["reviewer"]),
        json={"decision": "hold", "samples": [], "note": "证据不足，暂缓签发。"},
    )
    assert response.status_code == 201
    with Session() as db:
        review = db.scalar(select(Review).where(Review.run_id == run_id))
        assert review.decision == Decision.HOLD.value

    # 已决定（退回）的单子同样不被校表更新失效
    _, invalidated = calibrations.update_calibration(
        "ZS-1",
        CalibrationRequest(tension_min=-0.3, tension_max=0.3, opening_min=-0.8, opening_max=0.8),
        "analyst@demo.local",
    )
    assert invalidated == []


def test_invalidated_run_cannot_export_stale_artifact(client, tokens, demo_dataset):
    """校表变更失效后，旧 CSV 明细与交接单都不得再导出。"""
    run_id = _submit_and_run(demo_dataset)
    headers = auth(tokens["viewer"])
    assert client.get(f"/api/runs/{run_id}/csv", headers=headers).status_code == 200

    calibrations.update_calibration(
        "ZS-2",
        CalibrationRequest(tension_min=-0.4, tension_max=0.4, opening_min=-1.2, opening_max=1.2),
        "analyst@demo.local",
    )
    assert client.get(f"/api/runs/{run_id}/csv", headers=headers).status_code == 409
    assert client.get(f"/api/domain/rethread-board/{run_id}", headers=headers).status_code == 409
    assert client.get(f"/api/runs/{run_id}/handoff.csv", headers=headers).status_code == 409


def test_signed_run_is_excluded_from_later_invalidation(client, tokens, demo_dataset):
    """已签发单的判定被保留：之后任何校表更新都不再使其失效。"""
    run_id = _submit_and_run(demo_dataset)
    response = client.post(
        f"/api/runs/{run_id}/review",
        headers=auth(tokens["reviewer"]),
        json={"decision": "hold", "samples": [], "note": "先退回，后续再算。"},
    )
    assert response.status_code == 201

    response = client.put(
        "/api/calibrations/ZS-1",
        headers=auth(tokens["analyst"]),
        json={"tension_min": -0.6, "tension_max": 0.6, "opening_min": -1.8, "opening_max": 1.8},
    )
    assert response.status_code == 200
    assert run_id not in response.json()["invalidated_run_ids"]
    with Session() as db:
        assert db.get(Run, run_id).status == Stage.SUCCEEDED.value
        assert db.scalar(select(Review).where(Review.run_id == run_id)) is not None


def client_post_review(client, token, run_id):
    with Session() as db:
        signable = [row["sample_id"] for row in db.get(Run, run_id).result["rows"] if row["signable"]]
    return client.post(
        f"/api/runs/{run_id}/review",
        headers=auth(token),
        json={"decision": "approve", "samples": signable, "note": "签发测试。"},
    )
