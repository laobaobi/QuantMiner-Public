# QuantMiner public edition: modified from CNEquity 0.29.0. See DaTa/NOTICE.
"""Official ETF observations. Shares in units. SZSE NAV date is undisclosed."""

import json
from datetime import date
from decimal import Decimal

from cnequity.datasets.etf_profiles.exchange import SZSE_FUNDS_REFERER, SZSE_URL, _workbook_records
from cnequity.domain.schemas import frame_from_rows
from cnequity.sources.exchange import get


def number(raw, multiplier=1):
    if raw is None or str(raw).strip() in {"", "-", "--", "—"}:
        return None
    value = Decimal(str(raw).replace(",", "")) * multiplier
    if not value.is_finite() or value < 0:
        raise ValueError("Invalid fund metric")
    return value


def shanghai(raw, day):
    report = json.loads(raw)
    rows = report["result"]
    if not rows or len(rows) != int(report["pageHelp"]["total"]):
        raise ValueError("Missing or incomplete Shanghai disclosure")
    for item in rows:
        if date.fromisoformat(item["STAT_DATE"]) != day:
            raise ValueError("Shanghai disclosure date mismatch")
        yield (item["SEC_CODE"] + ".SH", day, number(item["TOT_VOL"], 10000), None, "sse")


def shenzhen(records):
    for item in records:
        if item["基金类别"] == "ETF":
            yield (
                item["基金代码"] + ".SZ",
                None,
                number(item["当前规模(份)"]),
                number(item["净值"]),
                "szse",
            )


def fetch_metrics(config, observed, previous):
    wire = []
    rows = []
    for name, suffix in [("etfvolumn", ""), ("tcuvolumn", "JYXJJ_")]:
        url = "https://query.sse.com.cn/commonQuery.do"
        params = {
            "sqlId": f"COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_{suffix}SEARCH_L",
            "isPagination": "true",
            "pageHelp.pageSize": "2000",
            "pageHelp.pageNo": "1",
            "STAT_DATE": str(previous),
        }
        payload = get(
            config,
            url,
            params=params,
            referer=f"https://www.sse.com.cn/market/funddata/volumn/{name}/",
        )
        rows.extend(shanghai(payload, previous))
        wire.append((url, payload, params, "json"))
    params = {"SHOWTYPE": "xlsx", "CATALOGID": "1000_lf", "TABKEY": "tab1"}
    payload = get(config, SZSE_URL, params=params, referer=SZSE_FUNDS_REFERER)
    sz = list(shenzhen(_workbook_records(payload)))
    if not sz:
        raise ValueError("Missing Shenzhen ETF directory")
    wire.append((SZSE_URL, payload, params, "xlsx"))
    rows.extend(sz)
    return build_frame(rows, observed), wire


def build_frame(rows, observed):
    records = []
    seen = set()
    for symbol, day, shares, nav, venue in rows:
        code, exchange = symbol.split(".")
        if (
            len(code) != 6
            or not code.isdigit()
            or symbol in seen
            or shares is None
            or (exchange, venue) not in {("SH", "sse"), ("SZ", "szse")}
        ):
            raise ValueError("Invalid or duplicate ETF record")
        seen.add(symbol)
        records.append(
            {
                "symbol": symbol,
                "exchange": exchange,
                "as_of_date": observed,
                "shares_date": day,
                "shares": float(shares),
                "nav": float(nav) if nav is not None else None,
                "nav_date": None,
            }
        )
    if not records:
        raise ValueError("Empty snapshot")
    return frame_from_rows(records, "fund_metrics")
