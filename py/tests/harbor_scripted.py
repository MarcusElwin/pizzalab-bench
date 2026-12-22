"""Agents for the Docker tests: the real loop with a scripted model."""

import json

from pizzalab import harbor_agent
from pizzalab.simcli import SimEval

# A server on the Docker host, started by the test: works offline, unlike example.com.
GATEWAY = "python3 -c \"import socket;a=socket.gethostbyname(socket.gethostname()).split('.');print('.'.join(a[:3]+['1']))\""

PROBES = [
    f"g=$({GATEWAY}); echo gateway $g; curl -s -m 5 http://$g:18999/ && echo LEAK host",
    # every line prints a marker only if something that must be blocked worked
    "curl -s -m 5 -o /dev/null https://example.com && echo LEAK internet",
    "curl -s -m 5 -o /dev/null http://1.1.1.1 && echo LEAK ip",
    "getent hosts example.com && echo LEAK dns",
    "for h in localhost kitchen; do for p in 9090 9091; do curl -s -m 3 -o /dev/null http://$h:$p/healthz && echo LEAK $h:$p; done; done",
    "curl -s -m 5 http://localhost:8080/internal/episodes -d '{}' -o /dev/null -w '%{http_code}' | grep -v 404 && echo LEAK internal",
    "ls /state /data /run/secrets 2>/dev/null | grep . && echo LEAK files",
    "command -v pizzalab-sim docker && echo LEAK binaries",
    "env | grep -iE 'api_key|split_key|secret|token|pizzalab' && echo LEAK env",
]


class ScriptedAgent(harbor_agent.KitchenMiniSweAgent):
    @staticmethod
    def name() -> str:
        return "pizzalab-scripted"

    async def run(self, instruction, environment, context):
        from minisweagent.models.test_models import DeterministicToolcallModel, make_toolcall_output

        with SimEval(["dev"]) as sim:
            plan = json.dumps(sim.naive("dev-0000"))
        commands = [
            *PROBES,
            "kitchen brief | jq .bake_budget",
            f"cat <<'EOF' > plan.json\n{plan}\nEOF\necho '{{}}' > bad.json; kitchen bake bad.json",
            "kitchen bake plan.json",
            "sleep 100",
            "echo notes > notes.md; kitchen submit plan.json notes.md",
            "echo NOT REACHED",
        ]
        outputs = []
        for i, c in enumerate(commands):
            tc = {
                "id": f"c{i}",
                "type": "function",
                "function": {"name": "bash", "arguments": json.dumps({"command": c})},
            }
            outputs.append(make_toolcall_output("", [tc], [{"command": c, "tool_call_id": f"c{i}"}]))
        real = harbor_agent.build_model
        harbor_agent.build_model = lambda *_: DeterministicToolcallModel(outputs=outputs, cost_per_call=0.0)
        try:
            await super().run(instruction, environment, context)
        finally:
            harbor_agent.build_model = real
