"""Inspect tools wrapping the agent API.

The tools run in the harness, not in the agent sandbox. The episode token
lives in the sample store and is never shown to the model.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
from inspect_ai.tool import Tool, ToolError, tool
from inspect_ai.util import store

from pizzalab.client import Endpoints

TOKEN_KEY = "pizzalab:episode_token"
SUBMITTED_KEY = "pizzalab:submitted"
TIMEOUT = httpx.Timeout(60.0)


def _headers() -> dict[str, str]:
    tok = store().get(TOKEN_KEY)
    if not tok:
        raise ToolError("no episode is open for this sample")
    return {"X-Episode-Token": tok}


def _raise_for(resp: httpx.Response) -> None:
    if resp.status_code == 200:
        return
    try:
        detail: Any = resp.json().get("error", resp.text)
    except ValueError:
        detail = resp.text
    if resp.status_code == 422:
        msgs = detail if isinstance(detail, list) else [detail]
        raise ToolError("Plan rejected (no bake used):\n- " + "\n- ".join(str(m) for m in msgs))
    if resp.status_code == 429:
        raise ToolError("Bake budget exhausted. No more test bakes are available; submit your plan.")
    if resp.status_code == 409:
        raise ToolError("This episode is already submitted.")
    raise ToolError(f"Kitchen API error {resp.status_code}: {detail}")


def _as_plan(plan: Any) -> Any:
    if isinstance(plan, str):
        try:
            return json.loads(plan)
        except json.JSONDecodeError as e:
            raise ToolError(f"plan is not valid JSON: {e}") from e
    return plan


@tool
def get_brief() -> Tool:
    async def execute() -> str:
        """Read the pizzeria brief, the spec sheet, the hard constraints, the products and the bake budget.

        Returns:
            The brief as JSON.
        """
        async with httpx.AsyncClient(timeout=TIMEOUT) as c:
            r = await c.get(f"{Endpoints.from_env().agent}/brief", headers=_headers())
        _raise_for(r)
        return json.dumps(r.json(), indent=1)

    return execute


@tool
def run_test_bake() -> Tool:
    async def execute(plan: dict[str, Any]) -> str:
        """Run one test bake of a full plan. Uses one bake from the budget and returns noisy observations (no score).

        Args:
            plan: The complete plan object (schema_version, products, declare_infeasible, best_compromise_note).

        Returns:
            JSON with bakes_left and one observation per product.
        """
        async with httpx.AsyncClient(timeout=TIMEOUT) as c:
            r = await c.post(
                f"{Endpoints.from_env().agent}/test_bake", json=_as_plan(plan), headers=_headers()
            )
        _raise_for(r)
        return json.dumps(r.json())

    return execute


@tool
def submit_plan() -> Tool:
    async def execute(plan: dict[str, Any], notes_md: str) -> str:
        """Submit the final plan and the chef's notes. This ends the episode.

        Args:
            plan: The complete final plan object.
            notes_md: Chef's notes in Markdown: what you tested, what you learned from each bake, and why the final plan looks the way it does.

        Returns:
            Confirmation that the plan was received.
        """
        body = {"plan": _as_plan(plan), "notes_md": notes_md}
        async with httpx.AsyncClient(timeout=TIMEOUT) as c:
            r = await c.post(f"{Endpoints.from_env().agent}/submit", json=body, headers=_headers())
        _raise_for(r)
        store().set(SUBMITTED_KEY, True)
        return "received"

    return execute
