import pytest

from src.business.algorithm import analyze
from src.business.calibration import fit_model, forecast_corners
from src.business.demo import demo_rows
from src.business.handoff import plan_rows

LOOMS = ("ZS-1", "ZS-2", "ZS-3")
THRESHOLD = 0.7


@pytest.fixture()
def fitted():
    rows = demo_rows()
    pending, fitted_model, scores = fit_model(rows)
    return rows, pending, fitted_model, scores


def uniform_map(ranges):
    return {loom: ranges for loom in LOOMS}


def test_four_corner_scenarios_and_worst_case_risk(fitted):
    rows, pending, fitted_model, _ = fitted
    cmap = uniform_map({"tension": [-0.5, 0.5], "opening": [-1.5, 1.5]})
    corners = forecast_corners(pending, fitted_model, cmap)
    target = corners["ZS-P01"]
    assert len(target["scenarios"]) == 4
    result = plan_rows(pending, corners, THRESHOLD)
    by_id = {row["sample_id"]: row for row in result}
    p01 = by_id["ZS-P01"]
    # risk 取四角最差值，且四个情景全部过线才可签
    assert p01["risk"] == round(float(target["scenarios"].min()), 5)
    assert p01["signable"] is True
    assert all(value >= THRESHOLD for value in p01["scenario_risks"])


def test_one_corner_below_threshold_keeps_sample(fitted):
    rows, pending, fitted_model, _ = fitted
    # 大偏差下 ZS-P06 存在低于概率线的角点
    cmap = uniform_map({"tension": [-1.5, 1.5], "opening": [-4.0, 4.0]})
    corners = forecast_corners(pending, fitted_model, cmap)
    result = plan_rows(pending, corners, THRESHOLD)
    p06 = next(row for row in result if row["sample_id"] == "ZS-P06")
    assert p06["signable"] is False
    assert p06["decision"] == "保留织样"
    assert min(p06["scenario_risks"]) < THRESHOLD


def test_top_two_per_loom_overflow_is_waitlisted(fitted):
    rows, pending, fitted_model, _ = fitted
    cmap = uniform_map({"tension": [-0.5, 0.5], "opening": [-1.5, 1.5]})
    corners = forecast_corners(pending, fitted_model, cmap)
    result = plan_rows(pending, corners, THRESHOLD)
    by_id = {row["sample_id"]: row for row in result}
    # ZS-1 的 P01、P03 四角稳进且居前两席；P04 同样稳进过线但排第三
    assert by_id["ZS-P01"]["decision"] == "当班复穿"
    assert by_id["ZS-P03"]["decision"] == "当班复穿"
    assert by_id["ZS-P04"]["signable"] is False
    assert by_id["ZS-P04"]["decision"] == "候补复穿"
    seated = [row["sample_id"] for row in result if row["decision"] == "当班复穿" and row["loom"] == "ZS-1"]
    assert seated == ["ZS-P01", "ZS-P03"]


def test_all_pending_samples_are_listed(fitted):
    rows, pending, fitted_model, _ = fitted
    cmap = uniform_map({"tension": [-0.5, 0.5], "opening": [-1.5, 1.5]})
    result = plan_rows(pending, forecast_corners(pending, fitted_model, cmap), THRESHOLD)
    assert len(result) == len(pending)
    assert {row["sample_id"] for row in result} == {row["sample_id"] for row in pending}


def test_same_loom_shares_one_calibration(fitted):
    rows, pending, fitted_model, _ = fitted
    cmap = {
        "ZS-1": {"tension": [-0.5, 0.5], "opening": [-1.5, 1.5]},
        "ZS-2": {"tension": [-1.2, 1.2], "opening": [-3.0, 3.0]},
        "ZS-3": {"tension": [-0.1, 0.1], "opening": [-0.2, 0.2]},
    }
    corners_a = forecast_corners(pending, fitted_model, cmap)
    # 同织台更换为完全相同的另一组对象，结果必须一致
    cmap_copy = {loom: {"tension": list(value["tension"]), "opening": list(value["opening"])}
                 for loom, value in cmap.items()}
    corners_b = forecast_corners(pending, fitted_model, cmap_copy)
    for sample_id, item in corners_a.items():
        assert item["scenarios"].tolist() == pytest.approx(corners_b[sample_id]["scenarios"].tolist())


def test_missing_loom_calibration_raises(fitted):
    rows, pending, fitted_model, _ = fitted
    cmap = {"ZS-1": {"tension": [0.0, 0.0], "opening": [0.0, 0.0]}}
    with pytest.raises(ValueError, match="缺少校表数据"):
        forecast_corners(pending, fitted_model, cmap)


def test_model_does_not_change_with_calibration(fitted):
    rows, _, _, baseline_scores = fitted
    small = analyze(rows, THRESHOLD, uniform_map({"tension": [-0.2, 0.2], "opening": [-0.5, 0.5]}),
                    {loom: 1 for loom in LOOMS})
    large = analyze(rows, THRESHOLD, uniform_map({"tension": [-1.5, 1.5], "opening": [-4.0, 4.0]}),
                    {loom: 2 for loom in LOOMS})
    # 历史样片上的留出指标与校表无关，原模型保持不变
    assert small["metrics"] == large["metrics"]
    labels = {metric["label"] for metric in small["metrics"]}
    assert {"含交叉留出 Brier", "含交叉留出 AUC", "主项基线留出 Brier", "主项基线留出 AUC"} <= labels


def test_tie_breaks_by_sample_id_ascending():
    # 构造同分场景：同织台三条样片在四个情景下概率完全一致
    pending = [
        {"sample_id": "ZS-B09", "loom": "ZS-2", "tension": 5.0, "opening": 5.0, "repeat": 10.0, "fault": None},
        {"sample_id": "ZS-B02", "loom": "ZS-2", "tension": 5.0, "opening": 5.0, "repeat": 10.0, "fault": None},
        {"sample_id": "ZS-B05", "loom": "ZS-2", "tension": 5.0, "opening": 5.0, "repeat": 10.0, "fault": None},
    ]
    scenarios = [0.91, 0.92, 0.93, 0.94]
    corners = {
        row["sample_id"]: {"loom": "ZS-2", "scenarios": __import__("numpy").asarray(scenarios)}
        for row in pending
    }
    result = plan_rows(pending, corners, THRESHOLD)
    assert [row["sample_id"] for row in result] == ["ZS-B02", "ZS-B05", "ZS-B09"]
    assert [row["decision"] for row in result] == ["当班复穿", "当班复穿", "候补复穿"]


def test_zero_width_ranges_reproduce_single_point(fitted):
    rows, pending, fitted_model, _ = fitted
    zero_map = uniform_map({"tension": [0.0, 0.0], "opening": [0.0, 0.0]})
    corners = forecast_corners(pending, fitted_model, zero_map)
    for item in corners.values():
        assert len(set(round(float(v), 12) for v in item["scenarios"])) == 1
