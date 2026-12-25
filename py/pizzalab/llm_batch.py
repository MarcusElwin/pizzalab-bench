"""One batch of structured-output requests at any of three vendors, at batch prices.

The official SDKs are imported only when used (`uv sync --extra judges`). Every vendor
gets the same system prompt, user text and JSON schema. Finished answers are kept in a
folder, keyed by what was asked, so a rerun pays only for what is missing; the batch id
is saved before waiting, so an interrupted run picks its batch up again.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from pizzalab.cost import PRICES

BATCH_DISCOUNT = 0.5
KEYS = {"anthropic": ("ANTHROPIC_API_KEY", "ANTHROPIC_KEY"), "openai": ("OPENAI_API_KEY",)}
KEYS["google"] = ("GEMINI_API_KEY",)
MAX_OUTPUT = 16_000


@dataclass(frozen=True)
class Request:
    system: str
    user: str
    schema: str  # JSON text, so that a request can be hashed
    schema_name: str
    effort: str = "medium"

    def id(self, model: str) -> str:
        text = json.dumps([model, self.system, self.user, self.schema, self.effort])
        return hashlib.sha256(text.encode()).hexdigest()[:40]

    def tokens(self) -> int:
        """Two characters a token: Claude's token counter gives that for these number-heavy logs."""
        return (len(self.system) + len(self.user) + len(self.schema)) // 2


def api_key(vendor: str) -> str | None:
    return next((os.environ[k] for k in KEYS[vendor] if os.environ.get(k)), None)


def batch_price(model: str) -> tuple[float, float]:
    pin, pout = PRICES[model]
    return pin * BATCH_DISCOUNT, pout * BATCH_DISCOUNT


def estimate(requests: list[Request], model: str, output_tokens: int) -> float:
    pin, pout = batch_price(model)
    return (sum(r.tokens() for r in requests) * pin + len(requests) * output_tokens * pout) / 1e6


# --- vendors: submit(client, model, {id: request}) -> batch id; fetch(client, id) -> None | answers
# An answer is {"text": str | None, "input_tokens", "output_tokens", "error": str | None}.


class Anthropic:
    def __init__(self, key: str):
        import anthropic

        # The base URL is explicit because cloud sessions set ANTHROPIC_BASE_URL for themselves.
        self.client = anthropic.Anthropic(api_key=key, base_url="https://api.anthropic.com")

    def submit(self, model: str, requests: dict[str, Request]) -> str:
        batch = self.client.messages.batches.create(
            requests=[
                {
                    "custom_id": rid,
                    "params": {
                        "model": model,
                        "max_tokens": MAX_OUTPUT,
                        "system": r.system,
                        "messages": [{"role": "user", "content": r.user}],
                        "output_config": {
                            "effort": r.effort,
                            "format": {"type": "json_schema", "schema": json.loads(r.schema)},
                        },
                    },
                }
                for rid, r in requests.items()
            ]
        )
        return batch.id

    def fetch(self, batch_id: str) -> dict[str, dict] | None:
        if self.client.messages.batches.retrieve(batch_id).processing_status != "ended":
            return None
        out = {}
        for item in self.client.messages.batches.results(batch_id):
            if item.result.type != "succeeded":
                out[item.custom_id] = answer(error=item.result.type)
                continue
            m = item.result.message
            text = next((b.text for b in m.content if b.type == "text"), None)
            error = None if m.stop_reason == "end_turn" else m.stop_reason
            out[item.custom_id] = answer(text, m.usage.input_tokens, m.usage.output_tokens, error)
        return out


class OpenAI:
    def __init__(self, key: str):
        import openai

        self.client = openai.OpenAI(api_key=key)

    def submit(self, model: str, requests: dict[str, Request]) -> str:
        lines = [
            {
                "custom_id": rid,
                "method": "POST",
                "url": "/v1/responses",
                "body": {
                    "model": model,
                    "instructions": r.system,
                    "input": r.user,
                    "reasoning": {"effort": r.effort},
                    "max_output_tokens": MAX_OUTPUT,
                    "text": {
                        "format": {
                            "type": "json_schema",
                            "name": r.schema_name,
                            "schema": json.loads(r.schema),
                            "strict": True,
                        }
                    },
                },
            }
            for rid, r in requests.items()
        ]
        with _jsonl(lines) as path, open(path, "rb") as f:
            upload = self.client.files.create(file=f, purpose="batch")
        return self.client.batches.create(
            input_file_id=upload.id, endpoint="/v1/responses", completion_window="24h"
        ).id

    def fetch(self, batch_id: str) -> dict[str, dict] | None:
        batch = self.client.batches.retrieve(batch_id)
        if batch.status not in ("completed", "failed", "expired", "cancelled"):
            return None
        if batch.status == "failed":
            raise RuntimeError(f"OpenAI refused the batch: {batch.errors}")
        out = {}
        for file_id in filter(None, (batch.output_file_id, batch.error_file_id)):
            for line in self.client.files.content(file_id).text.splitlines():
                row = json.loads(line)
                out[row["custom_id"]] = self.parse(row)
        return out

    @staticmethod
    def parse(row: dict) -> dict:
        body = (row.get("response") or {}).get("body") or {}
        error = row.get("error") or body.get("error")
        usage = body.get("usage") or {}
        parts = [p for o in body.get("output") or [] if o["type"] == "message" for p in o["content"]]
        text = next((p["text"] for p in parts if p["type"] == "output_text"), None)
        if not error and body.get("status") != "completed":
            error = body.get("status") or "no answer"
        if not error and text is None:
            error = "refusal"
        error = str(error)[:200] if error else None
        return answer(text, usage.get("input_tokens", 0), usage.get("output_tokens", 0), error)


class Google:
    def __init__(self, key: str):
        from google import genai

        self.client = genai.Client(api_key=key)

    def submit(self, model: str, requests: dict[str, Request]) -> str:
        lines = [
            {
                "key": rid,
                "request": {
                    "system_instruction": {"parts": [{"text": r.system}]},
                    "contents": [{"role": "user", "parts": [{"text": r.user}]}],
                    "generation_config": {
                        "response_mime_type": "application/json",
                        "response_json_schema": json.loads(r.schema),
                        "max_output_tokens": MAX_OUTPUT,
                        "thinking_config": {"thinking_level": r.effort.upper()},
                    },
                },
            }
            for rid, r in requests.items()
        ]
        with _jsonl(lines) as path:
            upload = self.client.files.upload(file=path, config={"mime_type": "jsonl"})
        return self.client.batches.create(model=model, src=upload.name).name

    def fetch(self, batch_id: str) -> dict[str, dict] | None:
        job = self.client.batches.get(name=batch_id)
        state = job.state.name
        if state in ("JOB_STATE_FAILED", "JOB_STATE_CANCELLED", "JOB_STATE_EXPIRED"):
            raise RuntimeError(f"Gemini batch ended as {state}: {job.error}")
        if state != "JOB_STATE_SUCCEEDED":
            return None
        raw = self.client.files.download(file=job.dest.file_name).decode()
        rows = [json.loads(x) for x in raw.splitlines() if x.strip()]
        return {row["key"]: self.parse(row) for row in rows}

    @staticmethod
    def parse(row: dict) -> dict:
        r = row.get("response") or {}
        usage = r.get("usageMetadata") or r.get("usage_metadata") or {}

        def count(camel: str, snake: str) -> int:
            return usage.get(camel) or usage.get(snake) or 0

        first = (r.get("candidates") or [{}])[0]
        parts = (first.get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought")) or None
        finish = first.get("finishReason") or first.get("finish_reason")
        error = row.get("error") or (None if finish == "STOP" and text else finish or "no answer")
        out = count("candidatesTokenCount", "candidates_token_count")
        out += count("thoughtsTokenCount", "thoughts_token_count")
        return answer(
            text,
            count("promptTokenCount", "prompt_token_count"),
            out,
            str(error)[:200] if error else None,
        )


VENDORS = {"anthropic": Anthropic, "openai": OpenAI, "google": Google}


def answer(text=None, input_tokens=0, output_tokens=0, error=None) -> dict:
    return {"text": text, "input_tokens": input_tokens, "output_tokens": output_tokens, "error": error}


class _jsonl:
    def __init__(self, rows: list[dict]):
        self.rows = rows

    def __enter__(self) -> str:
        f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        with f:
            f.writelines(json.dumps(r) + "\n" for r in self.rows)
        self.path = f.name
        return self.path

    def __exit__(self, *exc) -> None:
        os.unlink(self.path)


class Store:
    """Answers and open batches on disk, so that nothing is paid for twice."""

    def __init__(self, folder: Path):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.file, self.open_file = folder / "answers.jsonl", folder / "open_batches.json"
        self.answers = {}
        if self.file.exists():
            for line in self.file.read_text().splitlines():
                row = json.loads(line)
                self.answers[row["id"]] = row

    def add(self, model: str, answers: dict[str, dict]) -> None:
        with self.file.open("a") as f:
            for rid, a in answers.items():
                self.answers[rid] = {"id": rid, "model": model, **a}
                f.write(json.dumps(self.answers[rid]) + "\n")

    def open_batches(self) -> dict[str, str]:
        return json.loads(self.open_file.read_text()) if self.open_file.exists() else {}

    def set_open(self, batches: dict[str, str]) -> None:
        self.open_file.write_text(json.dumps(batches))

    def missing(self, model: str, requests: list[Request]) -> list[Request]:
        def done(r):
            a = self.answers.get(r.id(model))
            return a and not a["error"]

        return [r for r in dict.fromkeys(requests) if not done(r)]

    def spent(self) -> float:
        total = 0.0
        for line in self.file.read_text().splitlines() if self.file.exists() else []:
            a = json.loads(line)
            pin, pout = batch_price(a["model"])
            total += (a["input_tokens"] * pin + a["output_tokens"] * pout) / 1e6
        return total


def collect_open(store: Store, clients: dict, wait: float = 60, log=print) -> None:
    """Wait for every open batch and keep its answers."""
    while batches := store.open_batches():
        for batch_id, model in list(batches.items()):
            vendor = model.split("/")[0]
            answers = clients[vendor].fetch(batch_id)
            if answers is None:
                continue
            store.add(model, answers)
            del batches[batch_id]
            store.set_open(batches)
            bad = sum(bool(a["error"]) for a in answers.values())
            log(f"{model}: {len(answers)} answers, {bad} failed")
        if batches:
            time.sleep(wait)


def run(store: Store, jobs: dict[str, list[Request]], clients: dict | None = None, wait: float = 60) -> None:
    """`jobs` = {model: requests}. Submits what is missing and waits for the answers."""
    models = [*jobs, *store.open_batches().values()]
    if clients is None:
        clients = {v: VENDORS[v](api_key(v)) for v in {m.split("/")[0] for m in models}}
    collect_open(store, clients, wait)
    for model, requests in jobs.items():
        todo = store.missing(model, requests)
        if not todo:
            continue
        vendor, name = model.split("/", 1)
        batch_id = clients[vendor].submit(name, {r.id(model): r for r in todo})
        store.set_open(store.open_batches() | {batch_id: model})
    collect_open(store, clients, wait)
