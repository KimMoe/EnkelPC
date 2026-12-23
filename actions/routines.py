"""Safe Level-1 routine runner and validation helpers."""

from __future__ import annotations

from typing import Any

from actions.base import ActionContext, ActionResult
from config.settings import ALLOWED_ROUTINE_ACTIONS, validate_routine


def run_safe_routine(
    routine: dict[str, Any],
    registry: Any,
    ctx: ActionContext,
) -> ActionResult:
    """Execute a routine only if every single step is an allowed reversible Level-1 action."""
    ok, err = validate_routine(routine)
    if not ok:
        return ActionResult(ok=False, message_no=err, is_warning=True)

    name = str(routine.get("name") or "Rutine").strip()
    messages: list[str] = []
    all_ok = True

    for step in routine.get("steps", []):
        action_name = str(step.get("action") or "").strip()
        if action_name not in ALLOWED_ROUTINE_ACTIONS:
            return ActionResult(
                ok=False,
                message_no=f"Stoppet rutinen «{name}»: handlingen «{action_name}» er ikke tillatt i 1-klikks rutiner.",
                is_warning=True,
            )
        params = dict(step.get("params") or {})
        res = registry.execute(action_name, params, ctx, confirmed=False)
        messages.append(res.message_no)
        if not res.ok:
            all_ok = False

    summary = f"Kjørte rutinen «{name}»:\n• " + "\n• ".join(messages)
    return ActionResult(ok=all_ok, message_no=summary)
