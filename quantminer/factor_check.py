"""Validate trusted, local Python definitions before activating them in the API."""

import argparse
import json
from datetime import date, timedelta
import numpy as np
import polars as pl
from polars.testing import assert_series_equal
from quantminer.factors import REGISTRY, FIELDS, ERRORS
from quantminer.materialize import source_version


def example(length=590):
    rng = np.random.default_rng(17)
    rows = {}
    for i, key in enumerate(sorted(FIELDS)):
        a = rng.lognormal(mean=2.0, sigma=0.2, size=length)
        rows[key] = [None if j % 109 == 0 else float(x) for j, x in enumerate(a)]
    rows["symbol"] = ["SIM01.SH"] * length
    rows["trade_date"] = [date(2019, 1, 1) + timedelta(days=j) for j in range(length)]
    return pl.DataFrame(rows)


def verify(fn, window=20):
    expr = fn.compute(window, **{key: p.default for key, p in fn.parameters.items()})
    if not isinstance(expr, pl.Expr) or not set(expr.meta.root_names()) <= set(fn.inputs):
        raise ValueError(fn.title + " 未准确声明输入字段")
    check_prefix(expr, fn.title)


def check_prefix(expr, title, *, warmup=0):
    """Probe the exact expression, not just the defaults used for activation."""
    base = example(590 + warmup)
    expr = expr.over("symbol").cast(pl.Float64).alias("value")
    values = base.select(expr)["value"]
    if warmup and values.is_finite().sum() < 5:
        # Sparse examples can null out every observation of a long rolling factor.
        base = base.with_columns([pl.col(k).fill_null(1.0) for k in FIELDS])
        values = base.select(expr)["value"]
    if values.len() != base.height or (not warmup and values.is_finite().sum() < 5):
        raise ValueError(title + " 没有足够的有效值")
    for offset in (311, 491, 559):
        size = offset + warmup
        part = base.head(size).select(expr)["value"]
        try:
            assert_series_equal(part, values.head(size), abs_tol=1e-10, rel_tol=1e-10)
        except AssertionError as exc:
            raise ValueError(title + " 追加未来行后改变了此前的值，请检查是否引用未来数据") from exc


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--name")
    opts = parser.parse_args()
    if ERRORS:
        raise ValueError(str(ERRORS))
    names = [opts.name] if opts.name else sorted(REGISTRY)
    for name in names:
        for n in (5, 20, 60):
            verify(REGISTRY[name], n)
    print(
        json.dumps(
            {
                "code": source_version(),
                "names": names,
                "windows": [5, 20, 60],
                "prefix_lengths": [311, 491, 559],
            }
        )
    )


if __name__ == "__main__":
    main()
