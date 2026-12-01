import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score

from .features import WeaveFeatures


def _check_historical_batches(train, calibrate, holdout):
    for data in (train, calibrate, holdout):
        labels = [row["fault"] for row in data]
        if len(data) < 20 or any(value not in (0, 1) for value in labels) or min(labels.count(0), labels.count(1)) < 5:
            raise ValueError("训练、校准和留出批各需至少 20 条有真值的记录，两类各至少 5 条。")


def fit_model(rows):
    """仅用历史样片（训练/校准/留出）拟合缩放、交叉模型与温标校准，模型本身不随校表改变。"""
    train, calibrate, holdout, pending = (
        [row for row in rows if row["split"] == split] for split in ("训练", "校准", "留出", "待处理")
    )
    _check_historical_batches(train, calibrate, holdout)
    if not pending or any(row["fault"] is not None for row in pending):
        raise ValueError("需要至少一条无真值的待复穿样。")
    encoder = WeaveFeatures(train)
    scores, forecasts = {}, None
    y_train, y_cal, y_hold = ([int(row["fault"]) for row in data] for data in (train, calibrate, holdout))
    for crossed, name in ((False, "主项基线"), (True, "含交叉")):
        model = LogisticRegression(C=2, max_iter=300).fit(encoder.transform(train, crossed), y_train)

        def logit(data):
            return model.decision_function(encoder.transform(data, crossed)).reshape(-1, 1)

        calibrator = LogisticRegression(C=5).fit(logit(calibrate), y_cal)
        hold_prob = calibrator.predict_proba(logit(holdout))[:, 1]
        scores.update({f"{name}留出 Brier": brier_score_loss(y_hold, hold_prob),
                       f"{name}留出 AUC": roc_auc_score(y_hold, hold_prob)})
        if crossed:
            forecasts = (encoder, model, calibrator)
    return pending, forecasts, scores


def _corner_rows(row, deviations):
    """张力计与开口尺各自只有 min/max 两个零点偏差端点，四角即覆盖全部偏差组合。"""
    tension_range = deviations["tension"]
    opening_range = deviations["opening"]
    corners = []
    for tension_delta, opening_delta in (
        (tension_range[0], opening_range[0]),
        (tension_range[0], opening_range[1]),
        (tension_range[1], opening_range[0]),
        (tension_range[1], opening_range[1]),
    ):
        adjusted = {**row}
        adjusted["tension"] = row["tension"] + tension_delta
        adjusted["opening"] = row["opening"] + opening_delta
        corners.append(adjusted)
    return corners


def forecast_corners(pending, fitted, calibration_map):
    """对每条待处理样片，按所属织台校表的四个偏差角点各算一次校准概率。

    返回 {sample_id: {"loom": loom, "scenarios": [四个概率]}}，顺序与 _corner_rows 一致。
    """
    encoder, model, calibrator = fitted
    missing = sorted({row["loom"] for row in pending} - set(calibration_map))
    if missing:
        raise ValueError(f"织台 {' / '.join(missing)} 缺少校表数据，无法计算零点偏差情景。")
    grouped = {}
    for row in pending:
        corners = _corner_rows(row, calibration_map[row["loom"]])
        matrix = encoder.transform(corners, crossed=True)
        probabilities = calibrator.predict_proba(model.decision_function(matrix).reshape(-1, 1))[:, 1]
        grouped[row["sample_id"]] = {"loom": row["loom"], "scenarios": np.asarray(probabilities, dtype=float)}
    return grouped


def train(rows):
    """兼容旧调用：无校表情景时按原始测量值给出单点概率。"""
    pending, fitted, scores = fit_model(rows)
    encoder, model, calibrator = fitted
    matrix = encoder.transform(pending, crossed=True)
    forecasts = calibrator.predict_proba(model.decision_function(matrix).reshape(-1, 1))[:, 1]
    return pending, np.asarray(forecasts), scores
