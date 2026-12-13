from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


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
