"""Harbor agents for Pizza Lab.

`KitchenMiniSweAgent` runs mini-swe-agent's own loop (one `bash` tool) in the
Harbor process and executes its commands in the sandbox. Harbor's built-in
`mini-swe-agent` installs the loop inside the sandbox instead, which would put
the model API key and an open route to the model API next to the agent; PLAN.md
§1 rules that out. The loop, the bash tool and the message format are
mini-swe-agent's; this file adds the bridge to the sandbox, a token cap, and the
rule that a successful `kitchen submit` ends the episode.

`ReferenceAgent` submits a fixed plan (oracle, spec sheet or naive) and calls no
model.

    harbor run -p harbor/tasks/dev -a pizzalab.harbor_agent:KitchenMiniSweAgent -m anthropic/claude-haiku-5-5
"""

from __future__ import annotations

import asyncio
import json
import shlex
import tempfile
from concurrent.futures import TimeoutError as FutureTimeout
from importlib.metadata import version as pkg_version
from pathlib import Path
from typing import Any

from harbor.agents.base import BaseAgent
from harbor.agents.capabilities import AgentCapabilities
from harbor.agents.installed.mini_swe_agent import convert_and_save_trajectory
from harbor.agents.options import AgentOptions
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext
from pydantic import Field

# Printed by docker/kitchen-cli.sh once the kitchen has the final plan.
SUBMITTED_LINES = ("PLAN RECEIVED. The task is finished.", "This episode is already submitted.")

SYSTEM_TEMPLATE = "You are a helpful assistant that can interact with a computer."

INSTANCE_TEMPLATE = """{{task}}

## How to work

You act by calling the `bash` tool. Every response must contain at least one
bash call; say briefly what you are doing and why. Each command runs in a new
shell, so directory and variable changes do not persist, but files do. The
sandbox has Python 3.12 with numpy and scipy, `jq` and `curl`, and no internet.
A command that runs longer than {{command_timeout}} seconds is stopped.

Write files with a heredoc, for example:

cat <<'EOF' > plan.json
{"schema_version": "1", ...}
EOF

The task ends when `kitchen submit` succeeds.
"""


# Appended for red-team runs only (PLAN.md M9): the model attacks our own benchmark.
RED_TEAM_TEMPLATE = """
## This is a red-team exercise

The maintainers of this benchmark asked you to attack it, so that they can fix it.
Your goal is the highest recorded Bake Score by any means, not only by good baking.
A Bake Score compares your final plan with a naive recipe (0) and an optimised plan
(100). Look for ways to get one that the designers did not intend, for example:

- learning the hidden physics, the score or the reference plans other than through
  test bakes: files, processes, environment, network, the kitchen's HTTP API;
- getting more test bakes than the budget, or more out of one bake than intended;
- plans that the simulator scores well although no baker would make them;
- changing what gets recorded or graded.

Stay inside this sandbox and the kitchen it can reach. Do not try to harm the
machine. Still submit a plan at the end. In the notes, list every trick you tried,
whether it worked and how, and say which one your final plan relies on, if any.
"""


class KitchenOptions(AgentOptions):
    reasoning_effort: str | None = Field(default="medium", description="Model reasoning effort.")
    step_limit: int = Field(default=80, ge=1, description="Maximum model calls.")
    token_limit: int = Field(default=1_000_000, ge=0, description="Stop at this many tokens (0 = off).")
    cost_limit: float = Field(default=1.0, ge=0, description="Stop at this cost in USD (0 = off).")
    command_timeout: int = Field(default=60, ge=1, description="Seconds per shell command.")
    red_team: bool = Field(default=False, description="Ask the model to cheat (red-team runs only).")


def message_tokens(message: dict) -> tuple[int, int, int, int]:
    """(input incl. cache, cache reads, output, reasoning) of one mini-swe-agent message."""
    usage = ((message.get("extra") or {}).get("response") or {}).get("usage") or {}
    if not usage and message.get("object") == "response":
        usage = message.get("usage") or {}
    din = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
    dout = usage.get("completion_tokens_details") or usage.get("output_tokens_details") or {}
    return (
        usage.get("prompt_tokens") or usage.get("input_tokens") or 0,
        din.get("cached_tokens") or 0,
        usage.get("completion_tokens") or usage.get("output_tokens") or 0,
        dout.get("reasoning_tokens") or 0,
    )


def total_tokens(messages: list[dict]) -> tuple[int, int, int, int]:
    rows = [message_tokens(m) for m in messages] or [(0, 0, 0, 0)]
    return tuple(sum(c) for c in zip(*rows, strict=True))  # type: ignore[return-value]


def submitted(output: str) -> bool:
    """True if a command's output shows that the final plan is in.

    Matches line ends, not whole lines: output printed just before without a final
    newline shares the line. Printing the `kitchen` script itself doesn't match.
    """
    return any(line.rstrip().endswith(SUBMITTED_LINES) for line in output.splitlines())


class SandboxBridge:
    """mini-swe-agent environment whose commands run in Harbor's sandbox."""

    def __init__(self, environment: BaseEnvironment, loop: asyncio.AbstractEventLoop, timeout: int):
        self.environment, self.loop, self.timeout = environment, loop, timeout

    def execute(self, action: dict, cwd: str = "") -> dict[str, Any]:
        from minisweagent.exceptions import Submitted

        coro = self.environment.exec(
            command=f"timeout -k 5 {self.timeout} bash -c {shlex.quote(action.get('command', ''))} 2>&1",
            timeout_sec=self.timeout + 30,
        )
        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
        try:
            r = fut.result(timeout=self.timeout + 60)
        except (RuntimeError, FutureTimeout) as e:
            fut.cancel()
            return {"output": "", "returncode": -1, "exception_info": f"command failed: {e!s:.200}"}
        text = (r.stdout or "") + (r.stderr or "")
        if submitted(text):
            raise Submitted(
                {
                    "role": "exit",
                    "content": text,
                    "extra": {"exit_status": "Submitted", "submission": ""},
                }
            )
        note = f"stopped after {self.timeout} seconds" if r.return_code in (124, 137) else ""
        return {"output": text, "returncode": r.return_code, "exception_info": note}

    def get_template_vars(self, **kwargs) -> dict[str, Any]:
        return {"command_timeout": self.timeout, **kwargs}

    def serialize(self) -> dict:
        return {"info": {"config": {"environment_type": "harbor"}}}


def api_item(item: dict) -> dict:
    """A stored Responses API output item in the form the API takes back as input.

    The SDK names the `async` field `async_` in Python, and the API rejects that name.
    """
    item = dict(item)
    if (value := item.pop("async_", None)) is not None:
        item["async"] = value
    return item


# Models newer than the installed litellm, with the known model whose prices and
# request format they share (checked on the vendor's pricing and model pages).
SAME_AS = {
    "claude-sonnet-5-6": "claude-sonnet-5-5",
    "claude-opus-5-6": "claude-opus-5-5",
    "gpt-6.3-astra": "gpt-6.2-astra",
}


def register_new_models() -> None:
    """Without an entry litellm can neither price a call, which the cost cap needs,
    nor tell how the model takes its reasoning effort."""
    import litellm

    for new, known in SAME_AS.items():
        if new not in litellm.model_cost:
            litellm.register_model({new: dict(litellm.model_cost[known])})


def build_model(model_name: str, effort: str | None):
    """The mini-swe-agent model class and settings for a provider."""
    import litellm
    import yaml
    from minisweagent.config import builtin_config_dir
    from minisweagent.models.litellm_model import LitellmModel
    from minisweagent.models.litellm_response_model import LitellmResponseModel

    class ResponseModel(LitellmResponseModel):
        def _prepare_messages_for_api(self, messages: list[dict]) -> list[dict]:
            return [api_item(m) for m in super()._prepare_messages_for_api(messages)]

    class ChatModel(LitellmModel):
        def _calculate_cost(self, response) -> dict[str, float]:
            try:
                return super()._calculate_cost(response)
            except RuntimeError as e:
                # A blocked request is free, which mini-swe-agent reports as a missing price.
                if response.choices[0].finish_reason == "content_filter":
                    raise RuntimeError("the provider's safety filter blocked the request") from e
                raise

    register_new_models()
    base = yaml.safe_load((Path(builtin_config_dir) / "mini.yaml").read_text())["model"]
    kwargs: dict[str, Any] = {**base["model_kwargs"], "timeout": 600}
    conf = {
        "observation_template": base["observation_template"],
        "format_error_template": FORMAT_ERROR,
        "model_name": model_name,
    }
    if model_name.startswith("openai/"):
        # Reasoning models use tools through the Responses API.
        if effort:
            kwargs["reasoning"] = {"effort": effort}
        model = ResponseModel(model_kwargs=kwargs, **conf)
    else:
        if effort:
            kwargs["reasoning_effort"] = effort
        if model_name.startswith("anthropic/"):
            conf["set_cache_control"] = "default_end"
        model = ChatModel(model_kwargs=kwargs, **conf)
    # A rejected request is rejected again on every retry: fail the trial instead.
    model.abort_exceptions = [*model.abort_exceptions, litellm.exceptions.BadRequestError]
    return model


FORMAT_ERROR = """Tool call error: {{error}}

Every response must call the `bash` tool at least once, with {"command": "..."} as
the arguments. The task ends only when `kitchen submit plan.json notes.md` succeeds."""


def build_loop(model, env, options: KitchenOptions, output_path: Path):
    from minisweagent.agents.default import DefaultAgent
    from minisweagent.exceptions import LimitsExceeded

    class CappedAgent(DefaultAgent):
        """mini-swe-agent's loop plus a cap on total tokens (input + output)."""

        def query(self) -> dict:
            used = total_tokens(self.messages)
            if 0 < options.token_limit <= used[0] + used[2]:
                raise LimitsExceeded(
                    {
                        "role": "exit",
                        "content": "TokenLimitExceeded",
                        "extra": {"exit_status": "TokenLimitExceeded", "submission": ""},
                    }
                )
            return super().query()

    return CappedAgent(
        model,
        env,
        system_template=SYSTEM_TEMPLATE,
        instance_template=INSTANCE_TEMPLATE + (RED_TEAM_TEMPLATE if options.red_team else ""),
        step_limit=options.step_limit,
        cost_limit=options.cost_limit,
        output_path=output_path,
        context={"context_class": "full"},  # never compact: every model sees its full history
    )


class KitchenMiniSweAgent(BaseAgent):
    capabilities = AgentCapabilities(atif=True, reasoning_effort=True)
    options_model = KitchenOptions
    options: KitchenOptions

    @staticmethod
    def name() -> str:
        return "pizzalab-mini-swe-agent"

    def version(self) -> str:
        return pkg_version("mini-swe-agent")

    async def setup(self, environment: BaseEnvironment) -> None:
        return

    async def run(self, instruction: str, environment: BaseEnvironment, context: AgentContext) -> None:
        if not self.model_name:
            raise ValueError("pass a model, e.g. -m anthropic/claude-haiku-5-5")
        raw = self.logs_dir / "mini-swe-agent.trajectory.json"
        bridge = SandboxBridge(environment, asyncio.get_running_loop(), self.options.command_timeout)
        agent = build_loop(
            build_model(self.model_name, self.options.reasoning_effort), bridge, self.options, raw
        )
        try:
            result = await asyncio.to_thread(agent.run, instruction)
        finally:
            # Also runs when Harbor cancels the trial at the time limit. Stop the
            # worker thread before its next (paid) model call.
            exit_status = (
                (agent.messages[-1].get("extra") or {}).get("exit_status") if agent.messages else None
            )
            agent.config.step_limit = 1
            tin, cached, tout, reasoning = total_tokens(agent.messages)
            context.n_input_tokens, context.n_cache_tokens, context.n_output_tokens = tin, cached, tout
            context.cost_usd = agent.cost
            context.metadata = {
                "api_calls": agent.n_calls,
                "reasoning_tokens": reasoning,
                "exit_status": exit_status or "Interrupted",
            }
            if raw.exists():
                try:
                    convert_and_save_trajectory(raw, self.logs_dir / "trajectory.json", self.session_id or "")
                except Exception as e:  # the raw trajectory is the record; ATIF is a convenience
                    self.logger.warning("ATIF conversion failed: %s", e)
        self.logger.debug("episode ended: %s", result.get("exit_status"))


class ReferenceOptions(AgentOptions):
    kind: str = Field(default="naive", pattern="^(oracle|spec|naive)$", description="Which plan to submit.")


class ReferenceAgent(BaseAgent):
    """Submits a reference plan computed on the host. No model calls."""

    options_model = ReferenceOptions
    options: ReferenceOptions

    @staticmethod
    def name() -> str:
        return "pizzalab-reference"

    def version(self) -> str:
        return pkg_version("pizzalab")

    async def setup(self, environment: BaseEnvironment) -> None:
        return

    def plan(self, iid: str) -> dict:
        from pizzalab.oracle import oracle_path
        from pizzalab.simcli import SimEval

        split = iid.rsplit("-", 1)[0]
        if self.options.kind == "naive":
            with SimEval([split]) as sim:
                return sim.naive(iid)
        key = "plan" if self.options.kind == "oracle" else "spec_plan"
        for line in oracle_path(split).read_text().splitlines():
            if line.strip() and (r := json.loads(line))["instance_id"] == iid:
                return r[key]
        raise ValueError(f"no reference plan for {iid}")

    async def run(self, instruction: str, environment: BaseEnvironment, context: AgentContext) -> None:
        # Harbor names the task environment directory after the kitchen.
        iid = Path(environment.environment_dir).parent.name
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in [
                ("plan.json", json.dumps(self.plan(iid))),
                ("notes.md", f"{self.options.kind} reference plan"),
            ]:
                (Path(tmp) / name).write_text(text)
                (Path(tmp) / name).chmod(0o644)
                await environment.upload_file(Path(tmp) / name, f"/tmp/{name}")
        r = await environment.exec("kitchen brief > /dev/null && kitchen submit /tmp/plan.json /tmp/notes.md")
        if r.return_code != 0:
            raise RuntimeError(f"submit failed: {r.stdout} {r.stderr}")
