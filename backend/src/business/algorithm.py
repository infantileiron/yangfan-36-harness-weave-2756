from .calibration import fit_model, forecast_corners
from .handoff import plan_rows


def analyze(rows, parameter, calibration_map, calibration_versions=None):
    """原模型只在历史样片上训练；待处理样按所属织台校表的四角零点偏差重算风险。"""
    pending, fitted, scores = fit_model(rows)
    corners = forecast_corners(pending, fitted, calibration_map)
    result = plan_rows(pending, corners, parameter)
    signable = [row["sample_id"] for row in result if row["signable"]]
    return {
        "rows": result,
        "summary": f"生成 {len(result)} 条错综复穿建议，其中 {len(signable)} 条四角偏差下稳进且过线。",
        "metrics": [dict(label=label, value=round(float(value), 5)) for label, value in scores.items()],
        "calibration_versions": calibration_versions or {},
        "notes": [
            "训练、独立校准、独立留出使用分离样片，模型不随校表数据改变。",
            "张力计与开口尺只测零点偏差范围，四角偏差组合覆盖全部取值，同织台样片共用一组校表。",
            "四个偏差情景都达到概率线、且在本台每个情景都居前两名的样片才可签发；同分按样片编号升序。",
            "校表数据修改后，涉及织台的未签旧单失效，需要按新校表重算。",
        ],
    }
