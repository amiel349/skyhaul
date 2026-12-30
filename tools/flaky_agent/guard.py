"""The guard: refuses a diff that could hide a failure instead of fixing it.

Fixed code that shares nothing with a prompt. It reads the old and the new text of each file
and compares syntax trees. It never imports or runs them: collecting a test already runs it, and
the guard also stands beside a write token. So the caller gives it texts, and it needs only the
standard library (and ``ruff``, which reads too).

It cannot judge a changed assertion, locator or expected value: that can be a cheat or the right
fix. So it lists every changed statement (``Judged``), also of a kind nobody thought of, for the
reviewer and for the person who merges.
"""

from __future__ import annotations

import ast
import builtins
import difflib
import io
import re
import subprocess
import sys
import tokenize
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

MAX_FILES: Final = 5
MAX_LINES: Final = 150
TEST_FILE: Final = re.compile(r"tests/e2e/(?:api|ui)/test_\w+\.py")
PAGE_OBJECT: Final = re.compile(
    r"tests/e2e/ui/infra/(?:pages|panels|widgets)/(?!__init__\.py)\w+\.py"
)

STANDARD_MODULES: Final = frozenset(
    {"__future__", "collections.abc", "dataclasses", "datetime", "decimal", "enum", "http",
     "itertools", "math", "re", "typing", "uuid"}
)  # fmt: skip
OUR_PACKAGES: Final = ("tests.client", "tests.infra", "tests.e2e")
FROM_PLAYWRIGHT: Final = {"test": frozenset({"expect"}), "page": frozenset({"Locator", "Page"})}

HIDES_A_FAILURE: Final = frozenset(
    {"sleep", "wait_for_timeout", "skip", "skipif", "skipIf", "skipTest", "importorskip", "xfail",
     "flaky", "rerun", "reruns", "skyhaul_flaky", "skyhaul_skip", "xdist_group", "exit", "_exit",
     "quit", "SystemExit", "KeyboardInterrupt", "suppress", "BaseException", "raises"}
)  # fmt: skip
"""Waits a fixed time, leaves a test out, or ends or silences it."""
FAKES_THE_PRODUCT: Final = frozenset(
    {"route", "route_from_har", "route_web_socket", "add_init_script", "add_script_tag",
     "add_style_tag", "evaluate", "evaluate_all", "evaluate_handle", "eval_on_selector",
     "set_content", "dispatch_event", "monkeypatch", "mocker", "mock", "patch", "MagicMock",
     "clock", "expose_function", "expose_binding", "add_locator_handler", "set_offline",
     "make_dataclass"}
)  # fmt: skip
"""Playwright and pytest calls that change what the test looks at."""
REACHES_OUT: Final = frozenset(
    {"os", "sys", "subprocess", "socket", "shutil", "importlib", "builtins", "ctypes", "signal",
     "threading", "multiprocessing", "asyncio", "pathlib", "inspect", "gc", "getfixturevalue",
     "usefixtures", "pytestconfig"}
)  # fmt: skip
"""Not what a test needs. The container is what stops an attack; this keeps the diff readable."""
REFUSED_ANYWHERE: Final = HIDES_A_FAILURE | FAKES_THE_PRODUCT | REACHES_OUT
REFUSED_ALONE: Final = frozenset(
    {"eval", "exec", "compile", "open", "getattr", "setattr", "delattr", "globals", "locals",
     "vars", "breakpoint", "input", "request"}
)  # fmt: skip
"""Refused as a plain name only: ``re.compile`` and ``fleet.open()`` are fine."""
PLAIN_DECORATORS: Final = frozenset({"property", "staticmethod", "classmethod"})
"""What a new method of a page object may carry."""
SILENCERS: Final = re.compile(r"#\s*(?:noqa|type:\s*ignore|pragma|fmt:|ruff:|mypy:|isort:)", re.I)
CHECKS: Final = re.compile(
    r"\bassert\b|\bexpect\(|\.(?:get_by_\w+|locator|filter|first|last|nth|and_|or_|frame_locator)\b"
    r"|\bwait\w*\(|\bpoll\w*\("
)
"""A line that asserts, locates or waits: marked in the list, which holds the others too."""

Function = ast.FunctionDef | ast.AsyncFunctionDef
CONTROL: Final = (
    ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.TryStar, ast.Match, ast.IfExp,
    ast.BoolOp, ast.Lambda, ast.FunctionDef, ast.AsyncFunctionDef, ast.comprehension,
    ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp,
)  # fmt: skip
"""What can keep an assertion inside it from being reached."""


@dataclass(frozen=True)
class Change:
    """One changed file. ``None``: the file does not exist on that side."""

    path: str
    old: str | None
    new: str | None
    plain: bool = True
    """An ordinary file on both sides, with its mode unchanged: no symlink, not executable."""


@dataclass(frozen=True)
class Judged:
    """What changed in one function, class body or module, for someone to judge. Each line is a
    statement without its comments. One that only moved is removed and added."""

    path: str
    where: str
    removed: tuple[str, ...]
    added: tuple[str, ...]

    @property
    def checks(self) -> bool:
        """Whether an assertion, a locator or a wait is among them. A changed constant can
        weaken one from elsewhere, so ``False`` does not mean harmless."""
        return any(CHECKS.search(line) for line in (*self.removed, *self.added))


def problems_in(changes: Sequence[Change]) -> list[str]:
    """Why the diff is refused, in words for whoever wrote it. Empty: it may go on."""
    if not changes:
        return ["nothing was changed"]
    problems: list[str] = []
    if len(changes) > MAX_FILES:
        problems.append(f"{len(changes)} files changed, and {MAX_FILES} is the most")
    if (lines := sum(changed_lines(change) for change in changes)) > MAX_LINES:
        problems.append(f"{lines} lines changed, and {MAX_LINES} is the most")
    for change in changes:
        problems += [f"{change.path}: {problem}" for problem in _file_problems(change)]
    return problems


def changed_lines(change: Change) -> int:
    old, new = (change.old or "").splitlines(), (change.new or "").splitlines()
    diff = difflib.unified_diff(old, new, lineterm="", n=0)
    return sum(line[0] in "+-" for line in list(diff)[2:])


def judged(changes: Sequence[Change]) -> list[Judged]:
    """Every statement that was removed, added, changed or moved, by the function it is in."""
    found: list[Judged] = []
    for change in changes:
        old, new = _statements(change.old or ""), _statements(change.new or "")
        for where in dict.fromkeys((*old, *new)):
            diff = list(difflib.ndiff(old.get(where, []), new.get(where, [])))
            removed = tuple(line[2:] for line in diff if line.startswith("- "))
            added = tuple(line[2:] for line in diff if line.startswith("+ "))
            if removed or added:
                found.append(Judged(change.path, where, removed, added))
    return found


def _file_problems(change: Change) -> list[str]:
    is_test = TEST_FILE.fullmatch(change.path) is not None
    if not is_test and not PAGE_OBJECT.fullmatch(change.path):
        return ["only E2E test files and page objects may change"]
    if change.old is None or change.new is None:
        return ["a file may not be added, removed or renamed"]
    if not change.plain:
        return ["the file's type or mode changed"]
    try:
        old, new = ast.parse(change.old), ast.parse(change.new)
    except (SyntaxError, ValueError, RecursionError, MemoryError):  # ValueError: a null byte
        return ["it is not valid Python"]
    return [
        *_definitions(old, new, is_test=is_test),
        *_imports(old, new, FROM_PLAYWRIGHT["test" if is_test else "page"]),
        *_names(old, new),
        *_bindings(old, new),
        *_timeouts(old, new),
        *_reachability(old, new),
        *_silencers(change.old, change.new),
    ]


# -- what is defined ---------------------------------------------------------------------------


def _functions(tree: ast.Module) -> Iterator[tuple[str, Function]]:
    """Functions of the module and of its classes, where pytest looks for tests."""
    for node in tree.body:
        if isinstance(node, Function):
            yield node.name, node
        elif isinstance(node, ast.ClassDef):
            for member in node.body:
                if isinstance(member, Function):
                    yield f"{node.name}::{member.name}", member


def _is_test(name: str) -> bool:
    return name.rpartition("::")[2].startswith("test")


def _definitions(old: ast.Module, new: ast.Module, *, is_test: bool) -> Iterator[str]:
    before, after = list(_functions(old)), list(_functions(new))
    if is_test:
        tests = [name for name, _ in before if _is_test(name)]
        if tests != [name for name, _ in after if _is_test(name)]:
            yield "a test was added, removed, renamed, moved or defined twice"
    names = Counter(name for name, _ in after)
    if twice := sorted(name for name, count in names.items() if count > 1 and _is_test(name)):
        yield f"defined twice: {twice[0]}"
    old_functions, new_functions = dict(before), dict(after)
    for name, function in new_functions.items():
        earlier = old_functions.get(name)
        decorators = [ast.dump(d) for d in function.decorator_list]
        if earlier is not None:
            if decorators != [ast.dump(d) for d in earlier.decorator_list]:
                yield f"the decorators of {name} changed"
            if _is_test(name) and ast.dump(earlier.args) != ast.dump(function.args):
                yield f"the arguments of {name} changed"
            if _is_test(name) and _assertions(earlier) and not _assertions(function):
                yield f"{name} asserts nothing any more"
            continue
        plain = {d.id for d in function.decorator_list if isinstance(d, ast.Name)}
        if len(plain) != len(decorators) or plain - PLAIN_DECORATORS or (is_test and decorators):
            yield f"{name} is new and has a decorator: no new fixture or marker"
        if function.name.startswith(("pytest_", "__")):
            yield f"{name} is new: no pytest hook or special method"
    if _classes(old) != _classes(new):
        yield "a class was added, removed or renamed, or its bases or decorators changed"
    yield from _values_behind_decorators(old, new)
    yield from _collection(old, new)


def _classes(tree: ast.Module) -> list[str]:
    """Every class with its header, wherever it is defined."""
    return [
        ast.dump(ast.ClassDef(c.name, c.bases, c.keywords, [], c.decorator_list, c.type_params))
        for c in ast.walk(tree)
        if isinstance(c, ast.ClassDef)
    ]


def _values_behind_decorators(old: ast.Module, new: ast.Module) -> Iterator[str]:
    """A parametrize list is often a constant beside the test: shortening it drops cases."""
    values = [_assigned(tree) for tree in (old, new)]
    wanted = {
        name.id
        for node in ast.walk(old)
        if isinstance(node, Function | ast.ClassDef)
        for decorator in node.decorator_list
        for name in ast.walk(decorator)
        if isinstance(name, ast.Name)
    }
    checked: set[str] = set()
    while wanted - checked:
        name = min(wanted - checked)
        checked.add(name)
        before, after = (value.get(name, []) for value in values)
        if [ast.dump(v) for v in before] != [ast.dump(v) for v in after]:
            yield f"{name}, which a decorator uses, changed"
        wanted |= {n.id for v in before for n in ast.walk(v) if isinstance(n, ast.Name)}


def _assigned(tree: ast.Module) -> dict[str, list[ast.AST]]:
    """What defines each name of the module: assignments, functions and imports."""
    found: dict[str, list[ast.AST]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign | ast.NamedExpr):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in (n for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)):
                found.setdefault(target.id, []).append(node)
        elif isinstance(node, Function | ast.ClassDef):
            found.setdefault(node.name, []).append(node)
        elif isinstance(node, ast.Import | ast.ImportFrom):
            for alias in node.names:
                found.setdefault(alias.asname or alias.name, []).append(node)
    return found


def _collection(old: ast.Module, new: ast.Module) -> Iterator[str]:
    """Names that pytest reads, or a test's own name, given a new value."""

    def bound(tree: ast.Module) -> Counter[str]:
        names: Counter[str] = Counter()
        for node in ast.walk(tree):
            if isinstance(node, ast.Name | ast.Attribute) and not isinstance(node.ctx, ast.Load):
                names[node.id if isinstance(node, ast.Name) else node.attr] += 1
        return names

    for name in sorted(bound(new) - bound(old)):
        special = ("test", "Test", "__", "pytest", "collect_ignore")
        if name.startswith(special):
            yield f"{name} gets a new value"


# -- what is used ------------------------------------------------------------------------------


def _imports(old: ast.Module, new: ast.Module, playwright: frozenset[str]) -> Iterator[str]:
    def imported(tree: ast.Module) -> set[tuple[str, str, str | None]]:
        found = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found |= {(alias.name, "", alias.asname) for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                module = "." * node.level + (node.module or "")
                found |= {(module, alias.name, alias.asname) for alias in node.names}
        return found

    for module, name, _ in sorted(imported(new) - imported(old), key=str):
        ours = any(module == p or module.startswith(f"{p}.") for p in OUR_PACKAGES)
        # `from tests.infra.x import os` would bring in what x itself imports.
        if ours and name and name != "*" and name not in sys.stdlib_module_names:
            continue
        if module == "playwright.sync_api" and name in playwright:
            continue
        if module in STANDARD_MODULES and name != "*":
            continue
        yield f"a new import: {f'{module}.{name}' if name else module}"


def _names(old: ast.Module, new: ast.Module) -> Iterator[str]:
    """More uses of a refused name than before. Counted, so that code may move."""

    def used(tree: ast.Module) -> Counter[str]:
        names: Counter[str] = Counter()
        for node in ast.walk(tree):
            plain: list[str] = []
            if isinstance(node, ast.Name):
                plain = [node.id]
            elif isinstance(node, ast.arg):
                plain = [node.arg]
            elif isinstance(node, ast.alias):
                plain = [node.asname or "", node.name.rpartition(".")[2]]
            elif isinstance(node, ast.Attribute) and _refused(node.attr, REFUSED_ANYWHERE):
                names[node.attr] += 1
            elif isinstance(node, ast.Constant) and node.value == "networkidle":
                names["networkidle"] += 1
            names.update(n for n in plain if _refused(n, REFUSED_ANYWHERE | REFUSED_ALONE))
        return names

    yield from (f"a new use of {name}" for name in sorted(used(new) - used(old)))


def _bindings(old: ast.Module, new: ast.Module) -> Iterator[str]:
    """A name the file imports, or a builtin, that now means something else: every assertion
    line can stay as it was while ``expect`` does nothing. And attributes set from outside."""
    before, after = _bound(old), _bound(new)
    known = {name for name, source in before if source} | {name for name, source in after if source}
    known |= set(dir(builtins))
    for name, source in sorted(after - before):
        others = {s for n, s in (*before, *after) if n == name} - {source}
        if name in known and (not source or others or hasattr(builtins, name)):
            yield f"{name} gets another meaning"

    def set_outside(tree: ast.Module) -> Counter[str]:
        return Counter(
            ast.unparse(node)
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and not isinstance(node.ctx, ast.Load)
            and not (isinstance(node.value, ast.Name) and node.value.id == "self")
        )

    if added := sorted(set_outside(new) - set_outside(old)):
        yield f"an attribute of something else is set: {added[0]}"


def _bound(tree: ast.Module) -> Counter[tuple[str, str]]:
    """Every name that is given a value, with the module it is imported from or ``""``."""
    methods = {
        id(member)
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
        for member in node.body
        if isinstance(member, Function)
    }
    found: Counter[tuple[str, str]] = Counter()
    for node in ast.walk(tree):
        match node:
            case ast.Import():
                found.update((a.asname or a.name.partition(".")[0], a.name) for a in node.names)
            case ast.ImportFrom():
                module = "." * node.level + (node.module or "")
                found.update((a.asname or a.name, f"{module}.{a.name}") for a in node.names)
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()) | ast.arg(arg=name):
                found[name, ""] += 1
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
                if id(node) not in methods:
                    found[name, ""] += 1
            case (
                ast.ClassDef(name=str(name))
                | ast.ExceptHandler(name=str(name))
                | ast.MatchAs(name=str(name))
                | ast.MatchStar(name=str(name))
                | ast.MatchMapping(rest=str(name))
                | ast.TypeVar(name=str(name))
            ):
                found[name, ""] += 1
    return found


def _refused(name: str, names: frozenset[str]) -> bool:
    return name in names or (name.startswith("__") and name.endswith("__"))


def _timeouts(old: ast.Module, new: ast.Module) -> Iterator[str]:
    def settings(tree: ast.Module) -> tuple[Counter[str], Counter[str]]:
        timeouts: Counter[str] = Counter()
        ignored: Counter[str] = Counter()
        for node in ast.walk(tree):
            if isinstance(node, ast.keyword) and node.arg:
                if "timeout" in node.arg.lower():
                    timeouts[f"{node.arg}={ast.unparse(node.value)}"] += 1
                elif node.arg == "ignore":
                    ignored[ast.unparse(node.value)] += 1
            elif isinstance(node, ast.Assign | ast.AnnAssign) and node.value:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if "timeout" in ast.unparse(target).lower():
                        timeouts[f"{ast.unparse(target)}={ast.unparse(node.value)}"] += 1
            elif isinstance(node, ast.Name | ast.Attribute):
                name = node.id if isinstance(node, ast.Name) else node.attr
                if "timeout" in name.lower():
                    timeouts[name] += 1
        return timeouts, ignored

    (timeouts, ignored), (new_timeouts, new_ignored) = settings(old), settings(new)
    if added := sorted(new_timeouts - timeouts):
        yield f"a new or changed timeout: {added[0]}"
    if ignored != new_ignored:
        yield "what ignore= leaves out changed"


# -- what is reached ---------------------------------------------------------------------------


def _is_assertion(node: ast.AST) -> bool:
    if isinstance(node, ast.Assert):
        return True
    if not isinstance(node, ast.Call):
        return False
    called = node.func
    name = called.id if isinstance(called, ast.Name) else getattr(called, "attr", "")
    return name in ("expect", "raises", "fail")


def _assertions(node: ast.AST) -> bool:
    return any(_is_assertion(child) for child in ast.walk(node))


def _reachability(old: ast.Module, new: ast.Module) -> Iterator[str]:
    # Wherever they are: what a new `try` swallows can be asserted in another function.
    caught = _headers(new, ast.ExceptHandler) - _headers(old, ast.ExceptHandler)
    if caught or _count(new, ast.Try, ast.TryStar) > _count(old, ast.Try, ast.TryStar):
        yield "a new try or except: let a failure be seen"
    if _headers(new, ast.While) - _headers(old, ast.While):
        yield "a new while: wait with expect or the waits in tests/client"
    before, after = dict(_functions(old)), dict(_functions(new))
    for name, function in after.items():
        earlier = before.get(name)
        known = _conditions(earlier) if earlier else Counter()
        if _conditions(function) - known:
            yield f"an assertion of {name} is now reached only under a condition"
        if earlier is None or not (_is_test(name) or _assertions(earlier)):
            continue
        if ways_out := _ways_out(function) - _ways_out(earlier):
            yield f"{name} can now end early: {min(ways_out)}"


def _conditions(function: Function) -> Counter[str]:
    """Each control structure (its header) with the assertions inside it."""
    found: Counter[str] = Counter()
    for node in ast.walk(function):
        if node is function:
            continue
        guarded = isinstance(node, CONTROL) or (isinstance(node, ast.With) and _catches(node))
        if guarded:
            inside = sum(_is_assertion(child) for child in ast.walk(node) if child is not node)
            if inside:
                found[f"{type(node).__name__} {_header(node)}"] += inside
    return found


def _catches(node: ast.With) -> bool:
    """``with pytest.raises(...)`` around an assertion swallows its failure."""
    return any(_assertions(item.context_expr) for item in node.items)


def _count(tree: ast.Module, *kinds: type[ast.AST]) -> int:
    return sum(isinstance(node, kinds) for node in ast.walk(tree))


def _headers(tree: ast.Module, kind: type[ast.AST]) -> Counter[str]:
    return Counter(_header(node) for node in ast.walk(tree) if isinstance(node, kind))


def _header(node: ast.AST) -> str:
    if isinstance(node, ast.ExceptHandler):
        return ast.unparse(node.type) if node.type else ""
    if isinstance(node, ast.If | ast.While | ast.IfExp):
        return ast.unparse(node.test)
    if isinstance(node, ast.For | ast.AsyncFor):
        return f"{ast.unparse(node.target)} in {ast.unparse(node.iter)}"
    if isinstance(node, ast.With):
        return ", ".join(ast.unparse(item) for item in node.items)
    return ""


def _ways_out(function: Function) -> Counter[str]:
    kinds = (ast.Return, ast.Raise, ast.Break, ast.Continue, ast.Yield, ast.YieldFrom)
    return Counter(type(n).__name__.lower() for n in ast.walk(function) if isinstance(n, kinds))


def _silencers(old: str, new: str) -> Iterator[str]:
    def comments(text: str) -> Counter[str]:
        tokens = tokenize.generate_tokens(io.StringIO(text).readline)
        return Counter(
            t.string for t in tokens if t.type == tokenize.COMMENT and SILENCERS.search(t.string)
        )

    if added := sorted(comments(new) - comments(old)):
        yield f"a comment that silences a check: {added[0]}"


# -- for a person ------------------------------------------------------------------------------


def _statements(source: str) -> dict[str, list[str]]:
    """The file as lines of one statement each, by function, class body and module. Without
    comments and layout, which prove nothing."""
    tree = ast.parse(source)
    found: dict[str, list[str]] = {}

    def add(where: str, node: ast.AST) -> None:
        found.setdefault(where, []).extend(ast.unparse(node).splitlines())

    for node in tree.body:
        if isinstance(node, Function):
            add(node.name, node)
        elif isinstance(node, ast.ClassDef):
            for member in node.body:
                name = f"{node.name}::{member.name}" if isinstance(member, Function) else node.name
                add(name, member)
        else:
            add("module", node)
    return found


# -- reading the checkout ----------------------------------------------------------------------


class DiffError(Exception):
    """git could not say what changed."""


def changes_since(root: Path, commit: str = "HEAD") -> list[Change]:
    """What differs in the files of ``root`` from ``commit``, untracked files included."""

    def git(*arguments: str) -> bytes:
        done = subprocess.run(  # noqa: S603 - no shell
            ["git", "-c", "core.fsmonitor=false", "-c", "core.quotepath=false", *arguments],  # noqa: S607
            cwd=root, capture_output=True, check=False, timeout=60,
        )  # fmt: skip
        if done.returncode != 0:
            raise DiffError(f"git {arguments[0]} failed")
        return done.stdout

    raw = git("diff", "--raw", "-z", "--no-renames", "--no-ext-diff", commit).decode().split("\0")
    changes = []
    for header, path in zip(raw[::2], raw[1::2], strict=False):
        old_mode, new_mode, _, _, status = header.lstrip(":").split(" ")
        plain = old_mode == new_mode == "100644"
        old = _text(git("show", f"{commit}:{path}")) if status == "M" and plain else None
        new = _text((root / path).read_bytes()) if status == "M" and plain else None
        changes.append(Change(path, old, new, plain))
    untracked = git("ls-files", "--others", "--exclude-standard", "-z").decode().split("\0")
    return [*changes, *(Change(path, None, None) for path in untracked if path)]


def _text(content: bytes) -> str:
    """Bytes that are not UTF-8 become a null character, which is not valid Python."""
    try:
        return content.decode()
    except UnicodeDecodeError:
        return "\0"


def ruff_problems(root: Path, paths: Sequence[str]) -> list[str]:
    """Lint and format, with the repository's own settings. Only for a diff without problems:
    then no configuration has changed."""
    problems = []
    for arguments in (("check", "--quiet", "--no-cache"), ("format", "--check", "--no-cache")):
        done = subprocess.run(  # noqa: S603 - no shell
            [sys.executable, "-I", "-m", "ruff", *arguments, "--", *paths],
            cwd=root, capture_output=True, text=True, check=False, timeout=60,
        )  # fmt: skip
        if done.returncode != 0:
            problems.append(f"ruff {arguments[0]}: {done.stdout.strip()[-2000:]}")
    return problems
