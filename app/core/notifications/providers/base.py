"""Provider interfaces. Return value = provider external id (or None); raise = failure."""
from __future__ import annotations

from abc import ABC, abstractmethod


class EmailProvider(ABC):
    name: str
    # True when messages really leave the system. The dispatcher then applies
    # the NOTIFY_EMAIL_EVENT_CODES allow-list and the NOTIFY_EMAIL_START_AT cutoff.
    delivers: bool = False

    @abstractmethod
    async def send(
        self, *, to: str, subject: str, text: str, html: str | None
    ) -> str | None: ...


class SMSProvider(ABC):
    name: str
    delivers: bool = False

    @abstractmethod
    async def send(self, *, to: str, body: str) -> str | None: ...
