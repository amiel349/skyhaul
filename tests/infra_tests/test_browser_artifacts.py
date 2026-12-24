"""What is kept of a browser test, and when: the real recording classes over a fake context,
page and video, and the real Allure writer."""

from __future__ import annotations

import zipfile
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from playwright.sync_api import Error as PlaywrightError

from tests.client.framework_log import FrameworkLog
from tests.client.redaction import PLACEHOLDER, Redactor
from tests.e2e.ui.infra.browser_artifacts import BrowserArtifacts
from tests.e2e.ui.infra.browser_log import BrowserLog
from tests.e2e.ui.infra.session_secrets import BrowserSecrets, PasswordSentinel
from tests.infra.artifacts.allure_redaction import WITHHELD, RedactingFileLogger
from tests.infra.artifacts.publishing import ApprovedBinaries, TestArtifacts, safe_name
from tests.infra_tests.conftest import Project

PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256))
WEBM = b"\x1a\x45\xdf\xa3" + bytes(range(256))


def _canary(kind: str) -> str:
    return "".join(["Canary", kind, "Wn83kLq5"])


SECRET = _canary("Browser")


def _trace(path: Path, extra: dict[str, bytes] | None = None) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("trace.trace", f'{{"type": "log", "message": "{SECRET}"}}\n')
        for name, data in (extra or {}).items():
            archive.writestr(name, data)


class FakeTab:
    """A recorded session with one page: tracing writes a trace, the video saves bytes."""

    def __init__(self, *, recorded: bool = True) -> None:
        self.trace_extra: dict[str, bytes] = {}
        self.video_bytes = WEBM
        self.screenshot_bytes = PNG
        self.session = MagicMock()
        self.session.recorded = recorded
        self.session.sentinel.password_typed_in.return_value = False
        self.session.context.tracing.stop.side_effect = self._stop
        self.page = MagicMock()
        self.page.is_closed.return_value = False
        self.page.screenshot.side_effect = lambda **_: self.screenshot_bytes
        if recorded:
            self.page.video.save_as.side_effect = lambda to: Path(to).write_bytes(self.video_bytes)
        else:
            self.page.video = None
        self.saved_to: Path | None = None

    def _stop(self, path: Path | None = None) -> None:
        if path is not None:
            self.saved_to = path
            _trace(path, self.trace_extra)


class Report:
    def __init__(self, root: Path) -> None:
        self.folder = root / "kept"
        self.workspace = root / "unchecked"
        self.workspace.mkdir()
        self.attached: dict[str, bytes] = {}
        self.redactor = Redactor()
        self.redactor.register(SECRET)
        self.approved = ApprovedBinaries()
        self.log = BrowserLog(self.redactor, FrameworkLog(self.redactor))
        artifacts = TestArtifacts(
            self.redactor, self.approved, self.folder, self.workspace, self._attach
        )
        self.browser_artifacts = BrowserArtifacts("test_x", artifacts, self.log, self.workspace)

    def _attach(self, data: bytes, name: str, extension: str) -> None:
        self.attached[f"{name}.{extension}"] = data

    def run(self, tab: FakeTab, *, failed: bool, name: str = "admin") -> None:
        recording = self.browser_artifacts.record(tab.session, name)
        recording.page_opened(tab.page)
        recording.before_close(keep=failed)
        recording.after_close(keep=failed)
        self.browser_artifacts.finish(keep=failed)

    def files(self) -> list[str]:
        return sorted(p.name for p in self.folder.glob("*")) if self.folder.exists() else []


@pytest.fixture
def report(tmp_path: Path) -> Report:
    return Report(tmp_path)


def _log_an_error(report: Report, tab: FakeTab) -> None:
    recording = report.browser_artifacts.record(tab.session, "admin")
    recording.page_opened(tab.page)
    listeners: dict[str, Callable[[Any], None]] = {
        call.args[0]: call.args[1] for call in tab.page.on.call_args_list
    }
    listeners["console"](MagicMock(type="error", text=f"failed with {SECRET}"))


def test_a_passing_test_keeps_nothing_and_deletes_its_recordings(report: Report) -> None:
    tab = FakeTab()

    report.run(tab, failed=False)

    tab.session.context.tracing.stop.assert_called_once_with(path=None)
    tab.page.video.delete.assert_called_once()
    tab.page.video.save_as.assert_not_called()
    tab.page.screenshot.assert_not_called()
    assert (report.attached, report.files()) == ({}, [])


def test_a_failing_test_keeps_a_scrubbed_trace_a_video_and_a_screenshot(report: Report) -> None:
    tab = FakeTab()

    report.run(tab, failed=True)

    assert report.files() == ["admin-screenshot.png", "admin-trace.zip", "admin-video.webm"]
    assert sorted(report.attached) == [
        "admin screenshot.png",
        "admin trace.zip",
        "admin video.webm",
    ]
    with zipfile.ZipFile(report.folder / "admin-trace.zip") as archive:
        assert SECRET.encode() not in archive.read("trace.trace")
        assert PLACEHOLDER.encode() in archive.read("trace.trace")
    # Nothing unchecked is left behind.
    assert list(report.workspace.iterdir()) == []
    tab.page.video.delete.assert_called_once()


def test_each_test_starts_its_own_tracing_so_a_trace_holds_no_earlier_test(
    report: Report,
) -> None:
    tab = FakeTab()

    report.run(tab, failed=False)
    report.run(tab, failed=False)

    tracing = tab.session.context.tracing
    assert (tracing.start.call_count, tracing.stop.call_count) == (2, 2)
    tracing.start_chunk.assert_not_called()
    assert tracing.start.call_args.kwargs["sources"] is False


def test_the_screenshot_masks_password_fields(report: Report) -> None:
    tab = FakeTab()

    report.run(tab, failed=True)

    tab.page.locator.assert_called_once_with("input[type=password]")
    assert tab.page.screenshot.call_args.kwargs["mask"] == [tab.page.locator.return_value]


def test_a_tab_where_a_password_was_typed_keeps_no_recording(report: Report) -> None:
    tab = FakeTab()
    tab.session.sentinel.password_typed_in.return_value = True

    report.run(tab, failed=True)

    tab.page.screenshot.assert_not_called()
    tab.page.video.save_as.assert_not_called()
    tab.page.video.delete.assert_called_once()
    assert tab.saved_to is None
    (note,) = report.attached.values()
    assert b"a password was typed" in note


def test_nothing_is_kept_when_the_password_check_itself_breaks(report: Report) -> None:
    tab = FakeTab()
    tab.session.sentinel.password_typed_in.side_effect = RuntimeError("broken")
    recording = report.browser_artifacts.record(tab.session, "admin")
    recording.page_opened(tab.page)

    with pytest.raises(RuntimeError, match="broken"):
        recording.before_close(keep=True)
    recording.after_close(keep=True)

    assert list(report.attached) == ["admin trace, video and screenshot withheld.txt"]
    assert tab.saved_to is None
    tab.page.video.delete.assert_called_once()


def test_a_tab_that_records_nothing_keeps_only_the_browser_log(report: Report) -> None:
    tab = FakeTab(recorded=False)

    _log_an_error(report, tab)
    report.browser_artifacts.finish(keep=True)

    tab.session.context.tracing.start.assert_not_called()
    assert report.files() == ["browser-log.txt"]


def test_the_browser_log_is_redacted(report: Report) -> None:
    _log_an_error(report, FakeTab(recorded=False))

    report.browser_artifacts.finish(keep=True)

    kept = (report.folder / "browser-log.txt").read_text()
    assert f"[admin] console error: failed with {PLACEHOLDER}" in kept
    assert SECRET not in kept


@pytest.mark.parametrize("artifact", ["trace", "video", "screenshot"])
def test_an_artifact_that_fails_its_check_is_withheld_and_the_others_are_kept(
    report: Report, artifact: str
) -> None:
    tab = FakeTab()
    if artifact == "trace":
        tab.trace_extra = {"resources/x.bin": b"\x00\xff unknown"}
    elif artifact == "video":
        tab.video_bytes = WEBM + SECRET.encode()
    else:
        tab.screenshot_bytes = PNG + SECRET.encode()

    report.run(tab, failed=True)

    extension = {"trace": "zip", "video": "webm", "screenshot": "png"}[artifact]
    assert f"admin {artifact}.{extension}" not in report.attached
    assert f"admin-{artifact}.{extension}" not in report.files()
    note = report.attached[f"admin {artifact} withheld.txt"]
    assert b"was withheld" in note
    assert SECRET.encode() not in note
    assert len(report.attached) == 3
    assert not any(SECRET.encode() in data for data in report.attached.values())
    assert list(report.workspace.iterdir()) == []


def test_a_video_that_cannot_be_saved_is_noted_and_still_deleted(report: Report) -> None:
    tab = FakeTab()
    tab.page.video.save_as.side_effect = PlaywrightError("browser has crashed")

    report.run(tab, failed=True)

    assert "admin video withheld.txt" in report.attached
    tab.page.video.delete.assert_called_once()


def test_the_report_writer_lets_through_only_the_exact_approved_bytes(tmp_path: Path) -> None:
    approved = ApprovedBinaries()
    approved.approve(PNG)
    writer = RedactingFileLogger(str(tmp_path), Redactor(), approved)

    writer.report_attached_data(PNG, "approved.png")
    writer.report_attached_data(PNG + b"\x00", "changed.png")
    writer.report_attached_data(WEBM, "unknown.webm")

    assert (tmp_path / "approved.png").read_bytes() == PNG
    assert (tmp_path / "changed.png").read_bytes() == WITHHELD
    assert (tmp_path / "unknown.webm").read_bytes() == WITHHELD


@pytest.mark.parametrize(
    ("page_closed", "evaluate_fails", "heard", "typed"),
    [
        (False, False, False, False),
        (False, False, True, True),
        (False, True, False, True),  # unknown counts as typed
        (True, False, False, False),
        (True, False, True, True),
    ],
)
def test_the_password_sentinel_fails_closed(
    page_closed: bool, evaluate_fails: bool, heard: bool, typed: bool
) -> None:
    sentinel, context, page = PasswordSentinel(), MagicMock(), MagicMock()
    sentinel.install(context)
    page.is_closed.return_value = page_closed
    if evaluate_fails:
        page.evaluate.side_effect = PlaywrightError("page crashed")
    if heard:
        context.expose_binding.call_args.args[1]({})

    assert sentinel.password_typed_in(page) is typed


def test_tokens_and_cookies_the_browser_receives_are_registered() -> None:
    redactor, context = Redactor(), MagicMock()
    secrets = BrowserSecrets(redactor)
    secrets.watch(context)
    (event, listener) = context.on.call_args.args
    response = MagicMock(url="http://web.test/api/v1/auth/refresh", status=HTTPStatus.OK)
    access, csrf, cookie = _canary("Access"), _canary("Csrf"), _canary("Cookie")
    response.json.return_value = {"access_token": access, "csrf_token": csrf}
    response.frame.page.context.cookies.return_value = [{"value": cookie}]

    listener(response)

    assert event == "response"
    assert redactor.redact(f"{access} {csrf} {cookie}") == " ".join([PLACEHOLDER] * 3)


def test_an_artifact_name_from_a_test_id_is_a_safe_folder_name() -> None:
    long_id = "tests/e2e/ui/test_x.py::TestSuite::test_y[a/../b]" + "x" * 300

    assert safe_name("tests/e2e/ui/test_x.py::test_y[a b]") == "tests-e2e-ui-test_x.py-test_y-a-b"
    assert "/" not in safe_name(long_id)
    assert len(safe_name(long_id)) < 170
    assert safe_name("../..") == "unnamed"


@pytest.mark.parametrize(
    "option", ["--tracing=on", "--video=retain-on-failure", "--screenshot=only-on-failure"]
)
def test_the_plugins_own_unscrubbed_recordings_are_refused(project: Project, option: str) -> None:
    project.write("tests/e2e/api/test_x.py", "def test_x(): pass\n")

    result = project.run(option)

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*would write unscrubbed artifacts*"])
