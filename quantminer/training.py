"""CPU-only walk-forward models. Validation and deployment are separate fits."""

import hashlib

import numpy as np
import polars as pl

from quantminer.materialize import source_version
from quantminer.runtime import digest, sha, ROOT

DAY = "trade_date"
MODELS = {}
MODEL_ERRORS = {}


def model(name, *, task="regression", title=None):
    """Local, reviewed sklearn-compatible factories. Never load text from an API call."""

    def register(factory):
        import re

        if not re.fullmatch(r"custom_[a-z][a-z0-9_]{0,39}", name) or name in MODELS:
            raise ValueError("模型名须以 custom_ 开头且不可重名")
        if task not in ("regression", "classification"):
            raise ValueError("自定义模型必须提供回归或二分类预测")
        MODELS[name] = (task, title or name, factory)
        return factory

    return register


# No discovery of local research scripts in public builds.


def model_task(name):
    if name == "logit":
        return "classification"
    if name == "lambdarank":
        return "ranking"
    if name.startswith("custom_"):
        if name not in MODELS:
            raise ValueError("自定义模型未登记 " + name)
        return MODELS[name][0]
    return "regression"


def estimator(spec):
    h = spec.training
    if spec.model == "ridge":
        from sklearn.linear_model import Ridge

        return Ridge(alpha=h.l2)
    if spec.model == "logit":
        from sklearn.linear_model import LogisticRegression

        return LogisticRegression(alpha=h.l2, random_state=h.seed, max_iter=500)
    if spec.model == "trees":
        from sklearn.ensemble import HistGradientBoostingRegressor

        return HistGradientBoostingRegressor(
            max_iter=h.rounds,
            max_leaf_nodes=h.leaves,
            learning_rate=h.rate,
            random_state=h.seed,
            early_stopping=False,
            l2_regularization=h.l2,
        )
    if spec.model in ("lightgbm", "lambdarank"):
        from lightgbm import LGBMRegressor, LGBMRanker

        ctor = LGBMRanker if spec.model == "lambdarank" else LGBMRegressor
        return ctor(
            random_state=h.seed,
            learning_rate=h.rate,
            reg_lambda=h.l2,
            deterministic=True,
            n_estimators=h.rounds,
            num_leaves=h.leaves,
            n_jobs=2,
            force_col_wise=True,
            verbosity=-1,
        )
    return MODELS[spec.model][2](h)


def label(y, task):
    return (y > 0).astype(int) if task == "classification" else y


def predict(model, x, task):
    if hasattr(model, "booster_"):
        values = model.booster_.predict(x, num_threads=2)
    elif task == "classification":
        values = model.predict_proba(x)[:, 1]
    else:
        values = model.predict(x)
    result = np.asarray(values, dtype=float)
    if result.shape != (len(x),) or not np.isfinite(result).all():
        raise ValueError("模型须输出每样本一个有限预测值")
    return np.round(result, 12)


def session_predictions(model, rows, x, task, spec, *, measured=False):
    """Local predict() implementations may normalize a batch cross-sectionally."""
    if not spec.model.startswith("custom_"):
        return predict(model, x, task)
    days = rows[DAY].to_numpy()
    if (days[1:] < days[:-1]).any():
        raise ValueError("自定义模型预测需要按交易日排序")
    cuts = np.r_[0, np.flatnonzero(days[1:] != days[:-1]) + 1, len(x)]
    scores = np.empty(len(x), dtype=float)
    for a, b in zip(cuts[:-1], cuts[1:], strict=True):
        scores[a:b] = predict(model, x[a:b], task)
    # A suspension at t+h is not a valid reason to remove a peer at time t.
    return scores[np.isfinite(rows["forward"].to_numpy())] if measured else scores


def validation_rows(data, spec):
    """Bound the label window first, then distinguish forecast and metric rows."""
    eligible = data.filter((pl.col(DAY) > spec.train_end) & (pl.col("exit") <= spec.validation_end))
    local = spec.model.startswith("custom_")
    if local:
        eligible = eligible.sort(DAY, "symbol")
    measured = eligible.filter(pl.col("forward").is_finite())
    return (eligible if local else measured), measured


def profile(x, features):
    """Smoothed feature frequencies in fixed rank bins, no future-fitted quantiles."""
    bins = np.linspace(0, 1, 11)

    def frequencies(v):
        hist = np.histogram(v, bins)[0] + 0.5
        return hist / hist.sum()

    return {k: frequencies(x[:, i]) for i, k in enumerate(features)}


def drift(train, current):
    return {
        k: round(float(((x - train[k]) * np.log(x / train[k])).sum()), 9)
        for k, x in current.items()
    }


def evaluate_predictions(y, s, task, dates):
    from sklearn.metrics import roc_auc_score

    n = len(y)
    if not n:
        return {"observed": 0}
    metrics = {"observed": n}
    if task == "classification":
        y = label(y, task)
        metrics.update(
            {
                "accuracy": round(float(((s >= 0.5) == y).mean()), 10),
                "auc": round(float(roc_auc_score(y, s)), 10) if len(np.unique(y)) > 1 else None,
                "brier": round(float(np.mean((s - y) ** 2)), 12),
            }
        )
    elif task == "ranking":
        from sklearn.metrics import ndcg_score
        from scipy.stats import rankdata

        values = []
        # Reuse contiguous sessions after a single stable sort, if needed. Equal
        # realised returns must have equal relevance regardless of ticker ordering.
        if (dates[1:] < dates[:-1]).any():
            order = np.argsort(dates, kind="stable")
            dates, y, s = dates[order], y[order], s[order]
        boundaries = np.r_[0, np.flatnonzero(dates[1:] != dates[:-1]) + 1, n]
        for start, end in zip(boundaries[:-1], boundaries[1:], strict=True):
            actual = y[start:end]
            if len(actual) > 1 and np.ptp(actual) > 0:
                relevance = (rankdata(actual, method="average") - 1) / (len(actual) - 1)
                values.append(ndcg_score(relevance[None, :], s[start:end][None, :], k=10))
        metrics["ndcg10"] = round(float(np.mean(values)), 9) if values else None
    else:
        mse = float(np.mean((s - y) ** 2))
        metrics.update(
            {
                "mae": round(float(np.abs(s - y).mean()), 12),
                "mse": round(mse, 12),
                "r2": round(1 - mse / float(np.var(y)), 9) if np.var(y) > 1e-16 else None,
            }
        )
    return metrics


def loss(y, p, dates, task):
    if task == "ranking":
        ndcg = evaluate_predictions(y, p, task, dates)["ndcg10"]
        if ndcg is None:
            raise ValueError("验证期内没有可比较的排序组")
        return 1 - ndcg
    return float(np.mean((label(y, task) - p) ** 2))


def choose(data, end, spec):
    valid = data.filter((pl.col("exit") <= end) & pl.col("forward").is_finite())
    if spec.training.window:
        visible = valid[DAY].unique().sort().tail(spec.training.window)
        if len(visible):
            valid = valid.filter(pl.col(DAY) >= visible[0])
    if valid.height < 50 or valid[DAY].n_unique() < 10:
        raise ValueError("至少需要 10 个交易日和 50 个到期的训练样本")
    cap = spec.training.max_samples
    if valid.height > cap:
        if spec.model == "lambdarank":
            table = valid.group_by(DAY).len().sort(DAY, descending=True)
            allowed = table.filter(pl.col("len").cum_sum() <= cap)
            if allowed.height < 10:
                raise ValueError("训练上限太小，无法保留十个完整截面")
            valid = valid.filter(pl.col(DAY) >= allowed[DAY].min())
        else:
            # Selection and production may receive symbol-major vs day-major
            # input. Sample canonical row indices without sorting a wide matrix.
            order = valid.select(pl.arg_sort_by([DAY, "symbol"])).to_series()
            valid = valid[order.sample(n=cap, seed=spec.training.seed)]
    return valid.sort(DAY, "symbol")


def fit(data, features, spec, end, task):
    sample = choose(data, end, spec)
    x = np.ascontiguousarray(sample.select(features).to_numpy())
    y = label(sample["forward"].to_numpy(), task)
    algo = estimator(spec)
    if task == "classification" and len(np.unique(y)) < 2:
        raise ValueError("二分类训练窗只有单一类别")
    if task == "ranking":
        groups = sample.group_by(DAY, maintain_order=True).len()["len"].to_list()
        target = (
            sample.select(
                (((pl.col("forward").rank().over(DAY) - 1) * 5 / pl.len().over(DAY)).floor()).cast(
                    pl.Int32
                )
            )
            .to_series()
            .to_numpy()
        )
        algo.fit(x, target, group=groups)
    else:
        algo.fit(x, y)
    data_id = hashlib.sha256(x.tobytes())
    data_id.update(np.ascontiguousarray(y).tobytes())
    row_id = sample.select(DAY, "symbol", "exit").hash_rows(seed=17).to_numpy()
    data_id.update(row_id.tobytes())
    params = spec.training.model_dump()
    version = digest(
        [
            sha(ROOT / "quantminer" / "training.py"),
            sha(ROOT / "requirements.txt"),
            spec.model,
            params,
            source_version(),
            features,
            data_id.hexdigest(),
            str(end),
            spec.horizon,
            spec.clip_tail,
            spec.neutralize,
            spec.orthogonal,
        ]
    )
    meta = {
        "id": version,
        "label_cutoff": str(end),
        "begin": str(sample[DAY].min()),
        "end": str(sample[DAY].max()),
        "max_exit": str(sample["exit"].max()),
        "n": sample.height,
        "sample": data_id.hexdigest(),
        "trading_days": sample[DAY].n_unique(),
        "purged": data.filter(
            (pl.col(DAY) <= end) & ((pl.col("exit") > end) | pl.col("exit").is_null())
        ).height,
    }
    if hasattr(algo, "coef_"):
        meta["coef"] = {
            k: round(float(v), 12)
            for k, v in zip(features, np.asarray(algo.coef_).reshape(-1), strict=True)
        }
        meta["intercept"] = round(float(np.asarray(algo.intercept_).flatten()[0]), 12)
    return algo, meta, profile(x, features)


def learn(data, features, spec, days, *, record=True):
    task = model_task(spec.model)
    # Stable observation order also fixes validation shuffles when the query plan changes.
    data = data.sort(DAY, "symbol")
    first, first_meta, _ = fit(data, features, spec, spec.train_end, task)
    validation, valid = validation_rows(data, spec)
    test_days = [d for d in days if d > spec.validation_end]
    if valid.height < 10 or not test_days:
        raise ValueError("验证期或样本外区间不足，请调整截止日期")
    xv = validation.select(features).to_numpy()
    yv = valid["forward"].to_numpy()
    dv = valid[DAY].to_numpy()
    pv = session_predictions(first, validation, xv, task, spec, measured=True)
    mse = loss(yv, pv, dv, task)
    importance = {}
    if record:
        rng = np.random.default_rng(spec.training.seed)
        for i, f in enumerate(features):
            xp = xv.copy()
            rng.shuffle(xp[:, i])
            shuffled = session_predictions(first, validation, xp, task, spec, measured=True)
            importance[f] = round(loss(yv, shuffled, dv, task) - mse, 12)
    cuts = [spec.validation_end]
    if spec.refit_days:
        cuts += test_days[spec.refit_days - 1 : -1 : spec.refit_days]
    result = []
    windows = []
    for start, end in zip(cuts, cuts[1:] + [test_days[-1]], strict=True):
        section = data.filter((pl.col(DAY) > start) & (pl.col(DAY) <= end))
        if section.height:
            model, meta, base = fit(data, features, spec, start, task)
            xs = section.select(features).to_numpy()
            pred = session_predictions(model, section, xs, task, spec)
            part = section.with_columns(pl.Series("score", pred))
            result.append(part)
            if record:
                psi = drift(base, profile(xs, features))
                pending = part.filter(pl.col("exit").is_null()).height
                realized = part.filter(pl.col("forward").is_finite()).height
                meta.update(
                    {
                        "first": str(section[DAY].min()),
                        "last": str(end),
                        "psi": psi,
                        "alert": section.height >= 100 and max(psi.values()) > 0.25,
                        "observed": realized,
                        "pending": pending,
                        "missing": part.height - realized - pending,
                        "predictions": len(pred),
                        "output": hashlib.sha256(pred.tobytes()).hexdigest(),
                    }
                )
                if hasattr(model, "booster_") and spec.model == "lightgbm":
                    # Contribution for the top candidate on the most recent prediction date.
                    tail = part.filter(pl.col(DAY) == part[DAY].max()).sort(
                        ["score", "symbol"], descending=[True, False]
                    )
                    leader = tail.head(1)
                    impact = model.booster_.predict(
                        leader.select(features).to_numpy(), pred_contrib=True, num_threads=1
                    )[0]
                    meta["explain"] = {
                        "date": str(leader[DAY].item()),
                        "symbol": leader["symbol"].item(),
                        "baseline": round(float(impact[-1]), 12),
                        "score": leader["score"].item(),
                        "contrib": {
                            k: round(float(v), 12)
                            for k, v in zip(features, impact[:-1], strict=True)
                        },
                    }
                windows.append(meta)
    if not result:
        raise ValueError("样本外无有效预测")
    combined = pl.concat(result)
    if not record:
        return combined, None
    measured = combined.filter(pl.col("forward").is_finite())
    from quantminer.prediction_audit import distribution

    output_audit = distribution(combined, test_days, windows)
    metrics = evaluate_predictions(
        measured["forward"].to_numpy(), measured["score"].to_numpy(), task, measured[DAY].to_numpy()
    )
    return combined, {
        "algorithm": spec.model,
        "task": task,
        "train_rows": first_meta["n"],
        "validation_rows": valid.height,
        "validation_mse": None if task == "ranking" else mse,
        "validation_loss": mse,
        "validation": evaluate_predictions(yv, pv, task, dv),
        "metrics": metrics,
        "initial": first_meta,
        "importance": importance,
        "windows": windows,
        "score_audit": output_audit,
        "seed": spec.training.seed,
        "snapshot": spec.version,
        "features": features,
        "params": spec.training.model_dump(),
        "feature_code": source_version(),
        "pending": sum(w["pending"] for w in windows),
        "missing": sum(w["missing"] for w in windows),
        "notice": "使用已到期收益滚动重训。置换重要度按验证损失增加量估计。PSI 的 0.25 阈值仅作提醒，样本不足 100 条不告警。",
    }
