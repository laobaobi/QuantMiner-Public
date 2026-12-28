"""Full-content verification of immutable study partitions, with bounded parallel reads."""

from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from stat import S_ISREG
from threading import BoundedSemaphore

from quantminer.runtime import sha

# An API process can serve multiple pinned reports concurrently. Share its I/O budget.
_AUDIT = BoundedSemaphore(1)


def _identity(path: Path, size: int) -> tuple[int, ...]:
    info = path.lstat()
    if not S_ISREG(info.st_mode) or info.st_size != size:
        raise ValueError("研究分区文件类型或长度与清单不符")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def verify_files(
    sizes: Mapping[str, int],
    locate: Callable[[str], Path],
    *,
    lanes: int = 4,
) -> None:
    """Hash every object exactly once per audit. Do not reuse a metadata-only cache."""
    if not 1 <= lanes <= 4:
        raise ValueError("分区验证并发数应在 1 到 4 之间")
    if not sizes:
        return
    items = sorted(sizes.items(), key=lambda pair: pair[1], reverse=True)
    lanes = min(lanes, len(items))

    def check(batch: list[tuple[str, int]]) -> None:
        for key, size in batch:
            try:
                path = locate(key)
                first = _identity(path, size)
                if sha(path) != key or _identity(path, size) != first:
                    raise ValueError("摘要不符或读取期间发生变更")
            except (OSError, ValueError) as exc:
                raise ValueError("研究分区损坏 " + key) from exc

    if lanes == 1:
        check(items)
        return

    # Round-robin the largest files. Small batches avoid a future per tiny partition.
    slices = min(lanes * 6, len(items))
    with _AUDIT, ThreadPoolExecutor(max_workers=lanes, thread_name_prefix="partition") as pool:
        for _ in pool.map(check, (items[i::slices] for i in range(slices))):
            pass
