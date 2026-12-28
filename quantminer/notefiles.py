"""Portable Markdown research notes, with a small, non-executable YAML header."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import yaml

from quantminer import knowledge as kb
from quantminer.runtime import digest

KINDS = frozenset({"note", "replication", "experiment", "view"})
UID = re.compile("[a-f0-9]{32}")
SOURCE = re.compile(r"[a-f0-9]{64}\.(?:txt|md|pdf)")
REF = re.compile(r"\[\[note:([0-9a-f]{32})(?:\|[^\]\n]{1,140})?\]\]")
MAX_BYTES = 640 * 1024
HEADER_LIMIT = 16 * 1024
FIELDS = ("title", "kind", "progress", "tags", "related", "authors", "link")


def root():
    # Lookup on every call to respect the isolated evaluation library.
    # QM_HOME may itself be the test runner's alias. Reject links below that boundary.
    return kb.LIB.parent.resolve() / kb.LIB.name / "notes"


def inline_links(body):
    """Stable references outside fenced and inline code."""
    links = {}
    fence = ""
    for line in body.splitlines():
        mark = re.match(r"^ {0,3}(\x60{3,}|~{3,})", line)
        if fence:
            if mark and mark[1].startswith(fence) and not line[mark.end() :].strip():
                fence = ""
            continue
        if mark:
            fence = mark[1]
            continue
        if line.startswith(("    ", "\t")):
            continue
        visible = re.sub(r"(\x60+)[^\x60]*?\1", " ", line)
        for key in REF.findall(visible):
            links["note:" + key] = None
    return tuple(links)


def header(text):
    """Accept a single flat string mapping with string lists only. No YAML execution."""
    if len(text.encode()) > HEADER_LIMIT:
        raise ValueError("笔记文件头应小于 16 KiB")
    try:
        depth = 0
        for i, t in enumerate(yaml.scan(text, Loader=yaml.BaseLoader)):
            if i > 550 or isinstance(
                t,
                (
                    yaml.tokens.AliasToken,
                    yaml.tokens.TagToken,
                    yaml.tokens.AnchorToken,
                    yaml.tokens.DirectiveToken,
                ),
            ):
                raise ValueError("请简化文件头，不能使用 YAML 标签、锚点或别名")
            if isinstance(
                t,
                (
                    yaml.tokens.BlockMappingStartToken,
                    yaml.tokens.BlockSequenceStartToken,
                    yaml.tokens.FlowSequenceStartToken,
                    yaml.tokens.FlowMappingStartToken,
                ),
            ):
                depth += 1
            if isinstance(
                t,
                (
                    yaml.tokens.BlockEndToken,
                    yaml.tokens.FlowSequenceEndToken,
                    yaml.tokens.FlowMappingEndToken,
                ),
            ):
                depth -= 1
            if depth > 2:
                raise ValueError("笔记元数据不支持嵌套对象")
        node = yaml.compose(text, Loader=yaml.BaseLoader)
    except (yaml.YAMLError, RecursionError) as exc:
        raise ValueError("无法读取 YAML 笔记文件头") from exc
    if getattr(node, "id", None) != "mapping":
        raise ValueError("缺少笔记元数据")
    result = {}
    for k, v in node.value:
        if (
            not isinstance(k, yaml.ScalarNode)
            or k.value not in (*FIELDS, "id", "source")
            or k.value in result
        ):
            raise ValueError("笔记字段未知或重复")
        if isinstance(v, yaml.ScalarNode):
            result[k.value] = v.value
        elif isinstance(v, yaml.SequenceNode) and all(
            isinstance(t, yaml.ScalarNode) for t in v.value
        ):
            result[k.value] = [t.value for t in v.value]
        else:
            raise ValueError("元数据只支持文本与文本列表")
    return result


@dataclass(frozen=True)
class Note:
    uid: str
    card: kb.Card
    source: str | None = None

    def __post_init__(self):
        if not isinstance(self.uid, str) or not UID.fullmatch(self.uid):
            raise ValueError("笔记 id 应为 32 位小写十六进制字符串，移动文件时请保留")
        if self.card.kind not in KINDS or not self.card.title.strip():
            raise ValueError("笔记类型或标题不符合要求")
        if self.source is not None and (
            not isinstance(self.source, str) or not SOURCE.fullmatch(self.source)
        ):
            raise ValueError("附件只能引用知识库内已登记的文件摘要")
        if any(
            not x.strip() or len(x) > 180 or "\n" in x
            for x in [*self.card.related, *self.card.tags]
        ):
            raise ValueError("标签及关联标识须为 1 到 180 个字符的单行文本")
        if len(self.links) > 80 or "note:" + self.uid in self.links:
            raise ValueError("笔记不能关联自身，最多允许 80 个关联")
        if any(x.startswith("note:") and not UID.fullmatch(x[5:]) for x in self.card.related):
            raise ValueError("关联笔记的标识无效")
        if any(
            "\0" in x
            for x in [
                self.card.title,
                self.card.authors,
                self.card.link,
                self.card.body,
                *self.card.tags,
                *self.card.related,
            ]
        ):
            raise ValueError("不支持空字符")

    @property
    def links(self):
        return tuple(dict.fromkeys((*self.card.related, *inline_links(self.card.body))))

    @property
    def fingerprint(self):
        return digest([self.uid, self.card.model_dump(exclude={"previous"}), self.source])

    def dump(self):
        fields = {"id": self.uid, **{k: getattr(self.card, k) for k in FIELDS}}
        if self.source is not None:
            fields["source"] = self.source
        text = yaml.safe_dump(fields, sort_keys=False, allow_unicode=True, default_flow_style=False)
        out = ("---\n" + text + "---\n" + self.card.body).encode()
        if parse(out).fingerprint != self.fingerprint:
            raise ValueError("笔记转换会改变内容，已取消保存")
        return out


def parse(raw):
    if not isinstance(raw, bytes) or len(raw) > MAX_BYTES or b"\0" in raw:
        raise ValueError("笔记须为 640 KiB 以内的 UTF-8 文本")
    try:
        text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeError as exc:
        raise ValueError("请将笔记另存为 UTF-8") from exc
    if not text.startswith("---\n"):
        raise ValueError("请在文件开头添加 YAML 文件头")
    end = re.search(r"^---[ \t]*(?:\n|\Z)", text[4:], re.MULTILINE)
    if not end:
        raise ValueError("笔记文件头未闭合")
    data = header(text[4 : 4 + end.start()])
    key = data.pop("id", None)
    source = data.pop("source", None)
    try:
        card = kb.Card.model_validate({**data, "body": text[4 + end.end() :]})
    except ValueError:
        raise ValueError("请核对标题、类型、进度、链接和标签格式") from None
    return Note(key, card, source)


def read_bytes(path):
    if not path.is_relative_to(root()) or path.resolve() != path:
        raise ValueError("笔记路径需要位于独立的笔记目录内")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as fd:
        meta = os.fstat(fd.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_size > MAX_BYTES:
            raise ValueError("只支持独立的普通 Markdown 文件")
        return fd.read(MAX_BYTES + 1)


def checksum(raw):
    return hashlib.sha256(raw).hexdigest()


def paths():
    base = root()
    if base.resolve() != base:
        raise ValueError("笔记根目录不能是软链接")

    def fail(error):
        raise error

    if base.exists() and not base.is_dir():
        raise ValueError("笔记根目录无效")
    if not base.is_dir():
        return
    for folder, dirs, files in os.walk(base, followlinks=False, onerror=fail):
        parent = Path(folder)
        dirs[:] = sorted(x for x in dirs if not x.startswith("."))
        if set(dirs) & {"node_modules", "__pycache__", "private"}:
            raise ValueError("笔记目录使用了归档系统预留的名称")
        if any((parent / x).is_symlink() for x in dirs):
            raise ValueError("笔记子目录中不应包含符号链接")
        for name in sorted(files):
            if name.lower().endswith(".md") and not name.startswith("."):
                if name.startswith(("id_rsa", "id_ed25519")) or "\\" in name:
                    raise ValueError("请换用普通的笔记文件名")
                yield parent / name


@dataclass(frozen=True)
class Local:
    path: Path
    uid: str
    signature: str
    fingerprint: str

    def load(self):
        raw = read_bytes(self.path)
        if checksum(raw) != self.signature:
            raise ValueError("文件在核对期间发生变化，请重新检查")
        doc = parse(raw)
        if doc.uid != self.uid or self.fingerprint != doc.fingerprint:
            raise ValueError("笔记标识或内容不一致")
        return doc


def scan(known=None):
    """Validate the entire namespace first. Skip parsing byte-identical indexed notes."""
    previous = {m["note_raw"]: m for m in (known or ()) if m.get("note_raw")}
    files = defaultdict(list)
    faults = []
    for path in paths():
        try:
            raw = read_bytes(path)
            signature = checksum(raw)
            if signature in previous:
                info = previous[signature]
                uid, fingerprint = info["note_id"], info["note_hash"]
            else:
                doc = parse(raw)
                uid, fingerprint = doc.uid, doc.fingerprint
            files[uid].append(Local(path, uid, signature, fingerprint))
        except (ValueError, OSError) as exc:
            faults.append(
                (
                    path.relative_to(root()).as_posix(),
                    str(exc) if isinstance(exc, ValueError) else "读取失败",
                )
            )
    valid = {}
    for uid, group in files.items():
        if len(group) > 1:
            faults.append((uid, "多份文件使用同一笔记 id，请保留一份或为副本分配新 id"))
        else:
            valid[uid] = group[0]
    return valid, faults
