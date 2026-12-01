"""What stops the bot. The message is safe to print: it is written by the bot itself and holds
nothing read from an artifact."""

from __future__ import annotations


class BotError(Exception):
    pass
