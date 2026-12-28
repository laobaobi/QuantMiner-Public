"""Tie a paper account to its own research code and all shared decisions."""

import ast
import inspect
from pathlib import Path

from quantminer import lineage, store
from quantminer.factors import REGISTRY, requested
from quantminer.runtime import ROOT, sha

# Compare the files needed by the selected path. A page edit, an unrelated
# draft or a model unused by a rank strategy must not invalidate an account.
CORE = {
    "execution",
    "dividends",
    "fund_terms",
    "spec",
    "research",
    "panel",
    "features",
    "materialize",
    "factors",
    "classification",
    "partitions",
    "minute_index",
    "stock_identity",
    "versions",
    "optimization",
}
STRATEGY = {"signals", "observations", "blend", "allocation"}
SHARED = {"legs", "budgets", "portfolio"}


def local_files(functions):
    """Include static Python helpers imported by the selected research modules."""
    pending = [Path(inspect.getfile(fn)).resolve().relative_to(ROOT) for fn in functions]
    selected = set()
    while pending:
        path = pending.pop()
        if path.as_posix() in selected:
            continue
        selected.add(path.as_posix())
        if path.parts[0] != "research":
            continue
        if path.name != "__init__.py":
            init = path.parent / "__init__.py"
            if (ROOT / init).is_file() and not (ROOT / init).is_symlink():
                pending.append(init)
        for node in ast.walk(ast.parse((ROOT / path).read_bytes())):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                prefix = path.parts[: -node.level] if node.level else ()
                module = ".".join((*prefix, node.module or "")).rstrip(".")
                names = [module, *(f"{module}.{a.name}" for a in node.names)]
            else:
                continue
            for name in names:
                if not name.startswith(("research.", "quantminer.")):
                    continue
                module_path = Path(*name.split("."))
                for dep in (module_path.with_suffix(".py"), module_path / "__init__.py"):
                    if (ROOT / dep).is_file() and not (ROOT / dep).is_symlink():
                        pending.append(dep)
    return selected


def required(spec):
    modules = CORE | (STRATEGY if spec else SHARED)
    files = {"requirements.txt", "quantminer/classification.sql"}
    if spec:
        if spec.fund_signal == "gross":
            modules.add("fund_returns")
        functions = [REGISTRY[f.name].compute for f in requested(spec).values()]
        if spec.model != "rank":
            modules.add("training")
        if spec.model.startswith("custom_"):
            from quantminer.training import MODELS

            functions.append(MODELS[spec.model][2])
        files.update(local_files(functions))
    return files | {f"quantminer/{name}.py" for name in modules}


def implementation(strategies, *, source=None, version=None):
    """The mix archive contains its own code, not the code of earlier decisions."""
    selected = {key: required(spec) for key, spec in strategies.items()}
    shared = required(None) if len(selected) > 1 else set()
    files = shared.union(*selected.values(), {"quantminer/paper.py"})
    current = {name: sha(ROOT / name) for name in sorted(files)}
    if source:

        def check(ident, kind, paths):
            job = store.lookup(ident)
            if (
                job["kind"] != kind
                or job["state"] != "succeeded"
                or job["summary"]["version"] != version
            ):
                raise ValueError(f"来源 {ident} 未完成或数据版本不符，请按同版数据重跑")
            lineage.verify(job, required={name: current[name] for name in sorted(paths)})

        for key, paths in selected.items():
            check(key if shared else source, "backtest", paths)
        if shared:
            check(source, "portfolio", shared)
    return current
