# QuantMiner public edition: modified from CNEquity 0.29.0. See DaTa/NOTICE.
"""Resolve official cash notices from DaTa's own verified query pages and original PDFs.

The archive supplies bytes, never a precomputed date. Require a complete query,
publication near the event and an independently parsed notice for the same code.
"""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from datetime import date, timedelta
from urllib.parse import urlparse

from cnequity.datasets.corporate_actions import exchange_funds as sse
from cnequity.datasets.payment_dates import cninfo, cninfo_funds

logger = logging.getLogger(__name__)
_KEYWORDS = cninfo_funds.FUND_KEYWORDS
_WINDOW = timedelta(days=75)


def _listings(records, code, *, sh, is_fund, full_search=False, stock_symbol=None):
    """Map a PDF URL to (release date, identifier) for one symbol and one native scope."""
    expected = (
        _KEYWORDS if sh or full_search else ("分红",) if is_fund else cninfo._NOTICE_SEARCH_KEYS
    )
    pages = defaultdict(set)
    totals = {}
    released = {}
    corrections = set()
    for meta, wire in records:
        if meta["payload_format"] != "json":
            continue
        params = meta["request_params"]
        body = json.loads(wire)
        if sh:
            if (
                meta["url"].split("?")[0] != sse._QUERY
                or params.get("SECURITY_CODE") != code
                or params.get("sqlId") != sse._SQL_ID
                or body.get("actionErrors")
                or body.get("fieldErrors")
            ):
                raise ValueError("Invalid SSE fund query receipt")
            keyword = params["TITLE"]
            page = int(params["pageHelp.pageNo"])
            total = int((body.get("pageHelp") or {}).get("pageCount") or 1)
            hits = body.get("result") or []
        else:
            if (
                meta["url"] != cninfo._QUERY_URL
                or params.get("stock", "").split(",")[0] != code
                or params.get("column") != ("fund" if is_fund else "szse")
            ):
                raise ValueError("Invalid CNINFO query receipt")
            keyword = params["searchkey"]
            page = int(params["pageNum"])
            total = int(body.get("totalpages") or body.get("totalPages") or 1)
            hits = body.get("announcements") or []
        if keyword not in expected or not 1 <= page <= total <= 20:
            raise ValueError("Inconsistent notice query pagination")
        if totals.setdefault(keyword, total) != total:
            raise ValueError("Conflicting notice page count")
        pages[keyword].add(page)
        for row in hits:
            if sh:
                if str(row.get("SECURITY_CODE")) != code:
                    continue
                title = str(row.get("TITLE") or "")
                when = date.fromisoformat(str(row["SSEDATE"])[:10])
                path = str(row.get("URL") or "")
                identifier = path
                url = sse._ROOT + path
                valid = path.startswith("/disclosure/fund/announcement/")
            else:
                when = cninfo._source_date(row)
                if when is None:
                    continue
                expected_code = (
                    cninfo.notice_stock_code(stock_symbol, when)
                    if stock_symbol and not is_fund
                    else code
                )
                if (
                    str(row.get("secCode") or "").zfill(6) != expected_code
                    or not row.get("orgId")
                    or str(row["orgId"]) != params["stock"].split(",")[-1]
                ):
                    continue
                title = str(row.get("announcementTitle") or "")
                identifier = str(row.get("announcementId") or "")
                path = str(row.get("adjunctUrl") or "").lstrip("/")
                url = cninfo._PDF_ROOT + path
                valid = path.startswith("finalpage/") and identifier.isdigit()
            terms = _KEYWORDS if is_fund else cninfo._NOTICE_TITLES
            if when is None or not any(term in title for term in terms):
                continue
            if any(k in title for k in ("更正", "补充", "变更", "撤销", "取消")):
                corrections.add(when)
                continue
            if not valid or not urlparse(url).path.lower().endswith(".pdf"):
                continue
            if released.setdefault(url, (when, identifier)) != (when, identifier):
                raise ValueError("Conflicting notice identities")
    complete = all(k in totals and pages[k] == set(range(1, totals[k] + 1)) for k in expected)
    return released, corrections, complete


def notice_facts(records, symbol, targets, *, sh, is_fund, full_search=False):
    """Replay only source-bound observations. Never use a PDF on its own."""
    code = symbol.split(".")[0]
    listed, corrections, complete = _listings(
        records,
        code,
        sh=sh,
        is_fund=is_fund,
        full_search=full_search,
        stock_symbol=None if is_fund else symbol,
    )
    blocked = {}
    for day in targets:
        if any(day - _WINDOW <= d <= day for d in corrections):
            blocked[day] = "issuer_correction_requires_review"
    if not complete:
        return [], blocked
    candidates = []
    for meta, raw in records:
        params = meta["request_params"]
        digest = params.get("pdf_sha256")
        if not digest:
            continue
        url = meta["url"]
        if digest != meta["payload_sha256"] or meta["payload_format"] != "bytes":
            raise ValueError("Notice payload does not match its receipt")
        if url not in listed:
            continue
        published, identifier = listed[url]
        if (
            sh
            and params.get("code") != code
            or not sh
            and str(params.get("announcement_id")) != identifier
        ):
            raise ValueError("Notice identifier does not match the listing")
        if not any(day - _WINDOW <= published <= day for day in targets):
            continue
        try:
            if is_fund:
                review = {}
                fact = cninfo_funds.parse_fund_payment_pdf(
                    raw, expected_code=code, review=review, include_venues=sh
                )
                for day, reason in review.items():
                    if day in targets and day - _WINDOW <= published <= day:
                        blocked.setdefault(day, reason)
                label = f"fund_notice:{'sse:' if sh else ''}{identifier}"
            else:
                text, pages = cninfo._pdf_text(raw)
                fact = cninfo.parse_payment_notice_text(text)
                label = f"issuer_notice:{identifier}:pages{','.join(map(str, pages))}:A"
        except Exception as exc:  # unreadable PDFs supply no evidence
            logger.warning("Cannot parse notice %s (%s)", digest, type(exc).__name__)
            continue
        if not fact:
            continue
        ex = fact["ex_date"]
        if is_fund:
            if fact["code"] != code:
                continue
        else:
            # A code change inside a notice/payment window needs separate
            # review. The stock's row is kept under the original lake key.
            issued = fact["code"]
            if any(
                cninfo.notice_stock_code(symbol, d) != issued
                for d in (published, ex, fact["payment_date"])
            ):
                continue
            if code != issued:
                label += f":asof:{issued}"
        if ex in targets and ex - _WINDOW <= published <= ex:
            candidates.append((dict(fact, payment_source=f"{label}:sha256:{digest}"), meta))
    return candidates, blocked
