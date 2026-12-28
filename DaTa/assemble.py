"""Assemble a source tree from an official CNEquity git archive and reviewed modules.

No network requests or source installation. The destination must be new.
"""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

BASE = "dd3b73ea537511fcc1d41f547dab89b7a4f7b40b"
HERE = Path(__file__).resolve().parent
FILES = {"LICENSE", "NOTICE", "README.pypi.md", "pyproject.toml", "MANIFEST.in"}


def assemble(archive: Path, destination: Path) -> int:
    out = destination.absolute()
    if out.exists() or out.is_symlink():
        raise FileExistsError(out)
    if out.resolve().is_relative_to(HERE.parent):
        raise ValueError("Choose a new destination outside the public repository.")
    expected = json.loads((HERE / "baseline.json").read_text(encoding="utf8"))
    data = {}
    seen = set()
    with ZipFile(archive) as src:
        if src.comment != BASE.encode("ascii"):
            raise ValueError("Use git archive from the pinned upstream commit.")
        if sum(i.file_size for i in src.infolist()) > 80 * 1024**2:
            raise ValueError("Unexpected archive size")
        for info in src.infolist():
            name = info.filename
            if info.is_dir() or (not name.startswith("src/") and name not in FILES):
                continue
            path = PurePosixPath(name)
            if (
                path.is_absolute()
                or name != path.as_posix()
                or any(
                    part in {".git", "..", "."} or part.endswith((" ", ".")) for part in path.parts
                )
                or any(c in name for c in ("\\", ":", "\0"))
                or name.casefold() in seen
                or ((info.external_attr >> 16) & 0o170000) not in (0, 0o100000)
            ):
                raise ValueError(f"Invalid archive entry: {name}")
            seen.add(name.casefold())
            data[name] = src.read(info)
    if not FILES.issubset(data) or "src/cnequity/__init__.py" not in data:
        raise ValueError("Missing upstream package files.")
    for name, original in expected.items():
        path = HERE / name
        if (
            not name.startswith("src/")
            or not name.endswith(".py")
            or not path.resolve().is_relative_to(HERE / "src")
        ):
            raise ValueError("Unexpected module path")
        digest = hashlib.sha256(data[name]).hexdigest() if name in data else None
        if original != digest:
            raise ValueError(f"Unexpected baseline for {name}")
        data[name] = path.read_bytes()
    data["NOTICE"] = (HERE / "NOTICE").read_bytes()
    out.mkdir(parents=True, exist_ok=False)
    for name, body in sorted(data.items()):
        path = out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(body)
    return len(expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    print(f"Prepared {assemble(args.archive, args.destination)} QuantMiner modules.")
