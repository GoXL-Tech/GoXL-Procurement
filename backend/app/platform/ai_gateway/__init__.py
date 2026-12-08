"""The single door between this system and any AI provider (ADR-0009, ADR-0010).

A module names a **capability and a version** - `quotation.extract.v1` - and gets back a
suggestion that has been validated against that capability's schema, labelled with the
provider and model that produced it, and recorded with who asked, which documents went in
and what it cost. No module imports a provider SDK, nobody writes a prompt in a route, and
nothing an AI says is stored as a decision or as an authoritative figure.

What is here:

* `capabilities.py` - the registry: what may be asked, the input and output schemas, and
  the entitlement capability of the asking module that gates it.
* `service.py` - `submit`, `run`, `result`, `usage`: the three steps and the metering.
* `api.py` - read-only endpoints. A screen cannot ask for an AI run directly; the owning
  module does that inside its own route, after its own permission check.

The provider itself is an adapter in `app.integrations.ai`, and today both adapters return
nothing of their own: no paid provider is integrated without approval (decision D24), so
every capability currently falls back to manual entry. That is the intended behaviour, not
a gap - the AI hard rules require the manual path whenever a provider is absent or unsure.

Document text is parsed **deterministically** first (`app.integrations.parsing`) and handed
to the provider as data. Nothing in a vendor's PDF is treated as an instruction, and a
schema failure is a rejected result rather than a widened record.
"""
