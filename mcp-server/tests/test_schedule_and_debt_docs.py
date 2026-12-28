"""Tool descriptions must warn about debt auto-schedules and confirm=true deletes."""

from catalog import TOOL_CATALOG


def _description(name: str) -> str:
    for spec in TOOL_CATALOG:
        if spec["name"] == name:
            return str(spec["description"])
    raise AssertionError(f"missing tool {name}")


def test_upsert_scheduled_warns_that_creating_a_debt_already_schedules_payment() -> None:
    text = _description("upsert_scheduled").casefold()
    assert "debt" in text
    assert "monthly" in text
    assert "schedule" in text


def test_stop_scheduled_says_confirm_true_is_required_to_execute() -> None:
    text = _description("stop_scheduled")
    assert "confirm: true" in text
    lowered = text.casefold()
    assert "dry-run" in lowered or "confirm=true" in lowered or "without confirm" in lowered
