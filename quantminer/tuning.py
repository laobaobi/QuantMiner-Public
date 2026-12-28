"""Bounded, single-threaded Optuna selection. Test rows are never loaded here."""

import sys
import time
from pathlib import Path

import polars as pl

from quantminer import blend, training
from quantminer.panel import load_panel
from quantminer.runtime import digest, ROOT, sha
from quantminer.signals import matrix, summarize_ic


def optimizer():
    # Use an optional isolated target, leaving the ingestion, Airflow and workbench locks intact.
    target = Path(sys.executable).absolute().parents[2] / "tuning"
    if not target.is_dir():
        raise ValueError("需单独安装可选的选参扩展")
    if str(target) not in sys.path:
        sys.path.append(str(target))
    import optuna

    optuna.logging.set_verbosity(optuna.logging.ERROR)
    return optuna


def constrained(spec, window=None, l2=None):
    factors = list(spec.factors)
    if window:
        factors[0] = factors[0].model_copy(update={"window": window})
    params = spec.training
    if l2 is not None:
        params = params.model_copy(update={"l2": l2})
    return spec.params(factors=factors, training=params, tuning=None)


def score(candidate):
    # Keep the internal validation end as a feature bound, and avoid any test-period labels.
    clipped = candidate.model_copy(update={"end": candidate.validation_end})
    panel = load_panel(clipped)
    metrics = {}
    for key, pool in candidate.pools.items():
        if not pool.budget:
            continue
        factors, _, names, _, _, data = matrix(panel, clipped, key, pool, True)
        if candidate.model == "rank":
            data, _ = blend.merge(data, factors, names, candidate)
        validation, valid = training.validation_rows(data, candidate)
        if valid.height < 10:
            raise ValueError("验证可用样本少于 10 条")
        if candidate.model != "rank":
            task = training.model_task(candidate.model)
            model, _, _ = training.fit(data, names, candidate, candidate.train_end, task)
            estimates = training.session_predictions(
                model,
                validation,
                validation.select(names).to_numpy(),
                task,
                candidate,
                measured=True,
            )
            valid = valid.with_columns(pl.Series("score", estimates))
        quality = summarize_ic(valid)["rank_ic"]
        if quality["n"] < 5 or quality["mean"] is None:
            raise ValueError("验证区间不足五个有效 Rank IC")
        metrics[key] = {
            "n": quality["n"],
            "rank_ic": round(quality["mean"], 12),
            "last_label": str(valid["exit"].max()),
            "samples": valid.height,
        }
    return round(
        sum(candidate.pools[k].budget * m["rank_ic"] for k, m in metrics.items()), 12
    ), metrics


def select(spec, progress=lambda *a: None):
    optuna = optimizer()
    config = spec.tuning
    choices = {}
    if config.windows:
        choices["window"] = sorted(set(config.windows))
    if spec.model != "rank" and config.regularization:
        choices["l2"] = sorted(set(config.regularization))
    if not any(len(v) > 1 for v in choices.values()):
        raise ValueError("至少指定两个不同的候选参数")
    if config.method == "tpe":
        sampler = optuna.samplers.TPESampler(seed=spec.training.seed, n_startup_trials=3)
    elif config.method == "random":
        sampler = optuna.samplers.RandomSampler(seed=spec.training.seed)
    else:
        sampler = optuna.samplers.GridSampler(choices, seed=spec.training.seed)
    study = optuna.create_study(direction="maximize", sampler=sampler)
    trace = []
    known = {}
    started = time.monotonic()

    def evaluate(trial):
        params = {k: trial.suggest_categorical(k, v) for k, v in choices.items()}
        key = digest(params)
        row = {"trial": trial.number + 1, "params": params}
        trace.append(row)
        progress(
            4 + int(5 * trial.number / config.trials),
            f"验证集选参 {trial.number + 1} / {config.trials}",
        )
        if key in known:
            row.update(status="重复候选", score=known[key])
            return known[key]
        try:
            value, groups = score(constrained(spec, **params))
        except ValueError as bad:
            row.update(status="剔除", reason=str(bad)[:160])
            raise optuna.TrialPruned from bad
        known[key] = value
        row.update(status="完成", score=value, groups=groups)
        return value

    # No work is launched after the limit. An in-flight trial finishes at a safe boundary.
    study.optimize(
        evaluate, n_trials=config.trials, n_jobs=1, timeout=config.seconds, show_progress_bar=False
    )
    if not known:
        raise ValueError("没有有效候选，建议扩大验证窗口。" + trace[-1].get("reason", ""))
    best = study.best_params
    selected = constrained(spec, **best).params(holdout_only=True)
    return selected, {
        "method": config.method,
        "trials": trace,
        "goal": "验证期资产池预算加权平均 Rank IC",
        "parameters": best,
        "seed": spec.training.seed,
        "end": str(spec.validation_end),
        "score": study.best_value,
        "budget": config.model_dump(),
        "environment": sha(ROOT / "requirements.txt"),
        "time_limited": len(trace) < config.trials and time.monotonic() - started >= config.seconds,
        "note": "仅首个因子搜索窗口。策略参数由验证集确定，仅测试期开始后允许产生回测订单。自动重训沿用已选参数。",
    }
