"""Outbound email and SMS behind provider-independent ports.

Only a simulated adapter exists until real providers are chosen (decision D07). Simulated
delivery is impossible to mistake for real delivery: every message carries
`simulated=True`, is logged with a "[SIMULATED]" prefix, and production start-up refuses a
simulated provider (app.core.config.validate_for_environment).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol

log = logging.getLogger("goxl.messaging")


@dataclass(frozen=True)
class Message:
    channel: str  # "email" | "sms"
    to: str
    subject: str
    body: str
    simulated: bool
    sent_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class EmailSender(Protocol):
    provider: str

    def send_email(self, to: str, subject: str, body: str) -> Message: ...


class SmsSender(Protocol):
    provider: str

    def send_sms(self, to: str, body: str) -> Message: ...


class SimulatedMessenger:
    """Records messages in memory instead of delivering them. Development and test only."""

    provider = "simulated"

    def __init__(self) -> None:
        self.sent: list[Message] = []

    def _record(self, message: Message) -> Message:
        self.sent.append(message)
        # Never log the body: it contains one-time codes and links.
        log.warning(
            "[SIMULATED] %s to %s not delivered: %s", message.channel, message.to, message.subject
        )
        return message

    def send_email(self, to: str, subject: str, body: str) -> Message:
        return self._record(Message("email", to, subject, body, simulated=True))

    def send_sms(self, to: str, body: str) -> Message:
        return self._record(Message("sms", to, "SMS", body, simulated=True))


@dataclass
class Messaging:
    email: EmailSender
    sms: SmsSender


def build_messaging(email_provider: str, sms_provider: str) -> Messaging:
    if email_provider != "simulated" or sms_provider != "simulated":
        raise NotImplementedError("no real messaging provider is implemented yet (decision D07)")
    shared = SimulatedMessenger()
    return Messaging(email=shared, sms=shared)
