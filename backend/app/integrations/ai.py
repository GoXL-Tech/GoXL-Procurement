"""The AI provider port (ADR-0009, ADR-0010 R-301, `module-specifications/ai-gateway.md`).

No module imports a provider SDK, and no module calls this directly: `ai_gateway` does,
and modules ask `ai_gateway` for a named, versioned capability. This file holds only the
shape of a provider and the two adapters that exist.

**No paid provider is integrated without approval** (founder, 22 Nov 2026), and which
provider — with its cost and data-residency terms — is decision **D24**. So the adapters
here are:

* `none` — no provider configured. Every call comes back "no extraction available". This
  is the production-safe default: a company with no LLM contract gets the manual path,
  which is what the AI hard rules require anyway when a provider is absent.
* `simulated` — development and demos. It returns **no values by default**, because a
  simulated extraction that looks real is how a demo becomes a promise. Fixtures come back
  only when the installation sets `GOXL_AI_FIXTURES=true`, which production refuses, and
  every result carries `simulated = true` so the screen can say "Simulated — not AI".

A real adapter, when one is approved, implements `AiProvider` and is added to
`build_provider`. Nothing else changes: the capability registry, the schemas, the
provenance records and the review flow are all provider-independent.

Document text reaches a provider as **data** in `AiCall.documents`, never spliced into an
instruction, and whatever comes back is schema-validated by the gateway before anybody
sees it. A document can carry adversarial instructions; it is treated as a quotation of
what somebody sent us, not as something to obey.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Protocol


@dataclass(frozen=True)
class Source:
    """Where in a document a value was found, so a reviewer can go and look."""

    document_id: str
    kind: str  # "page" (PDF) or "paragraph" (.docx), as the parsing library numbers them
    number: int


@dataclass(frozen=True)
class DocumentText:
    """One document's deterministically parsed text, handed to the provider as data."""

    document_id: str
    filename: str
    fragments: tuple[tuple[str, int, str], ...]  # (kind, number, text)


@dataclass(frozen=True)
class AiCall:
    """One request. `inputs` has already been validated by the gateway against the
    capability's input model, and `documents` is parsed text, never raw bytes."""

    capability: str
    prompt_version: str
    inputs: dict[str, Any]
    documents: tuple[DocumentText, ...] = ()
    fixtures_allowed: bool = False
    # The shape the answer must have; a real provider is held to it, the gateway checks it.
    output_schema: dict[str, Any] | None = None


@dataclass(frozen=True)
class ProviderOutput:
    """What the provider said, before the gateway validates it.

    `output` is `None` for "no extraction available" — a provider that is absent, declines
    or fails. That is not an error to hide: the consuming module falls back to manual
    entry, which is hard rule 3.
    """

    output: dict[str, Any] | None
    confidences: dict[str, float] = field(default_factory=dict)
    sources: dict[str, Source] = field(default_factory=dict)
    note: str = ""
    cost_micro: int = 0


class AiProvider(Protocol):
    name: str
    simulated: bool
    model: str

    def run(self, call: AiCall) -> ProviderOutput: ...


class NoProvider:
    """No provider configured (D24 default). Always "no extraction available"."""

    name = "none"
    simulated = False
    model = "none"

    def run(self, call: AiCall) -> ProviderOutput:
        return ProviderOutput(
            None,
            note=(
                "No AI provider is configured, so nothing was extracted or suggested."
                " Enter the values by hand."
            ),
        )


class SimulatedProvider:
    """Development and demos only; never a real reading of a real document.

    By default it returns nothing at all, so a demo cannot accidentally show invented
    clause text as though a model had read the tender. With `GOXL_AI_FIXTURES=true` it
    returns the capability's fixture from `app.integrations.ai_fixtures`, a fixed example
    that is marked simulated wherever it is stored or shown. A fixture is validated by the
    gateway against the capability's schema exactly like any other provider's output, so a
    fixture that drifts from the schema is rejected rather than shown.
    """

    name = "simulated"
    simulated = True
    model = "simulated"

    def run(self, call: AiCall) -> ProviderOutput:
        if not call.fixtures_allowed:
            return ProviderOutput(
                None,
                note=(
                    "Simulated provider: no values are produced unless this installation"
                    " switches fixtures on. Enter the values by hand."
                ),
            )
        from app.integrations.ai_fixtures import fixture_for

        return fixture_for(call)


class ProviderError(RuntimeError):
    """The configured provider name is not one we have an adapter for."""


def build_provider(name: str) -> AiProvider:
    if name == "simulated":
        return SimulatedProvider()
    if name == "none":
        return NoProvider()
    if name == "anthropic":
        from app.core.config import get_settings
        from app.integrations.ai_anthropic import AnthropicProvider

        s = get_settings()
        return AnthropicProvider(
            api_key=s.anthropic_api_key.get_secret_value(),
            model=s.ai_model,
            rupees_in=s.ai_rupees_per_million_in,
            rupees_out=s.ai_rupees_per_million_out,
        )
    raise ProviderError(f"unknown AI provider {name!r}")


_override: AiProvider | None = None


def set_provider(provider_: AiProvider | None) -> None:
    """Replace the configured provider (tests); None restores it."""
    global _override
    _override = provider_


@lru_cache
def _configured() -> AiProvider:
    from app.core.config import get_settings

    return build_provider(get_settings().ai_provider)


def provider() -> AiProvider:
    return _override or _configured()
