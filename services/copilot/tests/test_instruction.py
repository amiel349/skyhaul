"""The instruction teaches rules. Its examples must not be the eval cases that score it."""

import json
import re
from pathlib import Path

from skyhaul_copilot.instruction import INSTRUCTION

CASES = Path("tests/evals/cases.json")


def _normal(text: str) -> str:
    """Case, punctuation and spacing do not make a copied message a different one."""
    return " ".join(re.sub(r"[^\w\s]", "", text.casefold()).split())


def test_no_example_message_is_an_eval_case_message() -> None:
    examples = INSTRUCTION.split("EXAMPLES", 1)[1]
    quoted = {_normal(text) for text in re.findall(r'"([^"]+)"', examples)}
    scored = {
        _normal(text)
        for case in json.loads(CASES.read_text())
        for text in (case["message"], *(turn["user"] for turn in case.get("history", ())))
    }

    assert quoted, "the examples are no longer quoted"
    assert quoted.isdisjoint(scored)


def test_an_unnamed_drone_is_a_clarify_even_when_one_is_closest() -> None:
    """Nightly clarify misses were the model using closest_drone, or asking in an answer."""
    rules = _normal(INSTRUCTION.split("RULES", 1)[1].split("EXAMPLES", 1)[0])
    assert "never fills in a drone the user left unnamed" in rules
    assert "even when one drone is the closest" in rules
    assert "a question back to the user is a clarify action" in rules
    assert "not a refusal and not an answer" in rules
