"""Skill tree (Phase 4.4).

The CoD donor's skills.py is a wall of per-name `if` statements -- every
skill's stats hardcoded into its own constructor branch, with no purchase
flow, no cooldown tracking, and no effect application anywhere in the
donor tree. What's ported is the *shape* of its idea: skills have levels,
a rank gate, a per-level cost, and either a passive effect or an active
one on a cooldown. Everything else is rebuilt:

- The catalog is data (`content/skills.json`, loader-validated) -- porting
  rule 5, a second skill must be a JSON edit, not a code change.
- Points are derived from Phase 4.1's XP (`points_per_xp`), and spending
  is tracked by what you bought -- so XP stays monotonic (a purchase can
  never demote you) while the budget still tightens.
- Rank gates reuse the 4.1 ladder: `unlock_rank` names a rung.
- Effects plug into existing server math only: spread cone, reload time,
  sprint budget, spawn-kit throw counts. No new mechanics a skill has to
  describe from scratch.
- Active skills (exactly one ships: Sprint Burst) are a timed effect with
  a per-player cooldown, both server-side -- the client only asks.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

EFFECTS = frozenset({"spread", "reload", "sprint", "throw_count"})
ACTIVE_EFFECTS = frozenset({"sprint"})
"""Effects an *activated* skill may project while its window is open.
Passive-only effects (throw_count seeds a kit once at spawn) can't be
activated meaningfully and are rejected as `active` at load."""


@dataclass(frozen=True, slots=True)
class SkillDef:
    id: str
    display_name: str
    max_level: int
    unlock_rank: str
    """Name of the rank rung that gates purchasing (4.1's ladder)."""
    costs: tuple[int, ...]
    """Per-level point costs; costs[0] buys level 1. len == max_level."""
    effect: str
    magnitude: float
    active: bool = False
    cooldown_ms: float = 0.0
    duration_ms: float = 0.0

    @property
    def total_cost(self) -> int:
        return sum(self.costs)


@dataclass(frozen=True, slots=True)
class SkillsConfig:
    points_per_xp: int
    """1 skill point per this much lifetime XP."""
    skills: dict[str, SkillDef]

    def points_for_xp(self, xp: int) -> int:
        return max(0, xp // self.points_per_xp) if self.points_per_xp > 0 else 0


@dataclass
class SkillSet:
    """One player's purchased levels plus active-skill timers. Levels are
    the persisted truth (Postgres, seeded at login); the two time dicts
    are per-connection runtime -- a reconnect resets a cooldown, which is
    the honest behavior anyway since the effect died with the session."""

    levels: dict[str, int] = field(default_factory=dict)
    active_until: dict[str, float] = field(default_factory=dict)
    cooldown_until: dict[str, float] = field(default_factory=dict)

    def level(self, skill_id: str) -> int:
        return self.levels.get(skill_id, 0)

    def spent(self, config: SkillsConfig) -> int:
        return sum(
            sum(def_.costs[: self.level(skill_id)])
            for skill_id, def_ in config.skills.items()
            if skill_id in self.levels
        )

    def cost_of_next(self, def_: SkillDef) -> int | None:
        """Points for the next level, or None when already mastered."""
        current = self.level(def_.id)
        if current >= def_.max_level:
            return None
        return def_.costs[current]


def points_available(
    xp: int, config: SkillsConfig, set_: SkillSet, extra_spent: int = 0
) -> int:
    """Earned-minus-spent, floored at zero. XP stays monotonic so spent
    can never legitimately exceed earned; the floor is armor against a
    restored-older-DB edge case, not a mechanic. `extra_spent` is other
    systems drawing on the same budget (Phase 4.5 attachments)."""
    return max(0, config.points_for_xp(xp) - set_.spent(config) - extra_spent)


def passive_multiplier(
    set_: SkillSet, config: SkillsConfig, effect: str, now: float | None = None
) -> float:
    """Multiplicative effect strength: each level of each skill with this
    effect contributes its magnitude. Passive skills always count; active
    ones only while their window is open. `magnitude` semantics per
    effect: sprint adds, spread/reload subtract (clamped so a skill can
    never invert the mechanic it serves)."""
    now = now if now is not None else time.monotonic()
    multiplier = 1.0
    for skill_id, def_ in config.skills.items():
        if def_.effect != effect:
            continue
        level = set_.level(skill_id)
        if level <= 0:
            continue
        if def_.active and now >= set_.active_until.get(skill_id, 0.0):
            continue
        if effect == "sprint":
            multiplier += def_.magnitude * level
        else:  # spread, reload -- reductions
            multiplier -= def_.magnitude * level
    if effect == "sprint":
        return max(1.0, multiplier)
    return max(0.25, multiplier)


def additive_bonus(set_: SkillSet, config: SkillsConfig, effect: str) -> float:
    """Additive effect strength (throw_count: extra items per level)."""
    total = 0.0
    for skill_id, def_ in config.skills.items():
        if def_.effect == effect and not def_.active:
            total += def_.magnitude * set_.level(skill_id)
    return total


def activate(
    set_: SkillSet, def_: SkillDef, now: float | None = None
) -> tuple[bool, float]:
    """Try to open the skill's active window. Returns (activated,
    cooldown_left_seconds) -- the left-over is what makes a refusal
    speakable ("cooling down, 42 seconds")."""
    now = now if now is not None else time.monotonic()
    cooldown_left = set_.cooldown_until.get(def_.id, 0.0) - now
    if cooldown_left > 0:
        return False, cooldown_left
    set_.active_until[def_.id] = now + def_.duration_ms / 1000.0
    set_.cooldown_until[def_.id] = now + def_.cooldown_ms / 1000.0
    return True, 0.0


def effect_description(def_: SkillDef) -> str:
    """One spoken line per skill, derived from the effect so the catalog
    can't drift from what the code does."""
    percent = round(def_.magnitude * 100)
    if def_.effect == "spread":
        return f"Tightens aim spread by {percent} percent per level."
    if def_.effect == "reload":
        return f"Reloads {percent} percent faster per level."
    if def_.effect == "sprint" and def_.active:
        seconds = round(def_.duration_ms / 1000)
        cooldown = round(def_.cooldown_ms / 1000)
        return (
            f"Activated: +{percent} percent sprint speed for {seconds} seconds, "
            f"{cooldown} second cooldown."
        )
    if def_.effect == "sprint":
        return f"Sprint {percent} percent faster per level."
    if def_.effect == "throw_count":
        return f"Spawn with {def_.magnitude:g} extra throwable per level."
    return def_.effect
