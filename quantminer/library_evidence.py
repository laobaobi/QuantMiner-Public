"""Return one exact library passage and verify it against this revision's source.

Page 0 denotes card text, pages 1..N denote the attached source (PDF physical
pages, or page 1 of an imported text file). Part numbers begin at one. Neither
the private original path nor related object metadata is returned by this view.
"""

import re
from itertools import islice

from pypdf import PdfReader

from quantminer import knowledge as kb
from quantminer import store
from quantminer.notes import matches


def material(page, metadata):
    if page:
        return "原件"
    if not metadata["indexed"]:
        return "书目信息"
    return "导入摘要" if "仅摘要" in metadata.get("tags", []) else "卡片正文"


def _page_text(row, page):
    metadata = row["metadata"]
    source = metadata.get("source")
    if page:
        if not source:
            raise ValueError("缺少对应的原件")
        file = kb.source_path(source)
        if file.suffix == ".pdf":
            pdf = PdfReader(file)
            if page > len(pdf.pages):
                raise ValueError("页码超出原件范围")
            return pdf.pages[page - 1].extract_text() or ""
        if page != 1:
            raise ValueError("文本原件只允许第 1 页")
        return file.read_text(encoding="utf-8-sig")
    card_text = kb.LIB / "markdown" / (row["paper"] + ".md")
    body = card_text.read_bytes().decode("utf-8") if card_text.is_file() else ""
    fields = {k: metadata[k] for k in kb.Card.model_fields if k in metadata}
    fields.update(kind=row["kind"], title=row["title"], body=body)
    card = kb.Card.model_validate(fields)
    if (
        kb.card_digest(card, source, metadata.get("model", kb.NAME), metadata.get("note_id"))
        != row["checksum"]
    ):
        raise ValueError("笔记文件与索引版本不一致，请核对并重新导入")
    if not metadata["indexed"]:
        return card.title + " " + card.authors
    return body


def current(row, cache):
    """Reject stale source files before sharing excerpts. Re-extract on exact cite."""
    key = (row["paper"], bool(row["page"]))
    if key not in cache:
        try:
            if not matches(row["metadata"], cache):
                return False
            if row["page"]:
                kb.source_path(row["metadata"].get("source") or "")
                cache[key] = True
            else:
                cache[key] = tuple(kb.chunks(_page_text(row, 0)))
        except (ValueError, OSError, UnicodeError):
            cache[key] = False
    source = cache[key]
    if source is True or source is False:
        return source
    return 0 < row["part"] <= len(source) and source[row["part"] - 1] == row["content"]


def passage(paper: str, page: int, part: int) -> dict:
    """Read and verify one document:page:part, including superseded revisions."""
    if not isinstance(paper, str) or not re.fullmatch(r"[0-9a-f]{32}", paper):
        raise ValueError("无效文献标识")
    if type(page) is not int or not 0 <= page <= 600:
        raise ValueError("无效页码")
    if type(part) is not int or not 1 <= part <= 2500:
        raise ValueError("无效段号")
    with store.db() as c:
        c.execute("set transaction read only")
        row = store.one(
            c,
            """
            select p.title, p.kind, p.metadata, p.checksum,
                x.paper, x.page, x.part, x.content,
                exists(select 1 from papers y where y.metadata->>'previous'=p.id) superseded,
                exists(select 1 from passages y where y.paper=p.id and y.page=x.page
                       and y.part=x.part+1) has_next
            from passages x join papers p on p.id=x.paper
            where x.paper=%s and x.page=%s and x.part=%s
        """,
            (paper, page, part),
        )
    try:
        if not row["superseded"] and not matches(row["metadata"], {}):
            raise ValueError("笔记源文件已改变，重新索引后才能引用最新修订")
        source = _page_text(row, page)
        # Bibliographic labels are stored literally, not split into chunks.
        indexed = row["metadata"]["indexed"]
        quote = next(islice(kb.chunks(source), part - 1, part), None) if indexed else source
        if quote != row["content"]:
            raise ValueError("原文与索引片段不相符，请核验资料版本")
    except (OSError, UnicodeError) as error:
        raise ValueError("原文暂时不可核验，未返回未经核实的引用") from error
    return {
        "paper": paper,
        "page": page,
        "part": part,
        "content": quote,
        "title": row["title"],
        "kind": row["kind"],
        "citation": f"{paper}:{page}:{part}",
        "material": material(page, row["metadata"]),
        "superseded": row["superseded"],
        "verified": True,
        "indexed": indexed,
        "next_part": part + 1 if row["has_next"] else None,
    }
