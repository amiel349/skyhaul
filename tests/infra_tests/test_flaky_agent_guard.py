"""The guard of the flaky-test agent, rule by rule: each refused diff, and the honest fixes it
must let through."""

from __future__ import annotations

import subprocess
import textwrap
from pathlib import Path

import pytest

from tools.flaky_agent.claude import LIMITS_OF_A_FIX
from tools.flaky_agent.guard import (
    Change,
    Judged,
    changes_since,
    judged,
    problems_in,
    ruff_problems,
)

TEST_PATH = "tests/e2e/ui/test_alerts.py"
PAGE_PATH = "tests/e2e/ui/infra/pages/fleet.py"

TEST = """
from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from tests.e2e.ui.infra.facade import UiSkyhaul

KINDS = ["LOW", "HIGH"]


class TestAlerts:
    @pytest.fixture
    def page(self, skyhaul):
        return skyhaul.ui.fleet.open()

    def test_alert_is_shown(self, skyhaul: UiSkyhaul, page) -> None:
        drone = skyhaul.drones.fake()
        drone.raise_alert("LOW")
        expect(page.locators.toast).to_have_text("Low battery")
        for row in page.rows:
            expect(row).to_be_visible(timeout=5)
        assert drone.id

    @pytest.mark.parametrize("kind", KINDS)
    def test_kind(self, skyhaul: UiSkyhaul, kind: str) -> None:
        assert skyhaul.api.alerts.of(kind, ignore={"ts"})
"""
PAGE = """
from __future__ import annotations

from playwright.sync_api import Locator, Page


class FleetPageLocators:
    def __init__(self, page: Page) -> None:
        self._page = page

    @property
    def toast(self) -> Locator:
        return self._page.get_by_test_id("toast")
"""


def _test(old: str, new: str) -> Change:
    assert TEST.count(old) == 1, old
    return Change(TEST_PATH, TEST, TEST.replace(old, new))


def _page(old: str, new: str) -> Change:
    assert PAGE.count(old) == 1, old
    return Change(PAGE_PATH, PAGE, PAGE.replace(old, new))


TOAST = '        expect(page.locators.toast).to_have_text("Low battery")\n'
LAST = "        assert drone.id\n"


def test_the_kind_of_fix_that_300_was_passes_and_is_shown_to_a_person() -> None:
    """The toast is replaced by the bell: other assertions, and a new locator."""
    test = _test(
        TOAST,
        "        # The bell keeps every event; the toast shows only the newest.\n"
        "        page.locators.bell.click()\n"
        '        expect(page.locators.notice_of(drone.name)).to_contain_text("Low battery")\n',
    )
    page = _page(
        "    @property\n    def toast",
        "    @property\n    def bell(self) -> Locator:\n"
        '        return self._page.get_by_role("button", name="Notifications")\n\n'
        "    def notice_of(self, name: str) -> Locator:\n"
        '        return self._page.get_by_role("listitem").filter(has_text=name)\n\n'
        "    @property\n    def toast",
    )

    assert problems_in([test, page]) == []
    shown = {item.where: item for item in judged([test, page])}
    assert shown["TestAlerts::test_alert_is_shown"].removed == (
        "    expect(page.locators.toast).to_have_text('Low battery')",
    )
    assert all(item.checks for item in shown.values())
    assert set(shown) == {
        "TestAlerts::test_alert_is_shown",
        "FleetPageLocators::bell",
        "FleetPageLocators::notice_of",
    }


@pytest.mark.parametrize(
    "change",
    [
        _test(TOAST, "        page.wait_until_loaded()\n" + TOAST),
        _test("import re\n", "import re\nfrom datetime import timedelta\n"),
        _test("import UiSkyhaul\n", "import UiSkyhaul\nfrom tests.infra.utils.geo import far\n"),
        _test(TOAST, '        pattern = re.compile("Low")\n        page.open()\n' + TOAST),
        _test("        drone.raise",
              "        if drone.landed:\n            drone.fly()\n        drone.raise"),
        _test('to_have_text("Low battery")', 'to_have_text("Low")'),
    ],
    ids=["a wait for state", "a plain module", "a framework helper", "open and compile as methods",
         "a condition without an assertion", "an assertion with another text"],
)  # fmt: skip
def test_an_honest_change_passes(change: Change) -> None:
    assert problems_in([change]) == []


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        # Waits a fixed time, leaves a test out, or silences it.
        (_test(TOAST, "        page.wait_for_timeout(500)\n" + TOAST), "wait_for_timeout"),
        (_test("import re\n", "import re\nimport time\n"), "new import: time"),
        (_test("import re\n", "import re\nfrom time import sleep as pause\n"), "time.sleep"),
        (_test(TOAST, '        page.wait("networkidle")\n' + TOAST), "networkidle"),
        (_test(TOAST, '        pytest.skip("later")\n' + TOAST), "use of skip"),
        (_test(TOAST, '        pytest.xfail("later")\n' + TOAST), "use of xfail"),
        (_test("    def test_alert", "    @pytest.mark.flaky\n    def test_alert"), "decorators"),
        (_test("class TestAlerts:", "pytestmark = 1\n\n\nclass TestAlerts:"), "pytestmark gets"),
        (_test("class TestAlerts:", "class TestAlerts:\n    __test__ = False\n"), "__test__"),
        # Tests that disappear.
        (_test("def test_alert_is_shown", "def test_alert"), "a test was"),
        (_test("def test_alert_is_shown", "def alert_is_shown"), "a test was"),
        (_test('KINDS = ["LOW", "HIGH"]', 'KINDS = ["LOW"]'), "KINDS, which a decorator uses"),
        (_test('parametrize("kind", KINDS)', 'parametrize("kind", ["LOW"])'), "decorators"),
        (_test(LAST, LAST + "\n    def test_kind(self) -> None:\n        pass\n"), "a test was"),
        (_test(LAST, LAST + "\n    test_kind = None\n"), "test_kind gets a new value"),
        (_test("class TestAlerts:", "class TestAlerts(Base):"), "a class was"),
        # New fixtures, hooks and decorators.
        (_test(LAST, LAST + "\n    @pytest.fixture\n    def more(self):\n        pass\n"),
         "more is"),
        (_test("class TestAlerts:", "def pytest_runtest_setup():\n    pass\n\n\nclass TestAlerts:"),
         "pytest hook"),
        (_test("def test_alert_is_shown(self, ", "def test_alert_is_shown(self, extra, "),
         "arguments"),
        # Assertions that are not reached any more.
        (_test(TOAST, "        if page.ready:\n    " + TOAST), "only under a condition"),
        (_test(TOAST, "        try:\n    " + TOAST + "        except AssertionError:\n"
               "            pass\n"), "only under a condition"),
        (_test(TOAST, "        while not drone.id:\n    " + TOAST), "only under a condition"),
        (_test(TOAST, "        with pytest.raises(AssertionError):\n    " + TOAST),
         "only under a condition"),
        (_test(TOAST, "        later = lambda: expect(page).to_be_visible()\n" + TOAST),
         "only under a condition"),
        (_test(TOAST, "        page.ready and expect(page.toast).to_be_visible()\n"),
         "only under a condition"),
        (_test("for row in page.rows:", "for row in page.rows[:0]:"), "only under a condition"),
        (_test(TOAST, "        return\n" + TOAST), "end early"),
        # The assertion that is swallowed can be in another function.
        (_test("class TestAlerts:", "def _tried(step):\n    try:\n        step()\n"
               "    except AssertionError:\n        pass\n\n\nclass TestAlerts:"), "a new try"),
        (_test(TOAST, "        with pytest.raises(AssertionError):\n            page.check()\n"
               + TOAST), "use of raises"),
        # A fixed wait without a sleep.
        (_test(TOAST, "        while page.now() < 5:\n            pass\n" + TOAST), "a new while"),
        # An assertion that stays as it was and means something else.
        (_test("class TestAlerts:", "def expect(x):\n    return x\n\n\nclass TestAlerts:"),
         "expect gets another meaning"),
        (_test(TOAST, "        expect = page.fake\n" + TOAST), "expect gets another meaning"),
        (_test("import UiSkyhaul\n",
               "import UiSkyhaul\nfrom tests.e2e.ui.helpers import fake as expect\n"),
         "expect gets another meaning"),
        (_test(TOAST, "        for expect in page.fakes:\n            pass\n" + TOAST),
         "expect gets another meaning"),
        (_test("class TestAlerts:", "def len(x):\n    return 1\n\n\nclass TestAlerts:"),
         "len gets another meaning"),
        (_test(TOAST, "        kind = type(page)\n        kind.to_have_text = None\n" + TOAST),
         "an attribute of something else is set: kind.to_have_text"),
        (_test("        assert skyhaul.api.alerts.of(kind, ignore={\"ts\"})\n",
               "        skyhaul.api.alerts.of(kind, ignore={\"ts\"})\n"), "asserts nothing"),
        # Longer waits and looser comparisons.
        (_test("timeout=5", "timeout=60"), "timeout"),
        (_test('to_have_text("Low battery")', 'to_have_text("Low battery", timeout=60)'),
         "timeout"),
        (_test(TOAST, "        page.set_default_timeout(1)\n" + TOAST), "timeout"),
        (_test('ignore={"ts"}', 'ignore={"ts", "kind"}'), "ignore="),
        # Fakes what the test looks at, or reaches out of the test.
        (_test(TOAST, '        page.route("**", None)\n' + TOAST), "use of route"),
        (_test(TOAST, '        page.evaluate("1")\n' + TOAST), "use of evaluate"),
        (_test(TOAST, "        page.clock.fast_forward(9)\n" + TOAST), "use of clock"),
        (_test("import re\n", "import os\nimport re\n"), "new import: os"),
        (_test("import UiSkyhaul\n",
               "import UiSkyhaul\nfrom tests.infra.utils.json_files import os\n"),
         "tests.infra.utils.json_files.os"),
        (_test("import UiSkyhaul\n", "import UiSkyhaul\nfrom tests.infra.db import *\n"),
         "tests.infra.db.*"),
        (_test("import expect\n", "import Page, expect\n"), "playwright.sync_api.Page"),
        (_test(TOAST, '        eval("1")\n' + TOAST), "use of eval"),
        (_test(TOAST, '        getattr(page, "x")\n' + TOAST), "use of getattr"),
        (_test(TOAST, "        page.__class__\n" + TOAST), "__class__"),
        # Silences another check.
        (_test(TOAST, TOAST.rstrip("\n") + "  # noqa: E501\n"), "silences"),
        (_page('get_by_test_id("toast")', 'get_by_test_id("toast")  # type: ignore'), "silences"),
        (_page("    @property\n", "    @cached\n    def x(self):\n        pass\n\n    @property\n"),
         "decorator"),
    ],
)  # fmt: skip
def test_a_diff_that_could_hide_the_failure_is_refused(change: Change, problem: str) -> None:
    found = problems_in([change])

    assert any(problem in text for text in found), found


def test_a_page_objects_check_may_not_end_early() -> None:
    panel = """
class Panel:
    def unfold(self) -> None:
        self.click()
        expect(self.root).to_be_visible()
"""
    early = panel.replace(
        "        expect", "        if self.quick:\n            return\n        expect"
    )

    assert problems_in([Change(PAGE_PATH, panel, early)]) == [
        f"{PAGE_PATH}: Panel::unfold can now end early: return"
    ]


@pytest.mark.parametrize(
    ("change", "where", "removed", "added"),
    [
        (_test('"HIGH"]\n', '"HIGH"]\nRADIUS_M = 3000\n'), "module", (), ("RADIUS_M = 3000",)),
        (_test("        assert drone.id", "        drone = drone[:1]\n        assert drone.id"),
         "TestAlerts::test_alert_is_shown", (), ("    drone = drone[:1]",)),
        (_test('        drone.raise_alert("LOW")\n', ""),
         "TestAlerts::test_alert_is_shown", ("    drone.raise_alert('LOW')",), ()),
        (_test('raise_alert("LOW")', 'raise_alert("LOW", force=True)'),
         "TestAlerts::test_alert_is_shown", ("    drone.raise_alert('LOW')",),
         ("    drone.raise_alert('LOW', force=True)",)),
        (_test('        drone.raise_alert("LOW")\n' + TOAST,
               TOAST + '        drone.raise_alert("LOW")\n'),
         "TestAlerts::test_alert_is_shown",
         ("    expect(page.locators.toast).to_have_text('Low battery')",),
         ("    expect(page.locators.toast).to_have_text('Low battery')",)),
        (_page("    def __init__", '    KIND = "x"\n\n    def __init__'),
         "FleetPageLocators", (), ("KIND = 'x'",)),
    ],
    ids=["a constant", "what is compared", "an action gone", "a forced action", "the order",
         "a constant of a page object"],
)  # fmt: skip
def test_what_only_a_person_can_judge_is_always_listed(
    change: Change, where: str, removed: tuple[str, ...], added: tuple[str, ...]
) -> None:
    assert judged([change]) == [Judged(change.path, where, removed, added)]


def test_a_comment_is_nothing_to_judge() -> None:
    assert judged([_test(TOAST, "        # why\n" + TOAST)]) == []


@pytest.mark.parametrize(
    "path",
    [
        "tests/quarantine.yaml",
        "tests/conftest.py",
        "tests/e2e/ui/conftest.py",
        "tests/e2e/ui/infra/fixtures.py",
        "tests/e2e/ui/infra/pages/__init__.py",
        "tests/e2e/ui/infra/pages/../fixtures.py",
        "tests/e2e/ui/helpers.py",
        "tests/infra/waiting.py",
        "services/api/src/skyhaul_api/logs.py",
        ".github/workflows/e2e.yml",
        "tests/e2e/ui/test_alerts.py\n",
    ],
)
def test_no_other_file_may_change(path: str) -> None:
    (problem,) = problems_in([Change(path, "x = 1\n", "x = 2\n")])

    assert "only E2E test files and page objects" in problem


def test_a_file_that_is_new_gone_a_link_or_not_python_is_refused() -> None:
    for change in (
        Change(TEST_PATH, None, TEST),
        Change(TEST_PATH, TEST, None),
        Change(TEST_PATH, TEST, TEST, plain=False),
        Change(TEST_PATH, TEST, "def ("),
        Change(TEST_PATH, TEST, "\0"),
        Change(TEST_PATH, TEST, "(" * 100_000),
    ):
        assert len(problems_in([change])) >= 1, change


def test_the_size_of_a_diff_is_limited() -> None:
    long = Change(TEST_PATH, TEST, TEST + "# more\n" * 151)
    many = [Change(f"tests/e2e/ui/test_{n}.py", TEST, TEST + "# more\n") for n in range(6)]

    assert problems_in([long]) == ["151 lines changed, and 150 is the most"]
    assert problems_in(many) == ["6 files changed, and 5 is the most"]
    assert problems_in([]) == ["nothing was changed"]


def test_code_that_moves_unchanged_is_no_new_use() -> None:
    source = TEST.replace("import re\n", "import re\nimport time\n").replace(
        TOAST, "        time.sleep(1)\n" + TOAST
    )
    moved = source.replace("        time.sleep(1)\n" + TOAST, TOAST + "        time.sleep(1)\n")

    assert problems_in([Change(TEST_PATH, source, moved)]) == []


# --- reading a checkout ----------------------------------------------------------------------


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    for path, text in {TEST_PATH: TEST, PAGE_PATH: PAGE}.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text)
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    for arguments in (("init", "-q"), ("add", "-A"), (*identity, "commit", "-qm", "start")):
        subprocess.run(["git", *arguments], cwd=tmp_path, check=True)  # noqa: S603, S607
    return tmp_path


def test_every_kind_of_difference_in_a_checkout_is_seen(checkout: Path) -> None:
    assert changes_since(checkout) == []

    edited = TEST.replace("Low battery", "Battery low")
    (checkout / TEST_PATH).write_text(edited)
    (checkout / "tests/e2e/ui/test_new.py").write_text("x = 1\n")
    (checkout / PAGE_PATH).unlink()
    (checkout / PAGE_PATH).symlink_to("/etc/passwd")

    assert {change.path: change for change in changes_since(checkout)} == {
        TEST_PATH: Change(TEST_PATH, TEST, edited),
        PAGE_PATH: Change(PAGE_PATH, None, None, plain=False),
        "tests/e2e/ui/test_new.py": Change("tests/e2e/ui/test_new.py", None, None),
    }


def test_a_file_made_executable_or_not_utf_8_is_refused(checkout: Path) -> None:
    (checkout / TEST_PATH).chmod(0o755)
    (checkout / PAGE_PATH).write_bytes(b"\xff\xfe")

    problems = problems_in(changes_since(checkout))

    assert len(problems) == 2


def test_reading_a_diff_runs_nothing_of_it(checkout: Path) -> None:
    mark = checkout / "ran"
    planted = f"open({str(mark)!r}, 'w')\n"
    (checkout / TEST_PATH).write_text(TEST + planted)
    # A module that would be imported instead of ruff, if the checkout were on the path.
    (checkout / "ruff.py").write_text(planted)

    changes = changes_since(checkout)
    problems_in(changes)
    judged(changes)
    ruff_problems(checkout, [TEST_PATH])

    assert not mark.exists()


def test_a_diff_that_does_not_pass_ruff_is_refused(checkout: Path) -> None:
    (checkout / TEST_PATH).write_text(textwrap.dedent("import re\nx=1\n"))

    problems = ruff_problems(checkout, [TEST_PATH])

    assert [text.partition(":")[0] for text in problems] == ["ruff check", "ruff format"]


# --- what the sessions are told of it ---------------------------------------------------------

ASSERTS = "        assert drone.id\n"


@pytest.mark.parametrize(
    ("words", "change"),
    [
        ("No xdist_group", _test('    @pytest.mark.parametrize("kind", KINDS)',
         '    @pytest.mark.xdist_group("a")\n    @pytest.mark.parametrize("kind", KINDS)')),
        ("arguments of a test", _test("kind: str)", "kind: str, page)")),
        ("lists a parametrize uses", _test('["LOW", "HIGH"]', '["LOW"]')),
        ("No new class", _page("class FleetPageLocators:",
         "class Row:\n    pass\n\n\nclass FleetPageLocators:")),
        ("longer or shorter", _test("timeout=5", "timeout=1")),
        ("No new while", _test(ASSERTS,
         f"        while not drone.id:\n            pass\n{ASSERTS}")),
        ("under a new if", _test(ASSERTS, "        if drone:\n            assert drone.id\n")),
        ("no new return", _test(ASSERTS, f"{ASSERTS}        return\n")),
        ("route, evaluate", _test(ASSERTS, f"        page.evaluate('1')\n{ASSERTS}")),
        ("New imports only from", _test("import re\n", "import re\nimport random\n")),
        ("Attributes are set on self only", _test(ASSERTS, f"        page.name = 1\n{ASSERTS}")),
        ("silences a check", _test(ASSERTS, "        assert drone.id  # noqa: S101\n")),
    ],
)  # fmt: skip
def test_the_sessions_are_told_of_what_is_refused(words: str, change: Change) -> None:
    assert words in " ".join(LIMITS_OF_A_FIX.split())
    assert problems_in([change])


@pytest.mark.parametrize(
    ("words", "change"),
    [
        ("a new method or @property", _page("    @property\n    def toast",
         "    def bell(self) -> Locator:\n"
         '        return self._page.get_by_test_id("bell")\n\n    @property\n    def toast')),
        ("a plain helper function", _test('KINDS = ["LOW", "HIGH"]', 'KINDS = ["LOW", "HIGH"]\n\n\n'
         "def _low(text: str) -> str:\n    return text.lower()")),
        ("datetime", _test("import re\n", "import re\nfrom datetime import datetime\n")),
        ("tests.client", _test("from tests.e2e",
         "from tests.client.waits import wait_until\nfrom tests.e2e")),
    ],
)  # fmt: skip
def test_the_sessions_are_told_of_what_is_allowed(words: str, change: Change) -> None:
    assert words in " ".join(LIMITS_OF_A_FIX.split())
    assert problems_in([change]) == []
