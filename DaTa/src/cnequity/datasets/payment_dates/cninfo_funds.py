# QuantMiner public edition: modified from CNEquity 0.29.0. See DaTa/NOTICE.
"""Source-backed cash dates for exchange-traded funds in CNINFO notices.

Fund distributions have their own announcement directory and payment schedule.
Stock corporate-action endpoints and the A-share ex-date rule cannot establish
when a fund's cash becomes available.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
from datetime import date, timedelta

import httpx
import polars as pl

from cnequity._lazy import lazy_attribute
from cnequity.datasets.announcement_index.cninfo_query import post_with_retry
from cnequity.datasets.payment_dates.cninfo import _get, _source_date
from cnequity.storage.raw_archive import (
    RawPayloadArchive,
    StageWrite,
    begin_capture,
    verify_raw_archive,
)

PdfReader = lazy_attribute("pypdf", "PdfReader")

_DIRECTORY = "https://www.cninfo.com.cn/new/data/fund_stock.json"
_QUERY = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
_PDF_ROOT = "https://static.cninfo.com.cn/"
_DATE = r"(20\d{2})年(\d{1,2})月(\d{1,2})日"
_TITLES = ("分红公告", "收益分配公告", "利润分配公告")
FUND_KEYWORDS = ("分红", "收益分配", "利润分配")
FULL_SEARCH_SCOPE = "cninfo-fund-distributions"
_EXPANDED_TITLES = (
    _TITLES + tuple(word + "的公告" for word in FUND_KEYWORDS) + ("实施基金份额拆分、收益分配",)
)


def _exchange_date(text: str, label: str, listed_class: str | None = None) -> date | None:
    """Only an unqualified common date or the explicit listed schedule can be used."""
    prefix = re.compile(r"\((场内|场外)\)" + _DATE)
    suffix = re.compile(_DATE + r"(?:\(([^()]{1,45}(?:\(LOF\)[A-Z])?)\))?")
    schedules = set()
    for header in re.finditer(re.escape(label) + r"[：:]?", text):
        pos = header.end()
        token = prefix if prefix.match(text, pos) else suffix
        entries = []
        while match := token.match(text, pos):
            if token is prefix:
                venue, *parts = match.groups()
            else:
                *parts, venue = match.groups()
            try:
                entries.append((date(*(int(part) for part in parts)), venue))
            except ValueError:
                return None
            pos = match.end()
            if text[pos : pos + 1] in ("、", "；", ";", "，", ",", "/"):
                pos += 1
        if not entries:
            continue
        if len(entries) == 1 and entries[0][1] == "场外" and text.startswith(label, pos):
            # A vertical table may repeat 除息日 before each of its two venues.
            if prefix.match(text, pos + len(label)):
                continue
        # Some schedules use a venue in the label itself, even in a note
        # repeating an otherwise unambiguous table. OTC-only is not common.
        label_venue = text[max(0, header.start() - 2) : header.start()]
        if label_venue in {"场内", "场外"}:
            if len(entries) != 1 or entries[0][1] not in (None, label_venue):
                return None
            if label_venue == "场外":
                continue
            entries = [(entries[0][0], label_venue)]
        if text.startswith("(", pos):
            return None
        if len(entries) == 1 and entries[0][1] is None:
            schedules.add(entries[0][0])
            continue
        selected = [
            d for d, tag in entries if tag == "场内" or (listed_class and tag == listed_class)
        ]
        if len(selected) != 1 or any(tag is None for _, tag in entries):
            return None
        schedules.add(selected[0])
    return next(iter(schedules)) if len(schedules) == 1 else None


def _qualified_ex_dates(text: str) -> str:
    """Keep two unlabelled dates only if an explicit note identifies both venues."""
    group = re.compile(r"除息日[：:]?" + _DATE + _DATE + r"(?=现金红利发放日)")
    table = list(group.finditer(text))
    if len(table) != 1:
        return text
    match = table[0]
    numbers = tuple(map(int, match.groups()))
    try:
        a, b = date(*numbers[:3]), date(*numbers[3:])
    except ValueError:
        return text
    if a.year != b.year or a == b:
        return text

    def stamp(day: date) -> str:
        return rf"(?:{day.month}|{day.month:02})月(?:{day.day}|{day.day:02})日"

    def confirmed(on: date, off: date) -> bool:
        pair = (
            rf"{off.year}年{stamp(off)}为场外除息日[，,](?:{on.year}年)?"
            rf"{stamp(on)}为场内除息日"
        )
        ordered = (
            rf"场内除息日为{on.year}年{stamp(on)}[，,]"
            rf"场外除息日为{off.year}年{stamp(off)}"
        )
        return bool(re.search(pair + "|" + ordered, text))

    choose_a, choose_b = confirmed(a, b), confirmed(b, a)
    if choose_a == choose_b:
        return text
    if text.count("场内除息日") != 1 or text.count("场外除息日") != 1:
        return text
    on = a if choose_a else b
    labelled = f"除息日{on.year}年{on.month}月{on.day}日(场内)"
    return text[: match.start()] + labelled + text[match.end() :]


def _class_title(text: str, code: str) -> str | None:
    """Use an explicit two-class name only if the name and code rows align."""
    names = re.findall(
        r"下属分级基金的基金简称([^()0-9]{1,30}(?:\(LOF\))?)([A-Z])\1([A-Z])"
        r"下属分级基金的交易代码(\d{6})(\d{6})(?!\d)",
        text,
    )
    if len(names) != 1:
        return None
    title, a, b, first, second = names[0]
    if first == second or a == b or code not in {first, second}:
        return None
    return title + (a if code == first else b)


_CLASSES = r"(?:下属(?:分级基金|分类基金|各类基金|基金份额(?:类别)?|基金)|各(?:基金)?份额类别)"
_CLASS_CODES = re.compile(
    _CLASSES + r"的(?:交易|基金)代码\s*[：:]?\s*(\d{6}(?:\s+\d{6}){1,3})(?!\d|\s+\d{6})"
)
_PER_TEN = re.compile(
    r"本次(?:" + _CLASSES + r"(?:的?基金)?|基金)?分红方案\s*\(\s*单位\s*[：:]?\s*"
    r"(?:人民币\s*)?元\s*/\s*10\s*份基金份额\s*\)\s*[：:]?\s*"
)
_VALUE = re.compile(r"(?:--|[-—]|\d+(?:\.\d+)?)(?=\s|$|[\u4e00-\u9fff])")


def _notice_cash(text: str, code: str, multiple: bool) -> float | None:
    """Normalize only Chinese header fragments. Numeric boundaries carry column identity."""
    flat = " ".join(text.replace("（", "(").replace("）", ")").split())
    flat = re.sub(r"(?<=[\u4e00-\u9fff]) (?=[\u4e00-\u9fff])", "", flat)
    # An isolated section number can look exactly like another amount.
    flat = re.sub(r"\s+2\s+与分红相关的其他信息", " 与分红相关的其他信息", flat)
    flat = re.sub(r"(?<=\d)．(?=\d)", ".", flat)
    headers = _CLASS_CODES.findall(flat)
    if multiple or headers:
        if len(headers) != 1:
            return None
        codes = headers[0].split()
        if len(set(codes)) != len(codes) or code not in codes:
            return None
    else:
        codes = [code]
    amounts = []
    for header in _PER_TEN.finditer(flat):
        rest = flat[header.end() :]
        values = []
        while value := _VALUE.match(rest):
            values.append(value[0])
            rest = rest[value.end() :].lstrip()
        if values in (["-"], ["—"]) and len(codes) > 1:
            continue  # empty summary above the actual class table
        if len(values) != len(codes):
            return None
        chosen = values[codes.index(code)]
        if chosen in {"-", "--", "—"}:
            return None
        amounts.append(float(chosen) / 10)
    return amounts[0] if len(amounts) == 1 and amounts[0] > 0 else None


_DISPATCH_DEFINITION = re.compile(
    r"非投资者实际收到现金红利|"
    r"现金红利发放日[”\"']?(?:是指|指)[^。；]{0,38}(?:划出|划往|划至)|"
    r"现金红利发放日(?:自(?:本)?基金托管[账帐]户划出|划往(?:投资者)?所在的?销售机构)"
)
_DEBIT = re.compile(
    r"红利(?:款)?(?:将)?于" + _DATE + r"(?:\(现金红利发放日\))?自(?:本)?基金托管[账帐]户划出"
)
_BROKER_ONLY = re.compile(r"划付给(?:被?指定(?:交易)?的?)?(?:结算参与机构|证券公司)")


def _uncertain_credit(text: str) -> bool:
    """A clearing member can receive money without a dated credit to the investor."""
    if not _BROKER_ONLY.search(text):
        return False
    return bool(re.search(r"投资者具体收到现金红利的时间|实际到账时间", text)) and not re.search(
        r"投资者可在(?:现金)?红利发放日领取现金红利", text
    )


def _holder_payment(text: str, table: date, transfer_only: bool) -> date | None:
    """Never turn a transfer out of custody into spendable cash by itself."""
    if "为场外现金红利发放日" in text:
        return None
    label = r"场内(?:基金份额|份额)?现金红利发放日为"
    direct = (
        r"场内基金份额派发的现金红利于" + _DATE + r"通过基金份额持有人托管证券商直接划入其资金账户"
    )
    try:
        credits = {date(*map(int, d)) for d in re.findall(direct, text)}
        debits = {date(*map(int, d)) for d in _DEBIT.findall(text)}
        announcements = {date(*map(int, d)) for d in re.findall(label + _DATE, text)}
    except ValueError:
        return None
    if re.search(label, text) and announcements != {table}:
        return None
    if credits:
        if len(credits) != 1:
            return None
        posted = next(iter(credits))
        if posted != table and not (posted > table and debits == {table} and not announcements):
            return None
        return posted
    if (
        transfer_only
        or any(day >= table for day in debits)
        or _DISPATCH_DEFINITION.search(text)
        or _uncertain_credit(text)
    ):
        return None
    return table


def parse_fund_payment_text(
    text: str, *, expected_code: str | None = None, review: dict[date, str] | None = None
) -> dict | None:
    """Accept an explicit listed-class gross amount and settlement schedule."""
    compact = re.sub(r"\s+", "", text).replace("（", "(").replace("）", ")")
    codes = set(re.findall(r"基金主代码[：:]?(\d{6})", compact))
    if len(codes) != 1:
        return None
    main = next(iter(codes))
    code = expected_code or main
    compact = re.sub(r"(20\d\d)-(\d\d)-(\d\d)", r"\1年\2月\3日", compact)
    # A dispatch to a custodian or sales institution is not evidence of
    # availability to the holder. Only an explicit credit can lift this hold.
    transfer = re.compile(
        r"现金红利发放日\(“现金红利发放日”是指(?:现金红利划出托管户|"
        r"选择现金红利方式的投资者的现金红利款划往所在销售机构账户)的日期。?\)"
    )
    compact, transfer_count = transfer.subn("现金红利发放日", compact)
    for venue in ("场内", "场外"):
        for field in ("除息日", "现金红利发放日"):
            compact = compact.replace(f"({venue}{field})", f"({venue})")
    if code != main:
        # The query must identify this listed child class. Its own column,
        # main fund code and explicit exchange calendar must occur together.
        rows = re.findall(_CLASSES + r"的(?:交易|基金)代码[：:]?((?:\d{6}){2,4})(?!\d)", compact)
        if len(rows) != 1 or not {code, main}.issubset(re.findall(r"\d{6}", rows[0])):
            return None
        if not re.search(r"除息日[：:]?(?:\(场内\)|" + _DATE + r"\(场内\))", compact):
            return None
    listed_match = re.search(r"场内简称\s+([^\s]+)", text)
    listed_class = (
        listed_match.group(1) if listed_match and main == code else _class_title(compact, code)
    )
    # Singular templates can use 下属分级基金 as a boilerplate metric
    # caption. Only neutral captions with no class identifier are exempt.
    captions = re.sub(
        r"下属分级基金(?=应分配金额|可供分配利润|的相关指标|份额净值|分红方案)",
        "",
        compact,
    )
    captions = captions.replace("截止基准日下属基金份额的相关指标", "截止基准日相关指标")
    multiple = bool(re.search(_CLASSES + r"|[A-Z](?:类|份额)|各类份额|份额类别", captions))
    cash = _notice_cash(text, code, multiple)
    if cash is None:
        return None
    record_date = _exchange_date(compact, "权益登记日", listed_class)
    compact = _qualified_ex_dates(compact)
    ex_date = _exchange_date(compact, "除息日", listed_class)
    if ex_date is None and "除息日" not in compact:
        # Certain cash-only fund tables use 除权日. Require explicit 场内.
        if re.search(r"除权日[：:]?" + _DATE + r"\(场内\)", compact):
            ex_date = _exchange_date(compact, "除权日", listed_class)
    payment_date = _exchange_date(compact, "现金红利发放日", listed_class)
    if (
        review is not None
        and ex_date is not None
        and payment_date is not None
        and ex_date <= payment_date
        and record_date in (None, ex_date)
        and re.search(r"自(?:本)?基金托管[账帐]户划出", compact)
    ):
        # An ambiguous split registration or a same-day register can block
        # a vendor-only payment, never establish a listed credit.
        review[ex_date] = "custodian_dispatch_only"
    if (
        record_date is None
        or ex_date is None
        or payment_date is None
        or not record_date < ex_date <= payment_date
    ):
        return None
    payment_date = _holder_payment(compact, payment_date, bool(transfer_count))
    if payment_date is None:
        if review is not None:
            review[ex_date] = (
                "custodian_dispatch_only"
                if transfer_count
                or _DISPATCH_DEFINITION.search(compact)
                or re.search(r"自(?:本)?基金托管[账帐]户划出", compact)
                else "holder_date_requires_review"
            )
        return None
    return {
        "code": code,
        "cash_dividend": cash,
        "record_date": record_date,
        "ex_date": ex_date,
        "payment_date": payment_date,
    }


_FEE_CODES = re.compile(
    r"下属分级基金的交易代码\s*前端\s*后端\s*(?P<other>\d{6})\s+"
    r"(?P<front>\d{6})\s+(?P<back>\d{6})(?!\d|\s+\d{6})"
)


def _fee_table_fact(
    text: str,
    layout: str,
    *,
    expected_code: str | None = None,
    review: dict[date, str] | None = None,
) -> dict | None:
    """A front/back subscription pair can occupy one share-class column.

    Plain PDF text sometimes moves the other class before both codes. Require
    the two adjacent rows and their horizontal alignment in the actual table.
    """
    pairs = list(_FEE_CODES.finditer(text))
    if len(pairs) != 1:
        return None
    pair = pairs[0]
    front, back, other = (pair[k] for k in ("front", "back", "other"))
    if len({front, back, other}) != 3:
        return None
    lines = layout.splitlines()
    headers = [
        i
        for i, line in enumerate(lines)
        if re.fullmatch(r"\s*下属分级基金的交易代码\s+前端\s+后端\s+" + other + r"\s*", line)
    ]
    if len(headers) != 1 or headers[0] + 1 >= len(lines):
        return None
    top, bottom = lines[headers[0] : headers[0] + 2]
    if not re.fullmatch(r"\s*" + front + r"\s+" + back + r"\s*", bottom):
        return None
    if any(
        abs(top.index(label) - bottom.index(code)) > 2
        for label, code in (("前端", front), ("后端", back))
    ):
        return None
    normalized = _FEE_CODES.sub(f"下属分级基金的交易代码 {front} {other}", text)
    if expected_code is not None and expected_code != front:
        return None
    main_codes = set(re.findall(r"基金主代码[：:]?(\d{6})", re.sub(r"\s+", "", normalized)))
    if main_codes != {front}:
        return None
    result = parse_fund_payment_text(normalized, review=review)
    return result if result and result["code"] == front else None


def _paired_otc_date(text: str, fact: dict) -> date | None:
    """Require both labelled schedules and a separate account-transfer note in the same PDF."""
    table = re.sub(r"\s+", "", text).replace("（", "(").replace("）", ")")
    if table.count("现金红利发放日") != 1 or table.count("自基金托管账户划出") != 1:
        return None
    split = re.search(
        r"权益登记日"
        + _DATE
        + r"\(场内\)"
        + _DATE
        + r"\(场外\)"
        + r"除息日"
        + _DATE
        + r"现金红利发放日"
        + _DATE
        + r"\(场内\)"
        + _DATE
        + r"\(场外\)分红对象",
        table,
    )
    transfer = re.search(
        r"向场内、场外基金份额派发的现金红利于"
        + _DATE
        + r"自基金托管账户划出，其中场内部分由中国证券登记结算有限责任公司上海分公司"
        + r"收到相应款项后，在"
        + _DATE
        + r"闭市后通过资金结算系统将现金红利款划付给指定的证券公司，"
        + r"投资者可在(?:红利发放日|"
        + _DATE
        + r")领取现金红利。",
        table,
    )
    if (
        not split
        or not transfer
        or split.end() > transfer.start()
        or table.count("领取现金红利") != 1
    ):
        return None

    def days(match):
        parts = match.groups()
        for i in range(0, len(parts), 3):
            if parts[i]:
                yield date(*map(int, parts[i : i + 3]))

    try:
        listed_reg, otc_reg, ex, listed, otc = days(split)
        debit, broker, *credit = days(transfer)
    except ValueError:
        return None
    if (
        listed_reg == fact["record_date"] < ex == fact["ex_date"] == otc_reg
        and ex < otc == debit < broker < listed == fact["payment_date"]
        and (not credit or credit == [listed])
    ):
        return otc
    return None


def parse_fund_payment_pdf(
    payload: bytes,
    *,
    expected_code: str | None = None,
    review: dict[date, str] | None = None,
    include_venues: bool = False,
) -> dict | None:
    if not payload.startswith(b"%PDF"):
        return None
    pages = PdfReader(io.BytesIO(payload)).pages
    text = "\n".join(page.extract_text() or "" for page in pages)
    if not _FEE_CODES.search(text):
        fact = parse_fund_payment_text(text, expected_code=expected_code, review=review)
        if fact and include_venues and (otc := _paired_otc_date(text, fact)):
            fact["off_exchange_payment_date"] = otc
        return fact
    layout = "\n".join(
        page.extract_text(extraction_mode="layout", layout_mode_space_vertically=False) or ""
        for page in pages
    )
    return _fee_table_fact(text, layout, expected_code=expected_code, review=review)


def _query_notices(
    client, config, code: str, org_id: str, year: int, on_response, *, keyword: str = "分红"
):
    rows = []
    page = 1
    while True:
        body = {
            "pageNum": page,
            "pageSize": 30,
            "column": "fund",
            "tabName": "fulltext",
            "plate": "",
            "stock": f"{code},{org_id}",
            "searchkey": keyword,
            "secid": "",
            "category": "",
            "trade": "",
            "seDate": f"{max(year - 1, 2016)}-11-01~{year}-12-31"
            if year > 2016
            else "2016-01-01~2016-12-31",
        }
        parsed = post_with_retry(
            client,
            _QUERY,
            data=body,
            config=config,
            on_response=lambda response, data, attempt, _body=body: on_response(
                response, data, attempt, _body
            ),
        )
        rows.extend(parsed.get("announcements") or [])
        total = int(parsed.get("totalpages") or parsed.get("totalPages") or 1)
        if page >= total:
            return rows
        if page >= 20:
            raise ValueError(f"CNINFO fund notice query exceeded 20 pages for {code}/{year}")
        page += 1


def repair_fund_payment_notices(
    config,
    run_id: str,
    existing: pl.DataFrame,
    *,
    stage: StageWrite,
    metrics=None,
    full_search: bool = False,
):
    """Archive original responses and stage only unique exact issuer facts."""
    if existing.is_empty() or not config.sources.get("cninfo", False):
        return [], []
    client = httpx.Client(timeout=30.0, headers={"User-Agent": "Mozilla/5.0"})
    done, diagnostics = [], []
    try:
        directory_response = _get(client, _DIRECTORY, config=config)
        if metrics is not None:
            metrics["network_requests"] = metrics.get("network_requests", 0) + 1
            metrics["cninfo_fund_network_responses"] = (
                metrics.get("cninfo_fund_network_responses", 0) + 1
            )
        directory = {
            str(row.get("code") or ""): str(row.get("orgId") or "")
            for row in json.loads(directory_response.content).get("stockList") or []
        }
        for symbol, group in existing.group_by("symbol", maintain_order=True):
            symbol = symbol[0] if isinstance(symbol, tuple) else symbol
            code = symbol.split(".", 1)[0]
            org_id = directory.get(code)
            if not org_id:
                diagnostics.extend(
                    {
                        "symbol": symbol,
                        "ex_date": str(row["ex_date"]),
                        "reason": "fund_directory_identity_missing",
                    }
                    for row in group.to_dicts()
                )
                continue
            for year, year_group in group.group_by(
                pl.col("ex_date").dt.year(), maintain_order=True
            ):
                year = int(year[0] if isinstance(year, tuple) else year)
                prefix = FULL_SEARCH_SCOPE if full_search else "cninfo-fund-payment"
                scope = f"{prefix}:{symbol}:{year}"
                nonce = begin_capture(
                    config, "corporate_actions", run_id, source="cninfo", request_scope=scope
                )
                archive = RawPayloadArchive(
                    config.meta_root,
                    enabled=True,
                    datasets=["corporate_actions"],
                    compression=config.raw_archive_compression,
                    max_payload_bytes=config.raw_archive_max_payload_bytes,
                    capture_owner=config,
                    capture_run_id=run_id,
                    capture_source="cninfo",
                    capture_scope=scope,
                    capture_nonce=nonce,
                )
                records = []

                def archive_query(
                    response,
                    parsed,
                    attempt,
                    body,
                    *,
                    _records=records,
                    _archive=archive,
                    _scope=scope,
                ):
                    if metrics is not None:
                        metrics["network_requests"] = metrics.get("network_requests", 0) + 1
                        metrics["cninfo_fund_network_responses"] = (
                            metrics.get("cninfo_fund_network_responses", 0) + 1
                        )
                    _records.append(
                        _archive.archive(
                            "corporate_actions",
                            response.content,
                            source="cninfo",
                            request_params=body,
                            run_id=run_id,
                            url=_QUERY,
                            payload_format="json" if parsed is not None else "bytes",
                            http_metadata={"wire_exact": True, "attempt": attempt},
                            observation_id=f"{run_id}:{_scope}:query:{body['searchkey']}:{body['pageNum']}:{attempt}"
                            if full_search
                            else f"{run_id}:{_scope}:query:{body['pageNum']}:{attempt}",
                            request_scope=_scope,
                        )
                    )

                # A scoped issuer backfill can search all three titles without
                # adding requests to ordinary daily or legacy repair runs.
                if full_search:
                    announcements = [
                        a
                        for term in FUND_KEYWORDS
                        for a in _query_notices(
                            client, config, code, org_id, year, archive_query, keyword=term
                        )
                    ]
                else:
                    announcements = _query_notices(
                        client, config, code, org_id, year, archive_query
                    )
                titles = _EXPANDED_TITLES if full_search else _TITLES
                candidates = {
                    str(item.get("announcementId")): item
                    for item in announcements
                    if str(item.get("secCode") or "") == code
                    and any(title in str(item.get("announcementTitle") or "") for title in titles)
                    and not any(
                        word in str(item.get("announcementTitle") or "")
                        for word in ("更正", "补充")
                    )
                    and item.get("announcementId")
                }
                rows = []
                facts_by_id = {}
                for old in year_group.to_dicts():
                    accepted = []
                    for notice_id, item in candidates.items():
                        published = _source_date(item)
                        if (
                            published is None
                            or not old["ex_date"] - timedelta(days=75)
                            <= published
                            <= old["ex_date"]
                        ):
                            continue
                        path = str(item.get("adjunctUrl") or "").lstrip("/")
                        if not path:
                            continue
                        if notice_id not in facts_by_id:
                            url = _PDF_ROOT + path
                            response = _get(client, url, config=config)
                            if metrics is not None:
                                metrics["network_requests"] = metrics.get("network_requests", 0) + 1
                                metrics["cninfo_fund_network_responses"] = (
                                    metrics.get("cninfo_fund_network_responses", 0) + 1
                                )
                            payload = response.content
                            digest = hashlib.sha256(payload).hexdigest()
                            records.append(
                                archive.archive(
                                    "corporate_actions",
                                    payload,
                                    source="cninfo",
                                    request_params={
                                        "announcement_id": notice_id,
                                        "pdf_sha256": digest,
                                    },
                                    run_id=run_id,
                                    url=url,
                                    payload_format="bytes",
                                    http_metadata={"wire_exact": True},
                                    observation_id=f"{run_id}:{scope}:notice:{notice_id}",
                                    request_scope=scope,
                                )
                            )
                            try:
                                facts_by_id[notice_id] = (parse_fund_payment_pdf(payload), digest)
                            except Exception:
                                facts_by_id[notice_id] = (None, digest)
                        facts, digest = facts_by_id[notice_id]
                        if facts is not None and (
                            facts["code"] == code
                            and facts["ex_date"] == old["ex_date"]
                            and abs(float(facts["cash_dividend"]) - float(old["cash_dividend"]))
                            <= max(1e-8, abs(float(old["cash_dividend"])) * 1e-7)
                        ):
                            accepted.append((notice_id, facts, digest))
                    if len(accepted) != 1:
                        diagnostics.append(
                            {
                                "symbol": symbol,
                                "ex_date": str(old["ex_date"]),
                                "reason": "fund_notice_missing_or_ambiguous",
                                "candidate_count": len(accepted),
                            }
                        )
                        continue
                    notice_id, facts, digest = accepted[0]
                    rows.append(
                        {
                            **old,
                            "payment_date": facts["payment_date"],
                            "payment_source": f"fund_notice:{notice_id}:sha256:{digest}",
                            "source": "cninfo",
                        }
                    )
                    done.append((symbol, old["ex_date"]))
                if rows:
                    evidence = verify_raw_archive(
                        config,
                        "corporate_actions",
                        run_id,
                        source="cninfo",
                        request_scope=scope,
                        records=records,
                    )
                    stage(
                        config,
                        run_id,
                        "corporate_actions",
                        pl.DataFrame(rows),
                        source="cninfo",
                        batch_id=f"fund-payment-{symbol}-{year}",
                        raw_archive_evidence=evidence,
                        request_params={
                            "symbol": symbol,
                            "year": year,
                            "validation": "fund_code+ex_date+gross_cash+payment_date",
                        },
                    )
    finally:
        client.close()
    return done, diagnostics
