"""Bounded, process-local sharing for immutable charts and market overviews.

Use after authorizing the reader and validating the entire query. Pages contain
only the shared frozen market projection, never account data or session headers.
"""

from collections import OrderedDict
from concurrent.futures import Future, TimeoutError
from threading import Lock
from time import monotonic

from fastapi import HTTPException

from quantminer import versions
from quantminer.runtime import digest


def file_signature(path):
    """Detect replacement, truncation and in-place updates, including atomic renames."""
    try:
        s = path.stat()
    except OSError:
        return None
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def chart_key(q, fmt):
    if not (
        fmt == "json"
        and q.version
        and q.dataset == "prices"
        and len(q.symbols) == 1
        and not q.cursor
        and not q.fields
        and q.last
        and q.last <= q.page_size <= 500
    ):
        return None
    # A new publication always has another digest. An unavailable or replaced
    # manifest must fail normal verification even while a chart is warm.
    signature = file_signature(versions.DOCS / f"{q.version}.json")
    return (digest(q.model_dump(mode="json")), signature) if signature else None


class ChartPages:
    """Wait on one producer per key, without serializing unrelated readers."""

    def __init__(
        self,
        *,
        ttl=30,
        entries=64,
        limit=8 * 1024**2,
        max_item=256 * 1024,
        clock=monotonic,
        wait=10,
    ):
        self.ttl = ttl
        self.entries = entries
        self.limit = limit
        self.max_item = min(limit, max_item)
        self.clock = clock
        self.wait = wait
        self.lock = Lock()
        self.items = OrderedDict()
        self.pending = {}
        self.size = 0

    def get(self, key, create, *, retain=True):
        if key is None:
            return create()
        with self.lock:
            if key in self.items:
                expires, value = self.items[key]
                if self.clock() < expires:
                    self.items.move_to_end(key)
                    return value
                self.size -= len(value)
                del self.items[key]
            owner = key not in self.pending
            if owner:
                self.pending[key] = Future()
            flight = self.pending[key]
        if not owner:
            try:
                return flight.result(timeout=self.wait)
            except TimeoutError as exc:
                raise HTTPException(
                    429, "该行情仍在读取，请稍后再试", headers={"Retry-After": "2"}
                ) from exc
        try:
            value = create()
            if retain and len(value) <= self.max_item:
                with self.lock:
                    self.items[key] = self.clock() + self.ttl, value
                    self.size += len(value)
                    while self.size > self.limit or len(self.items) > self.entries:
                        _, (_, old) = self.items.popitem(last=False)
                        self.size -= len(old)
            flight.set_result(value)
            return value
        except BaseException as exc:
            flight.set_exception(exc)
            raise
        finally:
            with self.lock:
                del self.pending[key]


pages = ChartPages()
