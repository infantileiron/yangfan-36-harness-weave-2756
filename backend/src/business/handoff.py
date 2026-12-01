from collections import defaultdict


def _loom_rank_sets(corners):
    """每个偏差情景下，各织台按（概率降序、样片编号升序）取前两名。"""
    scenario_count = len(next(iter(corners.values()))["scenarios"])
    rank_sets = [set() for _ in range(scenario_count)]
    by_loom = defaultdict(list)
    for sample_id, item in corners.items():
        by_loom[item["loom"]].append(sample_id)
    for scenario in range(scenario_count):
        for sample_ids in by_loom.values():
            ordered = sorted(sample_ids, key=lambda sid: (-corners[sid]["scenarios"][scenario], sid))
            rank_sets[scenario].update(ordered[:2])
    return rank_sets


def plan_rows(pending, corners, threshold):
    """四角偏差全部过线、且在本台每个情景都居前两席的样片才可签。

    全部待处理样片都列入结果：可签样受两席约束，稳进但被挤占的进候补，
    任一情景未过概率线的保留织样。同概率按样片编号升序。
    """
    rank_sets = _loom_rank_sets(corners)
    occupied = defaultdict(int)
    rows = []
    ordering = sorted(
        pending,
        key=lambda row: (-float(corners[row["sample_id"]]["scenarios"].min()), row["sample_id"]),
    )
    for row in ordering:
        sample_id = row["sample_id"]
        item = corners[sample_id]
        scenarios = [round(float(value), 5) for value in item["scenarios"]]
        worst = round(float(item["scenarios"].min()), 5)
        best = round(float(item["scenarios"].max()), 5)
        robust_pass = bool((item["scenarios"] >= threshold).all())
        always_top_two = all(sample_id in rank_set for rank_set in rank_sets)
        signable = robust_pass and always_top_two
        if not robust_pass:
            decision = "保留织样"
        elif not signable or occupied[item["loom"]] >= 2:
            decision = "候补复穿"
        else:
            occupied[item["loom"]] += 1
            decision = "当班复穿"
        rows.append(dict(
            sample_id=sample_id, loom=item["loom"], risk=worst, risk_max=best,
            scenario_risks=scenarios, signable=signable, decision=decision,
        ))
    return rows


def project_handoff(result, approved):
    groups = defaultdict(lambda: {"rethread": [], "overflow": [], "approved": []})
    for row in result["rows"]:
        group = groups[row["loom"]]
        if row["decision"] == "当班复穿":
            group["rethread"].append(row["sample_id"])
            if row["sample_id"] in approved:
                group["approved"].append(row["sample_id"])
        elif row["decision"] == "候补复穿":
            group["overflow"].append(row["sample_id"])
    return {"rows": result["rows"], "looms": dict(groups)}
