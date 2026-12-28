"""Write-through Markdown notes and rebuildable, versioned projections.

The workspace is private. A single note is materialized by the existing document
worker. Files are the editing source. Earlier citations point at immutable
revisions. No experiment, model, strategy or other paper is rewritten.
"""

from __future__ import annotations

import fcntl
import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from quantminer import knowledge as kb
from quantminer import notefiles as files
from quantminer import store
from quantminer.runtime import digest


def heads():
    with store.db() as c:
        c.execute("set transaction read only")
        rows = c.execute("""
            select id,title,kind,metadata from papers p
            where metadata ? 'note_id' and not exists (
                select 1 from papers n where n.metadata->>'previous'=p.id)
            order by id
        """).fetchall()
    result = {r["metadata"]["note_id"]: r for r in rows}
    if len(result) != len(rows):
        raise ValueError("笔记存在分叉，暂缓写入并核对修订历史")
    return result


def inventory():
    current = heads()
    known = (r["metadata"] for r in current.values())
    local, errors = files.scan(known)
    return current, local, errors


def matches(meta, cache):
    """Search never silently substitutes a stale projection for an edited file."""
    uid = meta.get("note_id")
    if not uid:
        return True
    if "active_notes" not in cache:
        _, cache["active_notes"], _ = inventory()
    item = cache["active_notes"].get(uid)
    return bool(item and item.fingerprint == meta["note_hash"])


@contextmanager
def writer():
    directory = files.root()
    if directory.resolve() != directory:
        raise ValueError("请使用独立的笔记目录")
    directory.mkdir(exist_ok=True, parents=True, mode=0o700)
    fd = os.open(directory / ".index.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def install(path: Path, body: bytes, *, expected: str | None = None):
    """Keep an externally edited file intact. New notes cannot replace an existing file."""
    if path.resolve() != path or not path.is_relative_to(files.root()):
        raise ValueError("笔记目录不正确")
    with NamedTemporaryFile(dir=path.parent, prefix=".draft-", suffix=".tmp", delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
            if expected is None:
                os.link(temp, path)
            else:
                if files.checksum(files.read_bytes(path)) != expected:
                    raise ValueError("文件已由其他编辑器修改，请核对后再提交")
                temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


@dataclass(frozen=True)
class Projection:
    note: files.Note
    path: Path
    data: bytes
    before: str | None
    write: bool

    def metadata(self):
        return {
            "note_id": self.note.uid,
            "note_hash": self.note.fingerprint,
            "note_raw": files.checksum(self.data),
            "note_links": list(self.note.links),
        }

    def confirm(self):
        # Check again *after* embedding in case an editor saved a change mid-run.
        if self.write:
            install(self.path, self.data, expected=self.before)
        elif files.read_bytes(self.path) != self.data:
            raise ValueError("索引期间文件发生变化，请重新同步")


def status():
    current, local, faults = inventory()
    states = []
    for uid in sorted(current.keys() | local.keys()):
        row = current.get(uid, {})
        meta = row.get("metadata", {})
        item = local.get(uid)
        if not item:
            state = "missing"
        elif not row:
            state = "new"
        elif item.fingerprint != meta["note_hash"]:
            state = "edited"
        else:
            state = "indexed"
        title = row.get("title")
        if state in ("new", "edited"):
            title = item.load().card.title
        states.append(
            {
                "id": uid,
                "title": title,
                "state": state,
                "path": item.path.relative_to(files.root()).as_posix() if item else None,
                "signature": item.signature if item else None,
                "paper": row.get("id"),
            }
        )
    return {"rows": states, "errors": faults}


def source_job(item, *, rebuild=False):
    if item["state"] == "missing":
        raise ValueError("不能把缺失的源文件当作删除指令")
    return {
        "title": item["title"],
        "note_file": item["id"],
        "expected": item["signature"],
        "head": item["paper"],
        "rebuild": rebuild,
    }


def sync(payload, progress):
    """Reload the requested file. A job cannot supply arbitrary text or a path."""
    uid = payload["note_file"]
    if not isinstance(uid, str) or not files.UID.fullmatch(uid):
        raise ValueError("无效的笔记编号")
    with writer():
        current, local, faults = inventory()
        if faults or uid not in local:
            raise ValueError("请先解决笔记标识、文件缺失或格式问题")
        item = local[uid]
        if item.signature != payload["expected"]:
            raise ValueError("排队期间文件发生变化，请重新检查笔记")
        note = item.load()
        old = current.get(uid, {})
        meta = old.get("metadata", {})
        same = note.fingerprint == meta.get("note_hash")
        if same and not payload.get("rebuild"):
            return {"paper": old["id"], "status": "unchanged"}
        if old.get("id") != payload["head"]:
            raise ValueError("排队期间已产生新修订，请重新同步")
        previous = meta.get("previous") if same else old.get("id")
        card = note.card.model_copy(update={"previous": previous})
        raw = files.read_bytes(item.path)
        if files.checksum(raw) != item.signature:
            raise ValueError("读取期间文件已变更，请重新同步")
        scope = Projection(note, item.path, raw, item.signature, False)
        return kb.index_card(
            card, note.source, progress, note=scope, rebuild=old.get("id") if same else None
        )


def edit(card, source, previous, progress):
    """The web editor uses the same Markdown format and projection as the CLI."""
    if "\r" in card.body:
        card = card.model_copy(update={"body": card.body.replace("\r\n", "\n").replace("\r", "\n")})
    uid = previous.get("note_id") or digest(["note/1", card.model_dump(), source])[:32]
    note = files.Note(uid, card, source)
    with writer():
        current, local, faults = inventory()
        if faults:
            raise ValueError("请先修复笔记目录中的格式或重复标识，再保存")
        old = current.get(uid, {})
        meta = old.get("metadata", {})
        item = local.get(uid)
        # A retry must return the old receipt, never replace a newer revision.
        expected = kb.card_digest(card, source, kb.NAME, uid)
        with store.db() as c:
            duplicate = c.execute("select id from papers where checksum=%s", (expected,)).fetchone()
        if duplicate:
            return {"paper": duplicate["id"], "status": "unchanged"}
        if (old and old["id"] != card.previous) or (previous.get("note_id") and not old):
            raise ValueError("原卡片已更新，请打开最新修订版再编辑")
        if (old and not item) or (item and item.fingerprint != meta.get("note_hash")):
            raise ValueError("源文件已修改或缺失，请先同步 Markdown 笔记")
        if old and item.fingerprint == note.fingerprint:
            return {"paper": old["id"], "status": "unchanged"}
        path = item.path if item else files.root() / (uid + ".md")
        scope = Projection(note, path, note.dump(), item.signature if item else None, True)
        return kb.index_card(card, source, progress, note=scope)
