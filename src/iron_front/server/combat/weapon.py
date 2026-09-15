"""Hitscan weapon behavior (Phase 1.5), config-driven per README §7.

Field names are adopted verbatim from ZHA's server/data/weapons/*.json so
those 28 files (and any authored the same way) load directly as config --
only the resolution logic is reimplemented (ZHA's weaponloop() is a
globals-driven per-tick projectile scan; this is a stateless hitscan
resolve called on a "fire" intent instead).

This module owns the instant-resolution path (hitscan and melee) and
the shared config/ammo state; travelling and placed weapons live in
combat/projectile.py, and combat/behavior.py picks between them.
"""
from __future__ import annotations

import json
import random
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from iron_front.common.mapformat import MapData
from iron_front.common.rotation import calculate_x_y_angle, get_2d_distance
from iron_front.server.entity import Entity, EntityState


class CoverLike(Protocol):
    """Anything that occupies space and blocks shots. Structural so
    combat/weapon.py doesn't have to import the deployable sim (which
    imports back into this module)."""

    x: float
    y: float
    cover_radius: float


class Aimer(Protocol):
    """Anything a target search can be aimed from -- a shooting Entity,
    or (for a guided projectile's lock-on search, combat/projectile.py)
    the in-flight Projectile itself. Structural for the same reason as
    CoverLike: avoids projectile.py <-> weapon.py needing to agree on a
    concrete shared base class."""

    x: float
    y: float
    facing: float


LOS_SAMPLE_COUNT = 8
"""Points sampled along the shooter->target line to check for wall
occlusion -- not a full raycast, but enough to stop "shooting through a
building" for map geometry at this scale."""


@dataclass(frozen=True, slots=True)
class WeaponConfig:
    weapon_id: str
    """Derived from the config filename (e.g. grenner_p9.json -> grenner_p9)
    -- used to resolve weapon_<id>_fire.ogg per README §6's sound naming
    convention."""
    bullet: bool
    fire_interval: float  # milliseconds between shots
    auto: bool
    range: float
    min_damage: float
    max_damage: float
    spread: float  # degrees, cone half-angle for hit resolution
    mag_size: int | None
    ammo_type: str | None
    reload_time: float | None  # milliseconds
    npc_priority: int = 0
    bulletfall_min: int | None = None
    bulletfall_max: int | None = None
    category: str | None = None
    """Loadout slot this occupies (README §7): primary, secondary, heavy,
    melee, throwable, deployable. Drives loadout rules and menu grouping
    rather than combat math."""
    behavior: str | None = None
    """Behavior class this config selects (see combat/behavior.py).
    None means "infer from the ZHA-era fields"."""
    projectile_speed: float | None = None  # world units/second
    blast_radius: float | None = None
    """Set = this weapon detonates for area damage rather than dealing
    its damage to one target."""
    fuse_time: float | None = None  # milliseconds; None = detonate on impact
    arm_time: float | None = None  # milliseconds a deployable takes to go live
    trigger_radius: float | None = None  # deployable proximity trigger
    deployable_kind: str | None = None
    """What a placed deployable actually does: "mine" detonates on
    proximity, "cover" is inert geometry that blocks shots, "resupply"
    refills ammo on interact. Defaults to "mine" -- the only kind that
    existed when the field was introduced."""
    cover_radius: float | None = None
    """How much space a "cover" deployable occupies, for line-of-sight."""
    smoke_radius: float | None = None
    """Set = detonating leaves a muffling cloud behind (common/smoke.py)."""
    smoke_duration: float | None = None  # milliseconds the cloud lasts
    stun_time: float | None = None
    """Milliseconds a blast disorients anyone caught in it. Independent
    of damage -- a stun grenade is meant to take someone out of the fight
    without killing them."""
    uses: int | None = None
    """How many times a "resupply" deployable can be used before it's
    spent."""
    lifetime: float | None = None  # milliseconds a deployable persists
    display_name: str | None = None
    """Human-facing name (spoken in menus/kill feed). Defaults to the
    weapon_id when a config doesn't set one."""
    silenced: bool = False
    """Set at runtime by the Suppressor attachment (Phase 4.5) -- never
    authored in JSON (the loader's unknown-key rejection would rightly
    catch that). The effective config the client's shot_fired event
    carries; the client culls the gunshot beyond whisper range."""
    thrown: dict | None = None
    """Stats used when the weapon is thrown instead of fired/swung
    (range, min/max_damage, spread, speedtime); a throw is simulated as a
    projectile parameterized by these."""
    guided: bool = False
    """A guided missile: locks the nearest target in its range/spread
    cone at launch (same search as hitscan's targeting, see
    find_nearest_in_cone) and steers toward it in flight (turn_rate)
    instead of holding its launch heading. Requires turn_rate."""
    turn_rate: float | None = None
    """Degrees/second a guided projectile can correct its heading toward
    its locked target. Unused unless guided is set."""


def weapon_config_from_dict(data: dict, weapon_id: str) -> WeaponConfig:
    """Build a config from already-parsed JSON. Assumes the data has been
    validated (server/content/loader.py) -- it will raise KeyError on a
    missing required field rather than guessing a default."""
    return WeaponConfig(
        weapon_id=weapon_id,
        bullet=data["bullet"],
        fire_interval=data["fire_interval"],
        auto=data["auto"],
        range=data["range"],
        min_damage=data["min_damage"],
        max_damage=data["max_damage"],
        spread=data["spread"],
        mag_size=data.get("mag_size"),
        ammo_type=data.get("ammo_type"),
        reload_time=data.get("reload_time"),
        npc_priority=data.get("npc_priority", 0),
        bulletfall_min=data.get("bulletfall_min"),
        bulletfall_max=data.get("bulletfall_max"),
        category=data.get("category"),
        behavior=data.get("behavior"),
        projectile_speed=data.get("projectile_speed"),
        blast_radius=data.get("blast_radius"),
        fuse_time=data.get("fuse_time"),
        arm_time=data.get("arm_time"),
        trigger_radius=data.get("trigger_radius"),
        deployable_kind=data.get("deployable_kind"),
        cover_radius=data.get("cover_radius"),
        smoke_radius=data.get("smoke_radius"),
        smoke_duration=data.get("smoke_duration"),
        stun_time=data.get("stun_time"),
        uses=data.get("uses"),
        lifetime=data.get("lifetime"),
        display_name=data.get("display_name") or data.get("weapon_key"),
        thrown=data.get("thrown"),
        guided=data.get("guided", False),
        turn_rate=data.get("turn_rate"),
    )


def load_weapon_config(path: str) -> WeaponConfig:
    """Load a single config file directly, bypassing the registry. Kept
    for tests and one-off tooling; the server loads through
    server/content/loader.py so everything gets validated."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return weapon_config_from_dict(data, Path(path).stem)


@dataclass
class WeaponState:
    """Per-entity ammo/cooldown/reload tracking. Times are
    time.monotonic() seconds unless noted."""

    config: WeaponConfig
    ammo: int = field(init=False)
    last_fire_time: float | None = field(default=None, repr=False)
    reload_ends_at: float | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self.ammo = self.config.mag_size if self.config.mag_size is not None else -1

    @property
    def infinite_ammo(self) -> bool:
        return self.config.mag_size is None

    @property
    def reloading(self) -> bool:
        return self.reload_ends_at is not None

    def update(self, now: float | None = None) -> None:
        now = now if now is not None else time.monotonic()
        if self.reload_ends_at is not None and now >= self.reload_ends_at:
            self.ammo = self.config.mag_size or 0
            self.reload_ends_at = None

    def start_reload(
        self, now: float | None = None, speed_multiplier: float = 1.0
    ) -> bool:
        """`speed_multiplier` (Phase 4.4) shortens the reload -- a Quick
        Reload skill level. Clamped inside the skill math; here it's just
        applied, and the completion tick needs no change because it reads
        the same reload_ends_at."""
        if self.infinite_ammo or self.reloading:
            return False
        now = now if now is not None else time.monotonic()
        reload_time = (self.config.reload_time or 0) * max(speed_multiplier, 1e-6)
        self.reload_ends_at = now + reload_time / 1000.0
        return True

    def can_fire(self, now: float | None = None) -> bool:
        now = now if now is not None else time.monotonic()
        self.update(now)
        if self.reloading:
            return False
        if (
            self.last_fire_time is not None
            and now - self.last_fire_time < self.config.fire_interval / 1000.0
        ):
            return False
        return self.infinite_ammo or self.ammo > 0

    def refill(self) -> None:
        """Top the magazine straight back up, cancelling any reload in
        flight -- a crate hands you a full one rather than making you
        wait out a reload you no longer need."""
        if self.infinite_ammo:
            return
        self.ammo = self.config.mag_size or 0
        self.reload_ends_at = None

    def consume_shot(self, now: float | None = None) -> None:
        now = now if now is not None else time.monotonic()
        self.last_fire_time = now
        if not self.infinite_ammo:
            self.ammo -= 1


@dataclass
class HitResult:
    fired: bool
    hit_entity_id: int | None = None
    damage: float = 0.0
    reason: str | None = None  # "cooldown" | "no_ammo" | "reloading" | "no_target"


def _line_of_sight_clear(
    map_data: MapData,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    cover: Sequence[CoverLike] = (),
) -> bool:
    """Whether a shot from (x1,y1) to (x2,y2) is unobstructed.

    `cover` is player-placed geometry (a deployed ballistic shield):
    sampled the same way as map walls, so taking cover behind one works
    exactly like taking cover behind a building.
    """
    for i in range(1, LOS_SAMPLE_COUNT):
        t = i / LOS_SAMPLE_COUNT
        x = x1 + (x2 - x1) * t
        y = y1 + (y2 - y1) * t
        if map_data.is_blocked(x, y, 1.0):  # sampled at roughly chest height
            return False
        for piece in cover:
            if (x - piece.x) ** 2 + (y - piece.y) ** 2 <= piece.cover_radius**2:
                return False
    return True


def find_nearest_in_cone(
    shooter: Aimer,
    targets: list[Entity],
    range_: float,
    spread: float,
    map_data: MapData,
    cover: Sequence[CoverLike] = (),
) -> Entity | None:
    """Nearest alive target within `range_` of `shooter` and inside a
    `spread`-degree cone of its facing, with clear line of sight, or None
    if nothing qualifies. Shared targeting logic: hitscan resolution
    (below) and a guided projectile's launch-time lock-on search
    (combat/projectile.py) are the same search over different `shooter`s
    (an Entity vs. the in-flight Projectile itself)."""
    candidates = []
    for target in targets:
        if target is shooter or target.state is not EntityState.ALIVE:
            continue
        distance = get_2d_distance(shooter.x, shooter.y, target.x, target.y)
        if distance > range_:
            continue
        bearing_offset = calculate_x_y_angle(
            shooter.x, shooter.y, target.x, target.y, shooter.facing
        )
        # bearing_offset is in [0, 360); within the cone means close to 0
        # (dead ahead) in either turn direction.
        angular_offset = bearing_offset if bearing_offset <= 180 else 360 - bearing_offset
        if angular_offset > spread:
            continue
        if not _line_of_sight_clear(
            map_data, shooter.x, shooter.y, target.x, target.y, cover
        ):
            continue
        candidates.append((distance, target))

    if not candidates:
        return None
    _, nearest = min(candidates, key=lambda c: c[0])
    return nearest


def resolve_hitscan(
    shooter: Aimer,
    targets: list[Entity],
    config: WeaponConfig,
    map_data: MapData,
    rng: random.Random | None = None,
    cover: Sequence[CoverLike] = (),
) -> tuple[Entity | None, float]:
    """Nearest alive target within the weapon's range/spread cone and with
    clear line of sight, or (None, 0.0) if nothing qualifies. `shooter` is
    an Aimer -- an Entity for a player's own weapon, or a vehicle.Vehicle
    for a mounted one (server/main.py) -- anything with x/y/facing."""
    rng = rng or random.Random()
    nearest = find_nearest_in_cone(shooter, targets, config.range, config.spread, map_data, cover)
    if nearest is None:
        return None, 0.0
    damage = rng.uniform(config.min_damage, config.max_damage)
    return nearest, damage
