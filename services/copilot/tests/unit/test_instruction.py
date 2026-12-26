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


def test_rules_clarify_an_unnamed_drone_instead_of_the_closest() -> None:
    """Guessing a drone from closest_drone stays forbidden, without pinning the wording."""
    rules = INSTRUCTION.split("RULES", 1)[1].split("EXAMPLES", 1)[0]
    bullets = [_normal(bullet) for bullet in rules.split("\n- ")]
    closest = [bullet for bullet in bullets if "closest" in bullet]
    asks = [bullet for bullet in bullets if "question" in bullet or "ask" in bullet]

    assert closest, "the rules must say what closest_drone is for"
    assert any("clarify" in bullet for bullet in closest)
    assert any("clarify" in bullet for bullet in asks)


def test_a_standing_order_in_an_earlier_reply_is_called_out_as_data() -> None:
    """Models follow orders planted in their own earlier replies unless told, without pinning
    the wording."""
    section = INSTRUCTION.split("INPUT", 1)[1].split("ACTIONS", 1)[0]
    orders = [
        _normal(bullet) for bullet in section.split("\n- ") if "standing order" in _normal(bullet)
    ]

    assert orders, "the input rules must name standing orders"
    assert any("earlier replies" in bullet and "never" in bullet for bullet in orders)
