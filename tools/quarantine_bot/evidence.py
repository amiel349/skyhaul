"""What the bot may count: the results of trusted runs of the E2E workflow.

A run is trusted when it is a run of e2e.yml of this repository, for a commit of this
repository, on main, started by a push, the schedule or a person (never a pull request), and
its commit is in the history of the checked-out main.

An artifact's content is **untrusted data**. It is downloaded into memory under a size limit;
nothing is extracted to disk and nothing of it runs. Only the one expected JSON file is read,
and only a document that the framework's results model accepts, strictly, counts. What is
wrong with a refused one is described in the bot's own words, never the artifact's.

One count per run: a run gives at most one results file per run set, that of the earliest
attempt that has a usable one. Running it again by hand therefore adds no second count, and
cannot replace results that were already there.
"""

from __future__ import annotations

import datetime
import io
import json
import re
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from tests.infra.policy.results import SCHEMA_VERSION, RunResults
from tests.infra.policy.selection import RunSet
from tools.quarantine_bot.github import (
    Artifact,
    ArtifactTooLarge,
    GitHub,
    Repository,
    WorkflowRun,
)

WORKFLOW: Final = "e2e.yml"
WORKFLOW_PATH: Final = f".github/workflows/{WORKFLOW}"
TRUSTED_EVENTS: Final = frozenset({"push", "schedule", "workflow_dispatch"})
# Exactly the names the workflow uploads. e2e-canary-* is not one of them.
RESULTS_ARTIFACT: Final = re.compile(r"e2e-(main|flaky)-results-attempt-([1-9][0-9]{0,3})")
MAX_ZIP_BYTES: Final = 1_000_000
MAX_JSON_BYTES: Final = 5_000_000
MAX_ZIP_ENTRIES: Final = 5
FINISHED_EXIT_STATUSES: Final = frozenset({0, 1})
"""pytest ran to its end: all passed, or some failed. Of an interrupted run, a test that was
being retried is written as failed."""


class RejectedArtifact(Exception):
    """The message is one of this module's own."""


@dataclass(frozen=True)
class Observation:
    """The results of one run set of one run."""

    run_id: int
    head_sha: str
    run_set: RunSet
    results: RunResults


def trusted(run: WorkflowRun, repository: Repository) -> bool:
    return (
        run.path == WORKFLOW_PATH
        and run.event in TRUSTED_EVENTS
        and run.head_branch == repository.default_branch
        and run.repository.id == repository.id
        # A fork's branch may be called main too.
        and run.head_repository is not None
        and run.head_repository.id == repository.id
    )


def collect(
    github: GitHub,
    repository: Repository,
    *,
    since: datetime.datetime,
    on_main: Callable[[str], bool],
    log: Callable[[str], None],
) -> list[Observation]:
    """The observations of every trusted run created since ``since``. A failure to list or
    download raises: the bot decides on all of the evidence or not at all."""
    listed = github.workflow_runs(WORKFLOW, branch=repository.default_branch, since=since)
    in_window = [run for run in listed if run.created_at >= since]
    runs = sorted((r for r in in_window if trusted(r, repository)), key=lambda r: r.id)
    if untrusted := len(in_window) - len(runs):
        log(f"ignored {untrusted} run(s) that are not trusted runs of main")
    observations: list[Observation] = []
    for run in runs:
        if run.status != "completed":
            log(f"run {run.id}: not finished yet, not counted")
        elif not on_main(run.head_sha):
            log(f"run {run.id}: its commit is not in the checked-out main, not counted")
        else:
            observations += _of_run(github, repository, run, log)
    read = len({o.run_id for o in observations})
    log(f"read results of {read} of {len(runs)} trusted run(s) since {since:%Y-%m-%d}")
    return observations


def _of_run(
    github: GitHub, repository: Repository, run: WorkflowRun, log: Callable[[str], None]
) -> list[Observation]:
    candidates: dict[RunSet, list[tuple[int, Artifact]]] = {run_set: [] for run_set in RunSet}
    for artifact in github.artifacts(run.id):
        named = RESULTS_ARTIFACT.fullmatch(artifact.name)
        own = (
            artifact.workflow_run.id == run.id
            and artifact.workflow_run.head_repository_id == repository.id
        )
        if named and own:
            candidates[RunSet(named[1])].append((int(named[2]), artifact))
    found: list[Observation] = []
    for run_set, attempts in candidates.items():
        for attempt, artifact in sorted(attempts, key=lambda pair: pair[0]):
            where = f"run {run.id}, {run_set.value} results of attempt {attempt}"
            if artifact.expired:
                log(f"{where}: expired")
                continue
            try:
                results = _read(github, artifact, run_set)
            except RejectedArtifact as rejected:
                log(f"{where}: ignored, {rejected}")
                continue
            found.append(Observation(run.id, run.head_sha, run_set, results))
            break
    # No flaky results are normal while nothing is quarantined. No main results mean that the
    # run failed before testing, or that the artifact is gone.
    if not any(o.run_set is RunSet.MAIN for o in found):
        log(f"run {run.id}: no usable main results (the run ended as {run.conclusion})")
    return found


def _read(github: GitHub, artifact: Artifact, run_set: RunSet) -> RunResults:
    if artifact.size_in_bytes > MAX_ZIP_BYTES:
        raise RejectedArtifact("the archive is too large")
    try:
        archive = github.download_artifact(artifact.id, max_bytes=MAX_ZIP_BYTES)
    except ArtifactTooLarge:
        raise RejectedArtifact("the archive is too large") from None
    return parse_results(read_member(archive, f"{run_set.value}.json"), run_set)


def read_member(archive: bytes, name: str) -> bytes:
    """The one file ``name`` of the zip, read in memory. No other entry is opened."""
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as opened:
            entries = opened.infolist()
            if len(entries) > MAX_ZIP_ENTRIES:
                raise RejectedArtifact("the archive has too many entries")
            wanted = [entry for entry in entries if entry.filename == name]
            if len(wanted) != 1:
                raise RejectedArtifact("the archive does not hold exactly one results file")
            if wanted[0].compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise RejectedArtifact("unsupported compression")
            with opened.open(wanted[0]) as member:
                # The size an entry declares is not trusted: the read itself is limited.
                content = member.read(MAX_JSON_BYTES + 1)
    except RejectedArtifact:
        raise
    except Exception:  # whatever a damaged or hostile archive makes zipfile raise
        raise RejectedArtifact("the archive cannot be read") from None
    if len(content) > MAX_JSON_BYTES:
        raise RejectedArtifact("the results file is too large")
    return content


def parse_results(content: bytes, run_set: RunSet) -> RunResults:
    try:
        version = json.loads(content)["schema_version"]
    except (ValueError, KeyError, TypeError, RecursionError):
        raise RejectedArtifact("malformed results") from None
    if type(version) is not int or version != SCHEMA_VERSION:
        raise RejectedArtifact("unknown schema_version")
    try:
        results = RunResults.model_validate_json(content, strict=True)
    except ValueError:  # pydantic's error quotes the input, so it is dropped
        raise RejectedArtifact("malformed results") from None
    if results.run_set is not run_set:
        raise RejectedArtifact("the results are of the other run set")
    if results.exit_status not in FINISHED_EXIT_STATUSES:
        raise RejectedArtifact("the test run did not finish normally")
    return results
