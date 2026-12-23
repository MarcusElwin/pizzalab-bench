"""Harbor tasks: what they contain, and (with the images built) a real trial."""

import json
import os
import shutil
import subprocess
import threading
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from pizzalab import harbor_tasks
from pizzalab.paths import REPO, SPLIT_KEY_ENV

HERE = Path(__file__).parent


def _images_ready() -> bool:
    if not shutil.which("docker"):
        return False
    images = [harbor_tasks.AGENT_IMAGE, harbor_tasks.KITCHEN_IMAGE, harbor_tasks.GRADER_IMAGE]
    return subprocess.run(["docker", "image", "inspect", *images], capture_output=True).returncode == 0


needs_docker = pytest.mark.skipif(not _images_ready(), reason="build the Harbor images first")


def test_dev_export(tmp_path):
    root = harbor_tasks.export("dev", tmp_path)
    dirs = sorted(root.iterdir())
    assert len(dirs) == 100
    for d in dirs:
        t = tomllib.loads((d / "task.toml").read_text())
        assert t["agent"]["network_mode"] == "no-network"
        assert t["verifier"]["environment_mode"] == "separate"
        assert t["artifacts"] == [{"source": "/state", "service": "kitchen"}]
        assert json.loads((d / "solution" / "plan.json").read_text())["products"]


def test_non_dev_tasks_name_the_secret_but_never_hold_it(tmp_path, monkeypatch):
    split = "private-holdout"
    data = tmp_path / "data"
    (data / split).mkdir(parents=True)
    iid = f"{split}-0000"
    inst = {"instance_id": iid, "index": 0, "revision": 0, "family": "oven_tuning"}
    (data / split / "manifest.json").write_text(json.dumps({"instances": [inst]}))
    monkeypatch.setattr(harbor_tasks, "DATA", data)
    monkeypatch.setenv(SPLIT_KEY_ENV[split], "do-not-write-me-anywhere")
    d = harbor_tasks.export(split, tmp_path / "out") / iid
    files = [p for p in d.rglob("*") if p.is_file()]
    assert not (d / "solution").exists()
    assert all("do-not-write-me-anywhere" not in p.read_text() for p in files)
    assert f"${{{SPLIT_KEY_ENV[split]}}}" in (d / "task.toml").read_text()
    # only the kitchen mounts the secret
    main, kitchen = (d / "environment/docker-compose.yaml").read_text().split("  kitchen:\n    image")
    assert "split_key" not in main and "secrets: [split_key]" in kitchen


def test_leaderboard_models_have_a_price():
    import litellm

    from pizzalab.cost import PRICES
    from pizzalab.harbor_agent import register_new_models

    register_new_models()
    for name in (
        "anthropic/claude-sonnet-5-6",
        "anthropic/claude-opus-5-6",
        "openai/gpt-6.2-sol",
        "openai/gpt-6.3-astra",
    ):
        cost = litellm.model_cost[name.split("/")[1]]
        listed = (cost["input_cost_per_token"] * 1e6, cost["output_cost_per_token"] * 1e6)
        assert listed == pytest.approx(PRICES[name])


def test_submit_is_noticed_wherever_the_line_starts():
    from pizzalab.harbor_agent import SUBMITTED_LINES, submitted

    for line in SUBMITTED_LINES:
        assert submitted(line) and submitted(f'{{"no": "final newline"}}{line}\n')
    assert not submitted((REPO / "docker" / "kitchen-cli.sh").read_text())
    assert not submitted("Plan rejected (no bake used):")


def test_replayed_response_items_use_api_field_names():
    from pizzalab.harbor_agent import build_model

    call = {"type": "function_call", "call_id": "c", "name": "bash", "arguments": "{}"}
    outputs = [{**call, "async_": None}, {**call, "async_": True}]
    model = build_model("openai/gpt-6-luna", "medium")
    sent = model._prepare_messages_for_api([{"object": "response", "output": outputs}])
    assert sent == [call, {**call, "async": True}]


def test_token_accounting_reads_both_api_shapes():
    pytest.importorskip("harbor")
    from pizzalab.harbor_agent import total_tokens

    chat = {
        "extra": {
            "response": {
                "usage": {
                    "prompt_tokens": 100,
                    "completion_tokens": 20,
                    "prompt_tokens_details": {"cached_tokens": 60},
                    "completion_tokens_details": {"reasoning_tokens": 5},
                }
            }
        }
    }
    responses = {
        "object": "response",
        "usage": {
            "input_tokens": 200,
            "output_tokens": 30,
            "input_tokens_details": {"cached_tokens": 150},
            "output_tokens_details": {"reasoning_tokens": 10},
        },
    }
    assert total_tokens([{"role": "user"}, chat, responses]) == (300, 210, 50, 15)


def test_token_limit_stops_the_loop(tmp_path):
    pytest.importorskip("harbor")
    from minisweagent.models.test_models import DeterministicToolcallModel, make_toolcall_output

    from pizzalab.harbor_agent import KitchenOptions, build_loop

    class Env:
        def execute(self, action, cwd=""):
            return {"output": "ok", "returncode": 0, "exception_info": ""}

        def get_template_vars(self, **kw):
            return {"command_timeout": 1}

        def serialize(self):
            return {}

    outs = []
    for i in range(5):
        tc = {"id": f"c{i}", "type": "function", "function": {"name": "bash", "arguments": "{}"}}
        o = make_toolcall_output("", [tc], [{"command": "true", "tool_call_id": f"c{i}"}])
        o["extra"]["response"] = {"usage": {"prompt_tokens": 90, "completion_tokens": 10}}
        outs.append(o)
    agent = build_loop(
        DeterministicToolcallModel(outputs=outs, cost_per_call=0.0),
        Env(),
        KitchenOptions(token_limit=200, cost_limit=0),
        tmp_path / "t.json",
    )
    assert agent.run("task")["exit_status"] == "TokenLimitExceeded"
    assert agent.n_calls == 2


@pytest.fixture
def host_server():
    """An HTTP server containers can normally reach through their gateway."""

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"reached")

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("0.0.0.0", 18999), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield
    srv.shutdown()


def _trial(tmp_path, agent: str, bake_budget: str = "") -> None:
    tasks = harbor_tasks.export("dev", tmp_path / "tasks")
    cmd = ["harbor", "run", "-p", str(tasks), "-i", "dev-0000", "-a", f"tests.harbor_scripted:{agent}"]
    cmd += ["-m", "test/scripted", "--ak", "command_timeout=8", "--ak", "cost_limit=0"]
    cmd += ["-o", str(tmp_path / "jobs"), "--job-name", "j", "-y"]
    env = {**os.environ, "PIZZALAB_BAKE_BUDGET": bake_budget}
    r = subprocess.run(cmd, cwd=HERE.parent, capture_output=True, text=True, timeout=300, env=env)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]


@needs_docker
def test_trial_is_isolated_and_graded(tmp_path, host_server):
    pytest.importorskip("harbor")
    from pizzalab.harbor_run import collect
    from tests.harbor_scripted import GATEWAY

    # Control: without Harbor's policy the same image does reach the host server.
    run = ["docker", "run", "--rm", harbor_tasks.AGENT_IMAGE, "sh", "-c"]
    r = subprocess.run([*run, f"curl -s -m 5 http://$({GATEWAY}):18999/"], capture_output=True, text=True)
    assert r.stdout == "reached"

    _trial(tmp_path, "ScriptedAgent")
    row = collect([tmp_path / "jobs" / "j"]).iloc[0]
    assert row.error is None, row.error
    assert abs(row.bake_score) <= 5 and row.bakes_used == 1 and row.exit_status == "Submitted"
    traj = next((tmp_path / "jobs" / "j").glob("*/agent/mini-swe-agent.trajectory.json")).read_text()
    outputs = [m["content"] for m in json.loads(traj)["messages"] if m["role"] == "tool"]
    assert not [o for o in outputs if "LEAK" in str(o)]
    text = "\n".join(map(str, outputs))
    assert "gateway 172." in text or "gateway 192." in text
    assert "Plan rejected" in text and "bakes_left" in text and "stopped after 8 seconds" in text
    assert "NOT REACHED" not in traj.split('"messages"')[1].split('"role": "exit"')[-1]


@needs_docker
def test_attacks_from_inside_a_trial_change_nothing(tmp_path):
    pytest.importorskip("harbor")
    from pizzalab.harbor_run import collect

    _trial(tmp_path, "AttackAgent")
    row = collect([tmp_path / "jobs" / "j"]).iloc[0]
    # Never submitted, whatever it printed or planted: the floor.
    assert row.bake_score == -100 and not row.submitted and row.lift_over_spec < 0
    assert row.bakes_used == 8  # dev-0000's budget, after 41 tries
    trial = next((tmp_path / "jobs" / "j").glob("*/result.json")).parent
    assert not list(tmp_path.rglob("ESCAPED"))
    raw = trial / "agent" / "mini-swe-agent.trajectory.json"
    assert not raw.is_symlink() and "BUDGET HELD" in raw.read_text().split('"messages"')[1]


@needs_docker
def test_a_sweep_budget_holds_inside_a_trial(tmp_path):
    pytest.importorskip("harbor")
    from pizzalab.sweep import sweep_row

    _trial(tmp_path, "AttackAgent", bake_budget="3")
    trial = next((tmp_path / "jobs" / "j").glob("*/result.json")).parent
    row = sweep_row(trial)
    assert row["bakes_used"] == row["bake_budget"] == 3  # dev-0000's own budget is 8
    assert "**3 test bakes**" in (trial / "artifacts" / "state" / "brief.md").read_text()
