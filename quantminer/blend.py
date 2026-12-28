"""Point-in-time cross-sectional preprocessing and matured-label factor weights."""

import numpy as np
import polars as pl

DAY = "trade_date"
DYNAMIC = {"rolling_ic", "rolling_ir", "optimal"}


def preprocess(data, names, spec):
    """Within-day controls. No fitted statistics are shared across dates."""
    size = spec.neutralize in ("size", "both")
    industry = spec.neutralize in ("industry", "both")
    if size:
        data = data.filter(pl.col("total_mv").is_finite() & (pl.col("total_mv") > 0))
    if industry:
        data = data.filter(pl.col("sector").is_not_null())
    if spec.clip_tail:
        q = spec.clip_tail
        data = data.with_columns(
            [
                pl.col(x).clip(pl.col(x).quantile(q).over(DAY), pl.col(x).quantile(1 - q).over(DAY))
                for x in names
            ]
        )
    if size or industry:
        groups = [DAY, "sector"] if industry else [DAY]
        data = data.filter(pl.len().over(groups) >= 3)
        data = data.with_columns(
            [(pl.col(x) - pl.col(x).mean().over(groups)).alias(x) for x in names]
        )
        if size:
            # Remove group means first (Frisch-Waugh-Lovell), then regress residuals.
            cap = pl.col("total_mv").log()
            data = data.with_columns((cap - cap.mean().over(groups)).alias("__size"))
            rx = pl.col("__size")
            ss = (rx * rx).sum().over(DAY)
            data = (
                data.filter(ss > 1e-12)
                .with_columns(
                    [
                        (pl.col(n) - rx * (rx * pl.col(n)).sum().over(DAY) / ss).alias(n)
                        for n in names
                    ]
                )
                .drop("__size")
            )
    if spec.orthogonal and len(names) > 1:
        # Ordered Gram-Schmidt on demeaned features. Reject an unidentified projection.
        data = data.with_columns([(pl.col(n) - pl.col(n).mean().over(DAY)).alias(n) for n in names])
        for i, n in enumerate(names):
            x = pl.col(n)
            ss = (x * x).sum().over(DAY)
            data = data.filter(ss > 1e-18)
            if i + 1 < len(names):
                data = data.with_columns(
                    [
                        (pl.col(m) - x * (x * pl.col(m)).sum().over(DAY) / ss).alias(m)
                        for m in names[i + 1 :]
                    ]
                )
    return data


def weights(history, mode, base):
    """Scores use L1-normalized coefficients, never broker position sizes."""
    mean = history.mean(axis=0)
    if mode == "rolling_ir":
        sd = history.std(axis=0, ddof=1)
        raw = np.divide(mean, sd, out=np.zeros_like(mean), where=sd > 1e-10)
    elif mode == "optimal":
        cov = np.atleast_2d(np.cov(history, rowvar=False))
        diagonal = max(float(np.trace(cov) / len(base)), 1e-6)
        raw = np.linalg.solve(0.75 * cov + 0.25 * diagonal * np.eye(len(base)), mean)
    else:
        raw = mean
    raw *= np.abs(base)
    total = float(np.abs(raw).sum())
    if not np.isfinite(raw).all() or total < 1e-12:
        return None
    return raw / total


def matured(data, labels):
    # Re-rank features after excluding symbols lacking an observable future return.
    pairs = data.select(DAY, "exit", "forward", *labels).filter(
        pl.col("forward").is_finite() & pl.col("exit").is_not_null()
    )
    if pairs.is_empty():
        return []
    frame = (
        pairs.group_by([DAY, "exit"])
        .agg(
            pl.len().alias("n"),
            *[pl.corr(name, "forward", method="spearman").round(12).alias(name) for name in labels],
        )
        .filter((pl.col("n") >= 3) & pl.all_horizontal([pl.col(x).is_finite() for x in labels]))
    )
    return frame.sort("exit", DAY).select(DAY, "exit", *labels).rows()


def merge(data, factors, names, spec):
    base = np.asarray([f.weight for f in factors], dtype=float)
    if spec.combine == "equal":
        base = np.sign(base)
    base = base / np.abs(base).sum()
    if spec.combine not in DYNAMIC:
        return data.with_columns(
            sum(pl.col(k) * float(w) for k, w in zip(names, base, strict=True)).alias("score")
        ), None
    labels = [f.label for f in factors]
    active = [i for i, v in enumerate(base) if v != 0]
    obs = matured(data, [labels[i] for i in active])
    stages = []
    ptr = 0
    coeffs = []
    all_days = sorted(data[DAY].unique().to_list())
    for day in all_days:
        while ptr < len(obs) and obs[ptr][1] <= day:
            ptr += 1
        visible = obs[max(0, ptr - spec.ic_window) : ptr]
        w = None
        if len(visible) >= spec.ic_min:
            sample = np.array([r[2:] for r in visible], dtype=float)
            w = weights(sample, spec.combine, base[active])
        current = base.copy()
        if w is not None:
            current[active] = w
        # Quantize for stable ordering across BLAS backends, including exact ties.
        current = np.round(current, 12)
        coeffs.append([day, *current.tolist()])
        stages.append(
            {
                "date": str(day),
                "n": len(visible),
                "fallback": w is None,
                "from": str(visible[0][0]) if visible else None,
                "last": str(visible[-1][0]) if visible else None,
                "last_exit": str(visible[-1][1]) if visible else None,
                "weights": dict(zip(labels, current.tolist(), strict=True)),
            }
        )
    cols = ["__w" + str(i) for i in range(len(names))]
    frame = pl.DataFrame(coeffs, orient="row", schema=[DAY, *cols])
    scored = (
        data.join(frame, on=DAY, how="left", validate="m:1", maintain_order="left")
        .with_columns(
            sum(pl.col(k) * pl.col(v) for k, v in zip(names, cols, strict=True)).alias("score")
        )
        .drop(cols)
    )
    return scored, {
        "method": spec.combine,
        "days": stages,
        "window": spec.ic_window,
        "min": spec.ic_min,
        "note": "收盘后仅使用到期标签，动态方法以手工权重的绝对值为先验强度。历史不足或系数退化时用原始手工权重。",
    }
