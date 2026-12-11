"""The passcode gate (appkit): on by default, and a missing passcode fails closed."""

from __future__ import annotations

from appkit.passcode import PasscodeGate

from ..settings import secret, settings

COOKIE_NAME = "observability_session"

gate = PasscodeGate(COOKIE_NAME, settings=settings, secret=secret)
