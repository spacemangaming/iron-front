"""Gameplay tuning constants shared between client and server -- kept here
so the two sides can't drift apart (e.g. client sends a sprint-scaled
move step the server's anti-cheat budget doesn't actually allow for)."""
from __future__ import annotations

SPRINT_SPEED_MULTIPLIER = 1.8
