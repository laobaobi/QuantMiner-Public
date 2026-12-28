"""Static metadata for local drafts. No import, evaluation or changes during discovery."""

import ast
import os
import re
import stat

import polars as pl

from quantminer.factors import FIELDS, OPS, REGISTRY, Parameter
from quantminer.runtime import HOME, ROOT, digest, read, sha

DRAFTS = ROOT / "drafts"
RELEASED = ROOT / "research"
CHECKED = HOME / "factor-reviews"
NAME = re.compile("[a-z][a-z0-9_]{0,47}")
FILE = re.compile(r"factor_([a-z][a-z0-9_]{0,47})\.py")
LIMIT = 64 * 1024


def _literal(node):
    # Avoid interpreting code in defaults, annotations, imports or decorators.
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, RecursionError, SyntaxError) as exc:
        raise ValueError(f"第 {getattr(node, 'lineno', '?')} 行需使用字面常量") from exc


def _pairs(call):
    out = {}
    for pair in call.keywords:
        if not pair.arg or pair.arg in out:
            raise ValueError("装饰器不接受展开或重复的命名参数")
        out[pair.arg] = pair.value
    return out


def _params(node):
    if node is None:
        return {}
    if not isinstance(node, ast.Dict) or len(node.keys) > 8:
        raise ValueError("parameters 需要不超过八个参数的字典")
    result = {}
    for key, value in zip(node.keys, node.values, strict=True):
        name = _literal(key)
        if (
            not isinstance(name, str)
            or not re.fullmatch("[a-z][a-z0-9_]{0,19}", name)
            or name in result
            or name == "window"
        ):
            raise ValueError("参数名无效或重复")
        if not (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Name)
            and value.func.id == "Parameter"
        ):
            raise ValueError("参数请直接用 Parameter 声明")
        spec = Parameter(
            *[_literal(x) for x in value.args], **{k: _literal(v) for k, v in _pairs(value).items()}
        )
        if not isinstance(spec.title, str) or type(spec.lag) is not bool:
            raise ValueError("参数名称或滞后标志类型无效")
        result[name] = spec.describe()
    return result


def parse(code, name):
    if not NAME.fullmatch(name):
        raise ValueError("因子标识格式不正确")
    tree = ast.parse(code, filename="factor_" + name + ".py")
    found = []
    imports = set()
    for item in tree.body:
        if (
            isinstance(item, ast.Expr)
            and isinstance(item.value, ast.Constant)
            and isinstance(item.value.value, str)
        ):
            continue
        if isinstance(item, ast.Import) and [(a.name, a.asname) for a in item.names] == [
            ("polars", "pl")
        ]:
            imports.add("pl")
            continue
        if isinstance(item, ast.ImportFrom) and not item.level:
            if item.module == "__future__" and [k.name for k in item.names] == ["annotations"]:
                continue
            if item.module == "quantminer.factors" and all(
                not k.asname and k.name in {"factor", "Parameter", *OPS} for k in item.names
            ):
                imports.update(k.name for k in item.names)
                continue
        if isinstance(item, ast.FunctionDef):
            found.append(item)
            continue
        raise ValueError(f"第 {item.lineno} 行有未登记的顶层语句，请参考草稿模板")
    if len(found) != 1 or len(found[0].decorator_list) != 1:
        raise ValueError("每份草稿需有一个 @factor 函数")
    fn = found[0]
    call = fn.decorator_list[0]
    if (
        not isinstance(call, ast.Call)
        or not isinstance(call.func, ast.Name)
        or call.func.id != "factor"
        or not {"factor", "pl"} <= imports
    ):
        raise ValueError("请导入 polars as pl 和 factor 并声明 @factor")
    fields = ["name", "title", "category", "inputs", "formula"]
    options = _pairs(call)
    first = dict(zip(fields, call.args))
    if (
        len(call.args) > 5
        or first.keys() & options.keys()
        or options.keys() - set(fields) - {"private", "parameters"}
    ):
        raise ValueError("@factor 元数据字段不正确")
    kwargs = {**first, **options}
    if not set(fields) <= kwargs.keys():
        raise ValueError("请声明标识、中文名、分类、输入和公式")
    values = {k: _literal(kwargs[k]) for k in fields}
    if name != values["name"] or name != fn.name:
        raise ValueError("文件名、函数名、@factor 标识需保持一致")
    if any(
        not isinstance(values[k], str) or not values[k].strip() or len(values[k]) > n
        for k, n in (("name", 48), ("title", 80), ("category", 64), ("formula", 1200))
    ):
        raise ValueError("名称、分类或公式需使用非空的有限长度文本")
    deps = values["inputs"]
    if (
        not isinstance(deps, (tuple, list))
        or not deps
        or not all(isinstance(c, str) and c in FIELDS for c in deps)
        or len(set(deps)) != len(deps)
    ):
        raise ValueError("存在未知、重复或缺失的输入字段")
    if "private" in kwargs and _literal(kwargs["private"]) is not True:
        raise ValueError("个人因子必须为私有")
    parameters = _params(kwargs.get("parameters"))
    if parameters and "Parameter" not in imports:
        raise ValueError("请从 quantminer.factors 导入 Parameter")
    args = fn.args
    if (
        [k.arg for k in args.args] != ["window"]
        or args.vararg
        or args.kwarg
        or args.posonlyargs
        or args.defaults
        or sorted(k.arg for k in args.kwonlyargs) != sorted(parameters)
        or any(v is not None for v in args.kw_defaults)
    ):
        raise ValueError("只接收 window 和已声明的仅关键字参数，默认值由 Parameter 管理")
    for part in ast.walk(fn):
        if isinstance(part, ast.Call) and isinstance(part.func, ast.Attribute):
            if part.func.attr in ("backward_fill", "reverse"):
                raise ValueError(f"第 {part.lineno} 行需核查未来数据引用")
            if (
                part.func.attr == "shift"
                and part.args
                and isinstance(part.args[0], ast.UnaryOp)
                and isinstance(part.args[0].op, ast.USub)
            ):
                raise ValueError(f"第 {part.lineno} 行有向未来取值的 shift")
    return {**values, "private": True, "parameters": parameters, "line": fn.lineno}


def approval(key):
    files = ["factor_check.py", "factors.py", "studio.py"]
    return digest(
        [
            key,
            pl.__version__,
            [sha(ROOT / "quantminer" / f) for f in files],
            sha(ROOT / "tools" / "factor.py"),
        ]
    )


def inspect_draft(name):
    if not NAME.fullmatch(name) or DRAFTS.is_symlink():
        raise ValueError("草稿路径无效")
    path = DRAFTS / ("factor_" + name + ".py")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        status = os.fstat(f.fileno())
        if not stat.S_ISREG(status.st_mode) or status.st_size > LIMIT or status.st_nlink != 1:
            raise ValueError("只接受普通草稿文件，大小不超过 64 KiB")
        raw = f.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("草稿过大")
    from hashlib import sha256

    key = sha256(raw).hexdigest()
    data = raw.decode("utf-8-sig")
    details = parse(data, name)
    target = RELEASED / path.name
    stamp = approval(key)
    receipt = read(CHECKED / (stamp + ".json"), {})
    ready = isinstance(receipt, dict) and receipt.get("approved") == stamp
    state = "checked" if ready else "draft"
    if target.is_symlink():
        raise ValueError("发布路径不能为链接")
    if target.is_file():
        state = (
            ("active" if name in REGISTRY else "installed") if sha(target) == key else "conflict"
        )
    elif name in REGISTRY:
        state = "conflict"
    return {
        **details,
        "path": "drafts/" + path.name,
        "sha": key,
        "state": state,
        "source": data,
        "checked": receipt.get("checked") if ready else None,
    }, raw


def discover():
    if DRAFTS.is_symlink():
        raise ValueError("不读取链接目录")
    result = []
    files = sorted(f for f in DRAFTS.glob("factor_*.py") if not f.is_symlink())
    budget = 420 * 1024
    for p in files[:100]:
        try:
            match = FILE.fullmatch(p.name)
            if not match:
                raise ValueError("文件名应为 factor_小写英文标识.py")
            item, _ = inspect_draft(match[1])
            budget -= len(item["source"].encode())
            if budget < 0:
                item.pop("source")
            result.append(item)
        except (
            SyntaxError,
            UnicodeError,
            OSError,
            RecursionError,
            TypeError,
            OverflowError,
            ValueError,
        ) as e:
            if isinstance(e, SyntaxError):
                msg = f"第 {e.lineno} 行，{e.msg}"
            elif isinstance(e, OSError):
                msg = "文件已变化，或当前不可读取"
            else:
                msg = str(e)[:180]
            result.append({"path": "drafts/" + p.name, "state": "invalid", "error": msg})
    return {"items": result, "total": len(files), "truncated": len(files) > len(result)}
