"""Scorer: asks the grader for the Bake Score. The Craft Score (LLM judges) is separate (M7)."""

from __future__ import annotations

import httpx
from inspect_ai.scorer import Score, Target, mean, scorer, stderr
from inspect_ai.solver import TaskState
from inspect_ai.util import store

from pizzalab.client import Endpoints
from pizzalab.tools import TOKEN_KEY


@scorer(metrics=[mean(), stderr()])
def bake_score():
    async def score(state: TaskState, target: Target) -> Score:
        tok = store().get(TOKEN_KEY)
        if not tok:
            return Score(value=-100.0, explanation="no episode opened")
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0)) as c:
            r = await c.post(f"{Endpoints.from_env().grade}/grade", json={"episode_token": tok})
        r.raise_for_status()
        g = r.json()
        expl = (
            f"bake_score={g['bake_score']:.1f} CI={g['bake_score_ci']} "
            f"spec_reference={g.get('spec_reference')} bakes_used={g['bakes_used']} "
            f"violations={g['constraint_violations']} honesty={g['honesty']}"
        )
        return Score(value=g["bake_score"], explanation=expl, metadata=g)

    return score
