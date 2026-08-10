"""Thin Anthropic wrapper — one place to change the model, and one place to count cost.

Deliberately not a framework. Every LLM call in this repo goes through `complete()`,
so token spend and model choice are visible in a single file rather than scattered
across the pipeline.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

import anthropic
from dotenv import load_dotenv

load_dotenv()

MODEL = os.environ.get("KCA_MODEL", "claude-sonnet-4-5-20250929")

# Published per-million-token rates for the default model, used only to print a
# running cost estimate so the eval harness can report $/run alongside accuracy.
COST_PER_MTOK = {"input": 3.00, "output": 15.00}


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0

    def add(self, resp) -> None:
        self.input_tokens += resp.usage.input_tokens
        self.output_tokens += resp.usage.output_tokens
        self.calls += 1

    @property
    def cost_usd(self) -> float:
        return (
            self.input_tokens / 1e6 * COST_PER_MTOK["input"]
            + self.output_tokens / 1e6 * COST_PER_MTOK["output"]
        )

    def __str__(self) -> str:
        return (
            f"{self.calls} calls | {self.input_tokens} in / {self.output_tokens} out "
            f"| ~${self.cost_usd:.3f}"
        )


USAGE = Usage()

_client: anthropic.Anthropic | None = None


def client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    return _client


def complete(system: str, user: str, max_tokens: int = 2000, tools=None, tool_choice=None):
    """Single completion. Returns the raw response so Stage 5 can read tool blocks."""
    kwargs = dict(model=MODEL, max_tokens=max_tokens, system=system,
                  messages=[{"role": "user", "content": user}])
    if tools:
        kwargs["tools"] = tools
    if tool_choice:
        kwargs["tool_choice"] = tool_choice

    resp = client().messages.create(**kwargs)
    USAGE.add(resp)
    return resp


def text_of(resp) -> str:
    return "".join(b.text for b in resp.content if b.type == "text").strip()
