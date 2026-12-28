"""Import an explicitly supplied CSL-JSON export. Never follow links or attachment paths."""

from __future__ import annotations
from html import unescape
import json
import re
from quantminer.knowledge import Card, ingest
from quantminer.runtime import digest


def plain(value, limit):
    if not isinstance(value, str):
        return ""
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", value)).split())[:limit]


def author(a):
    if not isinstance(a, dict):
        return ""
    return plain(a.get("literal"), 120) or " ".join(
        filter(None, [plain(a.get("given"), 60), plain(a.get("family"), 60)])
    )


def normalize(item):
    if not isinstance(item, dict):
        raise ValueError("需要文献对象")
    title = plain(item.get("title"), 180)
    if not title:
        raise ValueError("缺少标题")
    authors = ", ".join(filter(None, (author(a) for a in (item.get("author") or [])[:40])))[:500]
    abstract = plain(item.get("abstract"), 12000)
    doi = plain(item.get("DOI"), 480)
    doi = re.sub(r"^https?://(dx\.)?doi\.org/|^doi:\s*", "", doi, flags=re.I)
    url = plain(item.get("URL"), 550)
    link = (
        "doi:" + doi
        if re.fullmatch(r"10\.\d{4,9}/[^\s]+", doi)
        else (url if url.startswith(("https://", "http://")) else "")
    )
    identifier = str(item.get("id", ""))
    z = re.fullmatch(
        r"(?:https?://zotero.org/users/[^/]+/items/|zotero://select/library/items/)?([A-Z0-9]{8})",
        identifier,
    )
    if not link and z:
        link = "zotero://select/library/items/" + z[1]
    issued = item.get("issued") or {}
    parts = issued.get("date-parts") if isinstance(issued, dict) else None
    year = str(parts[0][0]) if parts and isinstance(parts[0], list) and parts[0] else ""
    tags = ["Zotero", "仅摘要" if abstract else "仅书目"]
    if re.fullmatch(r"\d{4}", year):
        tags.append(year)
    journal = plain(item.get("container-title"), 80)
    if journal:
        tags.append(journal)
    return Card(
        title=title,
        authors=authors,
        link=link,
        tags=tags,
        kind="paper",
        body="## 导入摘要（未经全文核对）\n\n" + abstract if abstract else "",
    )


def preview(raw):
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError, RecursionError) as exc:
        raise ValueError("需要 UTF-8 编码的 CSL JSON 文件") from exc
    if not isinstance(data, list) or not 1 <= len(data) <= 200:
        raise ValueError("请选择 1 至 200 条 CSL JSON 记录")
    seen = set()
    cards = []
    issues = []
    for i, item in enumerate(data, 1):
        try:
            card = normalize(item)
            ident = (card.link or card.title + " " + card.authors).casefold()
            if ident in seen:
                issues.append({"line": i, "reason": "批次内重复，跳过"})
                continue
            seen.add(ident)
            cards.append(card.model_dump(mode="json"))
        except (ValueError, KeyError, TypeError, IndexError, AttributeError):
            issues.append({"line": i, "reason": "缺少标题或书目格式不正确"})
    return {"docs": cards, "issues": issues, "confirmation": digest(cards)}


def batch(payload, progress):
    docs = payload["bibliography"]
    total = len(docs)
    records = []
    for i, item in enumerate(docs):
        progress(5 + int(90 * i / total), f"书目 {i + 1} / {total}")
        ack = ingest({"card": item})
        records.append({"paper": ack["paper"], "state": ack["status"]})
    return {
        "status": "indexed",
        "imported": sum(r["state"] != "unchanged" for r in records),
        "records": records,
    }
