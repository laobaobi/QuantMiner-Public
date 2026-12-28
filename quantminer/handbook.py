"""Curated, read-only code samples. No client file path or code evaluation."""

import inspect
import stat
from hashlib import sha256

from quantminer import factors
from quantminer.runtime import ROOT

EXAMPLES = (
    ("离线研究", "demo.py", "python demo.py", "合成行情、分池选券、下一日撮合与对账。"),
    ("损益报告", "report.py", "python demo.py --report research.html", "生成一个本地离线报告。"),
    (
        "回归检查",
        "tests/test_demo.py",
        "python -m unittest discover -s tests",
        "数据约束、可见性、费用与账本核对。",
    ),
)


def examples():
    """Serve only the reviewed text files local to this repository."""
    rows = []
    for title, name, command, purpose in EXAMPLES:
        path = ROOT / name
        if not path.is_file():
            continue
        if (
            path.resolve() != path
            or not stat.S_ISREG(path.stat().st_mode)
            or path.stat().st_size > 100_000
        ):
            raise ValueError("示例不是本项目中的常规文本文件")
        data = path.read_bytes()
        rows.append(
            {
                "title": title,
                "path": name,
                "command": command,
                "purpose": purpose,
                "body": data.decode("utf-8"),
                "sha": sha256(data).hexdigest(),
            }
        )
    return rows


def operations():
    rows = []
    for name, note in factors.OPS.items():
        function = getattr(factors, name)
        code = inspect.getsource(function)
        rows.append(
            {
                "name": name,
                "signature": str(inspect.signature(function)),
                "desc": note,
                "sha": sha256(code.encode()).hexdigest(),
                "code": code,
            }
        )
    return rows
