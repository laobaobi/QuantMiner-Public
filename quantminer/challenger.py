"""Paired model comparisons. Read archived runs, never change the current strategy."""

import re
from math import fsum, isfinite
from statistics import fmean

from quantminer import artifacts, portfolio, store
from quantminer.model_board import MIN_COMMON, identity, recipe_key
from quantminer.observations import exits_for_sessions

# Leave inputs and portfolio rules fixed. Only the fitted estimator may vary.
VARIANT = {"title", "model", "training", "refit_days", "full_report", "sensitivity", "tuning"}


def held_out(doc):
    config = doc["spec"]
    if config["model"] == "rank" or not config["validation_end"]:
        raise ValueError("请选择有独立验证期的模型回测")
    dates = [item["date"] for item in doc["daily"]]
    if not dates or dates != sorted(set(dates)) or dates[0] <= config["validation_end"]:
        raise ValueError("样本外账本日期无效")
    if not doc["evaluation"] or config.get("version") != doc["version"]:
        raise ValueError("缺少评估池或数据版本不匹配")
    calendar = set(dates)
    for value in doc["evaluation"].values():
        ranked = [item["date"] for item in value["daily"]]
        if len(set(ranked)) != len(ranked) or not set(ranked) <= calendar:
            raise ValueError("模型评价日期重复或越界")
        info = value["model"]
        if info.get("snapshot") != doc["version"] or not info.get("windows"):
            raise ValueError("模型与研究版本不一致")
        for window in info["windows"]:
            if not window["max_exit"] <= window["label_cutoff"] < window["first"] <= window["last"]:
                raise ValueError("模型训练标签超出了允许的截止日期")
    return dates


def drift(rows):
    weights = {k: x["weight"] for k, x in rows["targets"].items()}
    weights["cash"] = rows["cash_weight"]
    if (
        any(not isfinite(v) or v < -1e-8 for v in weights.values())
        or abs(fsum(weights.values()) - 1) > 1e-6
    ):
        raise ValueError("目标权重无法与现金对齐")
    return weights


def track(report, dates):
    decisions = {x["date"]: x for x in report["decisions"]}
    if len(decisions) != len(report["decisions"]) or set(decisions) - set(dates):
        raise ValueError("模型目标日期重复或越界")
    w = {"cash": 1.0}
    for d in dates:
        if d in decisions:
            w = drift(decisions[d])
        yield w


def paired_ic(a, b, scheduled):
    def finite(data):
        return {
            x["date"]: x["rank_ic"]
            for x in data["daily"]
            if x["rank_ic"] is not None and isfinite(x["rank_ic"]) and x["date"] in scheduled
        }

    first, second = finite(a), finite(b)
    aligned = sorted(first.keys() & second.keys())
    changes = [second[d] - first[d] for d in aligned]
    return {
        "common": len(aligned),
        "unpaired": len(first.keys() ^ second.keys()),
        "base": fmean(first[d] for d in aligned) if aligned else None,
        "candidate": fmean(second[d] for d in aligned) if aligned else None,
        "improved": sum(x > 0 for x in changes) / len(changes) if changes else None,
        "gap": fmean(changes) if changes else None,
    }


def paired(a, b):
    dates = held_out(a)
    if dates != held_out(b) or a["version"] != b["version"]:
        raise ValueError("数据版或样本外交易日不同，请按同一数据版重跑")
    if set(a["evaluation"]) != set(b["evaluation"]):
        raise ValueError("评估池不同")
    left, right = a["spec"], b["spec"]
    mismatch = [
        k
        for k in sorted(left.keys() | right.keys())
        if k not in VARIANT and left.get(k) != right.get(k)
    ]
    if mismatch:
        raise ValueError(
            "固定输入或交易规则不同，请用同一模板重跑。差异项 " + "、".join(mismatch[:8])
        )
    if not any(left.get(k) != right.get(k) for k in ("model", "training", "refit_days")):
        raise ValueError("两个模型的算法、训练参数和重训周期完全相同")
    # Portfolio comparison already enforces equal benchmark and reporting period.
    comp = portfolio.compare([a, b])
    gaps = []
    for d, x, y, w, v in zip(
        dates, a["daily"], b["daily"], track(a, dates), track(b, dates), strict=True
    ):
        if x["benchmark"] != y["benchmark"]:
            raise ValueError("基准序列不匹配")
        difference = 0.5 * fsum(
            abs(w.get(k, 0.0) - v.get(k, 0.0)) for k in sorted(w.keys() | v.keys())
        )
        gaps.append(
            {
                "date": d,
                "target": difference,
                "gap": y["net"] - x["net"],
                "baseline": x["net"],
                "candidate": y["net"],
            }
        )
    signals = [
        {r["date"] for r in report["decisions"] if r["reason"] == "rebalance"} for report in (a, b)
    ]
    common = signals[0] & signals[1]
    exits = exits_for_sessions(
        dates, [i for i, d in enumerate(dates) if d in common], left["horizon"]
    )
    rows = []
    for key, x in a["evaluation"].items():
        y = b["evaluation"][key]
        if x["model"]["feature_code"] != y["model"]["feature_code"]:
            raise ValueError("特征版本不同")
        result = paired_ic(x, y, exits)
        rows.append(
            {
                "pool": key,
                **result,
                "attention": result["common"] < MIN_COMMON,
                "unavailable": len(exits) - result["common"] - result["unpaired"],
                "score_alerts": [z["model"].get("score_audit", {}).get("alerts") for z in (x, y)],
                "alerts": [
                    sum(bool(w.get("alert")) for w in z["model"]["windows"]) for z in (x, y)
                ],
            }
        )
    return {
        "version": a["version"],
        "validation_end": left["validation_end"],
        "series": gaps,
        "paired": rows,
        "rebalance": len(common),
        "horizon": left["horizon"],
        "matured": len(exits),
        "pending": len(common) - len(exits),
        "latest_mature": max(exits, default=None),
        "latest_exit": max(exits.values(), default=None),
        "mismatched_dates": len(signals[0] ^ signals[1]),
        "target_mean": fmean(r["target"] for r in gaps),
        "target_max": max(r["target"] for r in gaps),
        "roles": [
            {
                "title": z["spec"]["title"],
                "key": identity(z["spec"]),
                "model": z["spec"]["model"],
                "fingerprint": z["fingerprint"],
                "refit_days": z["spec"]["refit_days"],
                "params": z["spec"]["training"],
                "summary": z["summary"],
            }
            for z in (a, b)
        ],
        "attribution": comp[1]["difference"],
    }


def review(baseline, candidate):
    if baseline == candidate or not all(
        re.fullmatch("[a-f0-9]{32}", x) for x in (baseline, candidate)
    ):
        raise ValueError("请选择两个不同的模型回测")
    runs = [store.lookup(k) for k in (baseline, candidate)]
    if any(j["state"] != "succeeded" or j["kind"] != "backtest" for j in runs):
        raise ValueError("只比较已完成的模型回测")
    code = runs[0]["summary"].get("code")
    if not code or code != runs[1]["summary"].get("code"):
        raise ValueError("实验代码版不同，请先按同一版重跑")
    from quantminer.lineage import verify

    verified = [verify(run) for run in runs]
    reports = [artifacts.read_result(k) for k in (baseline, candidate)]
    for doc, run in zip(reports, runs, strict=True):
        if (
            doc["version"] != run["summary"]["version"]
            or doc["fingerprint"] != run["summary"]["fingerprint"]
        ):
            raise ValueError("实验版本或结果指纹不匹配")
    return {
        **paired(*reports),
        "code": code,
        "outputs": [m["output"] for m in verified],
        "track": recipe_key(reports[0]["spec"], code),
        "archived": [r["archived"] for r in runs],
        "baseline": baseline,
        "candidate": candidate,
    }
