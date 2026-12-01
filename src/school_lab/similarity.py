import ast
import io
import tokenize
from collections import deque
from dataclasses import dataclass

from school_lab.analyzers import template_ranges


type Lines = tuple[int, int]
type FeatureIndex = dict[tuple[str, ...], Lines]

SKIPPED = {
    tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT,
    tokenize.DEDENT, tokenize.ENCODING, tokenize.ENDMARKER,
}


@dataclass
class Features:
    locations: FeatureIndex
    template: tuple[Lines, ...]
    status: str = "ok"
    reason: str | None = None


def token_features(source: str, excluded: set[int]) -> FeatureIndex:
    index: FeatureIndex = {}
    window: deque[tokenize.TokenInfo] = deque(maxlen=3)
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type in SKIPPED:
            continue
        if token.type == tokenize.ERRORTOKEN:
            raise ValueError(f"Недопустимый токен в строке {token.start[0]}")
        window.append(token)
        if len(window) == 3:
            start, end = window[0].start[0], token.end[0]
            if excluded.isdisjoint(range(start, end + 1)):
                key = tuple(f"{item.type}:{item.string}" for item in window)
                index.setdefault(key, (start, end))
    return index


class UnsupportedAST(ValueError):
    pass


def normalize_function(function: ast.FunctionDef) -> None:
    unsupported = (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp,
                   ast.Global, ast.Nonlocal, ast.ClassDef, ast.AsyncFunctionDef,
                   ast.Import, ast.ImportFrom, ast.Match, ast.ExceptHandler)
    body = ast.Module(body=function.body, type_ignores=[])
    nodes = list(ast.walk(body))
    if any(isinstance(node, (ast.FunctionDef, *unsupported)) for node in nodes):
        raise UnsupportedAST("Для этой конструкции требуется отдельная обработка областей видимости")
    if function.decorator_list or function.type_params:
        raise UnsupportedAST("Декораторы и параметры типов вне поддерживаемого подмножества")
    args = function.args
    arguments = [*args.posonlyargs, *args.args, *args.kwonlyargs]
    arguments.extend(arg for arg in (args.vararg, args.kwarg) if arg is not None)
    local = {arg.arg for arg in arguments}
    local.update(node.id for node in nodes if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store))
    if any(isinstance(node, ast.Name) and node.id == function.name for node in nodes):
        raise UnsupportedAST("Ссылки на имя самой функции не поддерживаются")
    names = [node for node in nodes if isinstance(node, ast.Name) and node.id in local]
    mapping: dict[str, str] = {}
    for node in sorted([*arguments, *names], key=lambda item: (item.lineno, item.col_offset)):
        name = node.arg if isinstance(node, ast.arg) else node.id
        canonical = mapping.setdefault(name, f"@{len(mapping)}")
        if isinstance(node, ast.arg):
            node.arg = canonical
        else:
            node.id = canonical
    function.name = "@function"


def ast_features(tree: ast.Module, excluded: set[int]) -> FeatureIndex:
    body = [node for node in tree.body
            if not all(line in excluded for line in range(node.lineno, node.end_lineno + 1))]
    if not body:
        return {}
    if len(body) != 1 or not isinstance(body[0], ast.FunctionDef):
        raise UnsupportedAST("Поддерживается одна синхронная функция после исключения шаблона")
    function = body[0]
    normalize_function(function)
    index: FeatureIndex = {}
    for node in ast.walk(function):
        if isinstance(node, (ast.stmt, ast.expr)):
            start, end = node.lineno, node.end_lineno
            if excluded.isdisjoint(range(start, end + 1)):
                key = (ast.dump(node, include_attributes=False),)
                index.setdefault(key, (start, end))
    return index


def extract_features(source: str, template: str, method: str) -> Features:
    if method not in {"token", "ast"}:
        raise ValueError("Неизвестный метод сравнения")
    ranges = template_ranges(source, template)
    excluded = {line for start, end in ranges for line in range(start, end + 1)}
    try:
        tree = ast.parse(source)
        locations = token_features(source, excluded) if method == "token" else ast_features(tree, excluded)
    except UnsupportedAST as exc:
        return Features({}, ranges, "unsupported_ast", str(exc))
    except (SyntaxError, ValueError, tokenize.TokenError, RecursionError, OverflowError) as exc:
        return Features({}, ranges, "invalid_source", str(exc))
    return Features(locations, ranges)


@dataclass(frozen=True)
class Match:
    feature: tuple[str, ...]
    left_lines: Lines
    right_lines: Lines


@dataclass(frozen=True)
class Comparison:
    score: float | None
    status: str
    left_template: tuple[Lines, ...]
    right_template: tuple[Lines, ...]
    evidence: tuple[Match, ...]
    reason: str | None = None


def compare(left: Features, right: Features) -> Comparison:
    for side in (left, right):
        if side.status != "ok":
            return Comparison(None, side.status, left.template, right.template, (), side.reason)
    common = left.locations.keys() & right.locations.keys()
    union_size = len(left.locations) + len(right.locations) - len(common)
    if not union_size:
        return Comparison(None, "insufficient_data", left.template, right.template, ())
    evidence = tuple(Match(key, left.locations[key], right.locations[key]) for key in sorted(common)[:3])
    return Comparison(len(common) / union_size, "ok", left.template, right.template, evidence)
