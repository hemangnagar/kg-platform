"""LLM providers for the text lane, plus pricing and the spend guard.

Providers: ``offline`` (recorded answers, free, used by tests and dry runs),
``anthropic`` (Message Batches, half price), ``anthropic_sync`` (one request at
a time, for small runs), ``ollama`` (local model, free).
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

# USD per million tokens, standard (non-batch) rates. Batches are half price.
PRICES = {
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50, "cache_read": 0.01, "cache_write": 0.125},
    "claude-sonnet-5-5": {"input": 2.00, "output": 10.00, "cache_read": 0.10, "cache_write": 2.50},
    "claude-opus-5-5": {"input": 4.00, "output": 20.00, "cache_read": 0.20, "cache_write": 5.00},
}
BATCH_DISCOUNT = 0.5


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class LLMRequest:
    custom_id: str
    system: str
    user: str
    schema: dict
    doc_ids: list[str]
    max_tokens: int = 8000


@dataclass
class LLMResult:
    custom_id: str
    status: str  # ok | refusal | error | truncated
    data: dict | None = None
    usage: dict = field(default_factory=dict)
    error: str | None = None


def price_of(model: str) -> dict:
    if model not in PRICES:
        raise KeyError(f"no price for {model}; add it to kg/providers.py PRICES before a paid run")
    return PRICES[model]


def cost_of(model: str, usage: dict, batch: bool) -> float:
    p = price_of(model)
    m = BATCH_DISCOUNT if batch else 1.0
    c = (
        usage.get("input_tokens", 0) * p["input"]
        + usage.get("cache_read_input_tokens", 0) * p["cache_read"]
        + usage.get("cache_creation_input_tokens", 0) * p["cache_write"]
        + usage.get("output_tokens", 0) * p["output"]
    ) / 1_000_000
    return c * m


def rough_tokens(text: str) -> int:
    return max(1, len(text) // 4)


class SpendGuard:
    """Refuses any paid call that would push recorded spend past the cap."""

    def __init__(self, store, cap_usd: float, run_id: str):
        self.store, self.cap, self.run_id = store, cap_usd, run_id

    def reserve(self, amount: float):
        spent = self.store.total_spend()
        if spent + amount > self.cap:
            raise BudgetExceeded(
                f"stopping: this step would cost about ${amount:.2f}; spent so far ${spent:.2f}; cap ${self.cap:.2f}"
            )

    def record(self, provider, model, kind, usage, cost, reserved=0.0):
        self.store.record_spend(self.run_id, provider, model, kind, usage, cost, reserved)


# ---------------------------------------------------------------- offline
class OfflineProvider:
    """Answers from recorded per-document outputs in <pack>/fixtures/llm/<doc>.json.

    Documents without a recording get an empty extraction. Never touches the network.
    """

    name = "offline"
    paid = False

    def __init__(self, fixtures_dir: Path, model: str = "offline"):
        self.dir = fixtures_dir
        self.model = model

    @staticmethod
    def fixture_name(doc_id: str) -> str:
        return re.sub(r"[^A-Za-z0-9._-]+", "_", doc_id) + ".json"

    def run(self, requests: list[LLMRequest], guard: SpendGuard | None = None, log=print) -> list[LLMResult]:
        out = []
        for r in requests:
            docs = []
            for d in r.doc_ids:
                f = self.dir / self.fixture_name(d)
                if f.exists():
                    rec = json.loads(f.read_text())
                    rec["doc_id"] = d
                    docs.append(rec)
                else:
                    docs.append({"doc_id": d, "entities": [], "relationships": [], "flags": []})
            usage = {"input_tokens": rough_tokens(r.system) + rough_tokens(r.user),
                     "output_tokens": rough_tokens(json.dumps(docs))}
            out.append(LLMResult(r.custom_id, "ok", {"documents": docs}, usage))
        return out


# ---------------------------------------------------------------- anthropic
def _anthropic_params(model: str, effort: str, r: LLMRequest) -> dict:
    return {
        "model": model,
        "max_tokens": r.max_tokens,
        "system": [{"type": "text", "text": r.system, "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": r.user}],
        "thinking": {"type": "disabled"},
        "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": r.schema}},
    }


def _usage_dict(u) -> dict:
    if u is None:
        return {}
    keys = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    return {k: int(getattr(u, k, 0) or 0) for k in keys}


def _parse_message(custom_id: str, msg) -> LLMResult:
    usage = _usage_dict(getattr(msg, "usage", None))
    if msg.stop_reason == "refusal":
        return LLMResult(custom_id, "refusal", usage=usage)
    text = next((b.text for b in msg.content if getattr(b, "type", "") == "text"), None)
    if msg.stop_reason == "max_tokens":
        return LLMResult(custom_id, "truncated", usage=usage, error="hit max_tokens")
    try:
        return LLMResult(custom_id, "ok", json.loads(text or ""), usage)
    except json.JSONDecodeError as e:
        return LLMResult(custom_id, "error", usage=usage, error=f"bad JSON: {e}")


class AnthropicProvider:
    """Claude through Message Batches (default) or one request at a time.

    Credentials come from the environment (``ANTHROPIC_API_KEY``) or ``ant auth login``.
    """

    name = "anthropic"
    paid = True

    def __init__(self, model: str, effort: str = "low", batch: bool = True, poll_seconds: int = 30):
        import anthropic

        self.client = anthropic.Anthropic()
        self.model, self.effort, self.batch, self.poll = model, effort, batch, poll_seconds
        price_of(model)

    def estimate(self, requests: list[LLMRequest], out_tokens_per_doc: int) -> float:
        p = price_of(self.model)
        m = BATCH_DISCOUNT if self.batch else 1.0
        total = 0.0
        for i, r in enumerate(requests):
            sys_t = rough_tokens(r.system)
            sys_cost = sys_t * (p["cache_write"] if i == 0 else p["cache_read"])
            total += (sys_cost + rough_tokens(r.user) * p["input"] + out_tokens_per_doc * len(r.doc_ids) * p["output"])
        return total * m / 1_000_000

    def run(self, requests: list[LLMRequest], guard: SpendGuard, log=print, out_tokens_per_doc: int = 350):
        guard.reserve(self.estimate(requests, out_tokens_per_doc))
        if not self.batch:
            return [self._one(r, guard) for r in requests]
        from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
        from anthropic.types.messages.batch_create_params import Request

        import hashlib

        out: list[LLMResult] = []
        # 1,000 requests of 20 emails is roughly 45 MB, well inside the batch size limit
        for i in range(0, len(requests), 1_000):
            chunk = requests[i : i + 1_000]
            # Remember the batch id before waiting, so a crash never pays for the same batch twice.
            key = "batch|" + hashlib.sha1("|".join(sorted(r.custom_id for r in chunk)).encode()).hexdigest()
            known = guard.store.cache_get(key)
            if known:
                batch_id = known[0]["batch_id"]
                log(f"  picking up batch {batch_id} from an earlier run")
            else:
                batch = self.client.messages.batches.create(requests=[
                    Request(custom_id=r.custom_id,
                            params=MessageCreateParamsNonStreaming(**_anthropic_params(self.model, self.effort, r)))
                    for r in chunk
                ])
                batch_id = batch.id
                guard.store.cache_put(key, {"batch_id": batch_id}, {})
                guard.store.db.commit()
                log(f"  submitted batch {batch_id} with {len(chunk)} requests")
            import anthropic

            polls = 0
            while True:
                try:
                    b = self.client.messages.batches.retrieve(batch_id)
                except (anthropic.APIConnectionError, anthropic.InternalServerError, anthropic.RateLimitError) as e:
                    log(f"  could not check batch {batch_id} ({type(e).__name__}); trying again")
                    time.sleep(self.poll)
                    continue
                if b.processing_status == "ended":
                    break
                c = b.request_counts
                if polls % 10 == 0:
                    log(f"  batch {batch_id}: {c.processing} processing, {c.succeeded} done, {c.errored} errored")
                polls += 1
                time.sleep(self.poll)
            batch = b
            seen = set()
            for res in self.client.messages.batches.results(batch.id):
                seen.add(res.custom_id)
                kind = res.result.type
                if kind == "succeeded":
                    r = _parse_message(res.custom_id, res.result.message)
                    guard.record(self.name, self.model, "batch", r.usage, cost_of(self.model, r.usage, True))
                    out.append(r)
                else:
                    err = getattr(getattr(res.result, "error", None), "error", None)
                    out.append(LLMResult(res.custom_id, "error", error=f"{kind}: {getattr(err, 'message', '')}"))
            for r in chunk:
                if r.custom_id not in seen:
                    out.append(LLMResult(r.custom_id, "error", error="no result returned"))
        return out

    def _one(self, r: LLMRequest, guard: SpendGuard) -> LLMResult:
        import anthropic

        try:
            msg = self.client.messages.create(**_anthropic_params(self.model, self.effort, r))
        except anthropic.APIError as e:
            return LLMResult(r.custom_id, "error", error=str(e))
        res = _parse_message(r.custom_id, msg)
        guard.record("anthropic_sync", self.model, "sync", res.usage, cost_of(self.model, res.usage, False))
        return res


# ---------------------------------------------------------------- ollama
class OllamaProvider:
    name = "ollama"
    paid = False

    def __init__(self, model: str, host: str = "http://127.0.0.1:11434"):
        self.model, self.host = model, host.rstrip("/")

    def run(self, requests: list[LLMRequest], guard: SpendGuard | None = None, log=print) -> list[LLMResult]:
        out = []
        with httpx.Client(timeout=600) as c:
            for r in requests:
                try:
                    resp = c.post(f"{self.host}/api/chat", json={
                        "model": self.model, "stream": False, "format": r.schema,
                        "messages": [{"role": "system", "content": r.system}, {"role": "user", "content": r.user}],
                        "options": {"temperature": 0},
                    })
                    resp.raise_for_status()
                    body = resp.json()
                    data = json.loads(body["message"]["content"])
                    usage = {"input_tokens": body.get("prompt_eval_count", 0), "output_tokens": body.get("eval_count", 0)}
                    out.append(LLMResult(r.custom_id, "ok", data, usage))
                except Exception as e:  # noqa: BLE001 - report and move on
                    out.append(LLMResult(r.custom_id, "error", error=str(e)))
        return out


def make_provider(kind: str, pack, model: str | None = None):
    x = pack.extract
    if kind == "offline":
        return OfflineProvider(pack.root / "fixtures" / "llm")
    if kind == "anthropic":
        return AnthropicProvider(model or x.model, x.effort, batch=True)
    if kind == "anthropic_sync":
        return AnthropicProvider(model or x.model, x.effort, batch=False)
    if kind == "ollama":
        return OllamaProvider(model or "llama3.1")
    raise ValueError(f"unknown provider {kind}")
