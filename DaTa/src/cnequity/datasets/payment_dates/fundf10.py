# QuantMiner public edition: modified from CNEquity 0.29.0. See DaTa/NOTICE.
"""Listed-fund fallback. F10's five-column table is distinct from the off-exchange schedule."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from html.parser import HTMLParser

import httpx

from cnequity.domain.symbols import is_etf_symbol, parse_symbol
from cnequity.sources.raw_capture import configured_archive
from cnequity.storage.raw_archive import verify_raw_archive
from equitylake_core.http_policy import record_http_response
from equitylake_core.rate_limit import source_request

_HEADER = ["年份", "权益登记日", "除息日", "每10份分红", "分红发放日"]
_CASH = re.compile(r"每10份派现金([0-9]+(?:\.[0-9]+)?)元")


class _Distributions(HTMLParser):
    """Ignore executable content, links, per-unit charts and unrelated tables."""

    def __init__(self):
        super().__init__()
        self.title = ""
        self.tables = []
        self.field = ""
        self.line = []
        self.table = []
        self.depth = 0
        self.buffer = []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.depth += 1
            if self.depth == 1:
                self.table = []
        elif tag == "tr" and self.depth == 1:
            self.line = []
        elif tag == "title" or (tag in {"td", "th"} and self.depth == 1):
            self.field = tag
            self.buffer = []

    def handle_data(self, data):
        if self.field:
            self.buffer.append(data)

    def handle_endtag(self, tag):
        if self.field and tag == self.field:
            content = "".join(self.buffer).strip()
            if tag == "title":
                self.title = content
            else:
                self.line.append(content)
            self.field = ""
        elif tag == "tr" and self.depth == 1 and self.line:
            self.table.append(self.line)
        elif tag == "table" and self.depth:
            self.depth -= 1
            if not self.depth and self.table and self.table[0] == _HEADER:
                self.tables.append(self.table[1:])


def fund_url(symbol: str) -> str:
    item = parse_symbol(symbol)
    if (
        item.exchange not in {"SH", "SZ"}
        or not re.fullmatch(r"[0-9]{6}", item.code)
        or not is_etf_symbol(item.code, item.exchange)
    ):
        raise ValueError("Expected a listed Shanghai/Shenzhen fund")
    return f"https://fundf10.eastmoney.com/fhsp_{item.code}.html"


def distributions(raw: bytes, symbol: str) -> list[dict]:
    """A same-day record/ex pair can describe OTC units. Never shift it to a later key."""
    code = parse_symbol(symbol).code
    fund_url(symbol)
    page = _Distributions()
    page.feed(raw.decode("utf-8"))
    page.close()
    if not re.search(rf"[（(]{code}[)）]基金分红送配", page.title) or len(page.tables) != 1:
        raise ValueError(f"Unrecognised fund distribution page for {symbol}")
    rows = []
    for record in page.tables[0]:
        if len(record) != 5:
            continue
        year, registered, ex, gross, payment = record
        amount = _CASH.fullmatch(gross)
        if not amount:
            continue
        try:
            reg, day, paid = (date.fromisoformat(s) for s in (registered, ex, payment))
        except ValueError:
            continue
        cash = Decimal(amount.group(1)) / 10
        if year == f"{day.year}年" and reg < day <= paid and cash > 0:
            rows.append(
                dict(
                    code=code,
                    ex_date=day,
                    record_date=reg,
                    payment_date=paid,
                    cash_dividend=float(cash),
                )
            )
    return rows


def capture_fund(client: httpx.Client, config, symbol: str, run_id: str) -> None:
    """Persist an original HTML response; a JSON data-center receipt would misstate it."""
    url = fund_url(symbol)
    scope = f"cash:fundf10:{symbol}"
    store = configured_archive(config, "corporate_actions", run_id=run_id, request_scope=scope)
    if store is None:
        raise ValueError("Raw corporate action capture must be enabled")
    with source_request(config, "eastmoney"):
        response = client.get(url, follow_redirects=False)
        record_http_response(config, "eastmoney", response, expected_json=False)
    response.raise_for_status()
    content_type = response.headers.get("content-type", "")
    if (
        response.status_code != 200
        or str(response.url) != url
        or not content_type.lower().startswith("text/html")
        or not 0 < len(response.content) < 2_000_000
    ):
        raise ValueError(f"Unexpected distribution response for {symbol}")
    distributions(response.content, symbol)
    store.archive(
        "corporate_actions",
        response.content,
        source="eastmoney",
        request_params={"symbol": symbol, "table": "fundf10.fhsp"},
        run_id=run_id,
        url=url,
        response_status=200,
        payload_format="bytes",
        http_metadata={
            "wire_exact": True,
            "content_type": content_type,
            "response_envelope": "html",
        },
        observation_id=f"{run_id}:fundf10:{symbol}",
        request_scope=scope,
    )
    verify_raw_archive(config, "corporate_actions", run_id, source="eastmoney", request_scope=scope)
