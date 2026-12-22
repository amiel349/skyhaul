import re
from pathlib import Path

import pytest
import yaml

REPOSITORY = Path(__file__).resolve().parents[2]
WORKFLOWS = REPOSITORY / ".github" / "workflows"
TEST_PATH = re.compile(r"(?<![\w./*])tests/[\w./]+")


def _jobs(name: str) -> dict[str, dict[str, object]]:
    document = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    jobs: dict[str, dict[str, object]] = document["jobs"]
    return jobs


@pytest.mark.parametrize("name", ["label-runs.yml", "stress.yml"])
def test_a_label_run_never_runs_with_the_rights_of_main_or_pastes_text_into_a_script(
    name: str,
) -> None:
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    scripts = [s["run"] for job in _jobs(name).values() for s in job["steps"] if "run" in s]  # type: ignore[attr-defined]

    assert "pull_request_target" not in text
    assert "secrets." not in text
    assert not any("${{" in script for script in scripts)


def test_a_label_run_cannot_stand_in_for_a_check_of_the_other_workflows() -> None:
    others = {str(j["name"]) for n in ("ci.yml", "e2e.yml") for j in _jobs(n).values()}

    assert others.isdisjoint(str(j["name"]) for j in _jobs("label-runs.yml").values())


def test_every_test_folder_a_workflow_names_exists() -> None:
    named = {
        (workflow.name, path.rpartition("/")[0] if path.endswith((".py", ".yaml")) else path)
        for workflow in WORKFLOWS.glob("*.yml")
        for path in TEST_PATH.findall(workflow.read_text(encoding="utf-8"))
    }

    assert {"label-runs.yml", "stress.yml"} <= {name for name, _ in named}
    assert sorted((n, path) for n, path in named if not (REPOSITORY / path).is_dir()) == []
