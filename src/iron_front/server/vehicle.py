"""Ground vehicles (Phase 2.4, README §7c): seats, a driver, and an
optional mounted weapon that reuses the existing weapon system verbatim.

A separate sim object, not an Entity subtype (server/entity.py's Entity is
player-shaped -- footsteps, jump, sprint budget -- none of which applies to
a vehicle), same idea as combat/projectile.py's ProjectileSim/DeployableSim.

Movement is driven synchronously by intents, the same as a player's own
move/turn intents drive World.apply_move directly (server/main.py redirects
a seated driver's intents here instead) -- there's nothing for a parked
vehicle to do on its own each tick, so unlike ProjectileSim there's no
step().
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from iron_front.common.rotation import calculate_theta, turn_toward
from iron_front.server.combat.weapon import WeaponConfig, WeaponState
from iron_front.server.entity import World

MOVE_INTERVAL = 1 / 20
"""Assumed seconds per drive() call -- matches the client's fixed
MOVE_SEND_HZ (client/game/session.py), the same send-rate assumption
World.apply_move's callers already rely on for player movement instead of
tracking a real per-call time delta."""

REVERSE_SPEED_FACTOR = 0.5

MAX_STEP_UP = 1.5
"""Same value as entity.py's MAX_STEP_UP -- a vehicle can climb the same
curb height a player can step up; no separate tuning for Tier 1."""


@dataclass(frozen=True, slots=True)
class VehicleConfig:
    vehicle_id: str
    display_name: str
    speed: float  # world units/second, forward (reverse is slower, see REVERSE_SPEED_FACTOR)
    turn_rate: float  # degrees a turn intent may rotate the vehicle, per press
    hp: float
    seats: tuple[str, ...]
    mounted_weapon_id: str | None = None
    weapon_seat: str | None = None
    """Which seat operates mounted_weapon_id -- must be one of `seats`.
    None if the vehicle carries no weapon."""


def vehicle_config_from_dict(data: dict, vehicle_id: str) -> VehicleConfig:
    """Build a config from already-parsed JSON. Assumes the data has been
    validated (server/content/loader.py) -- it will raise KeyError on a
    missing required field rather than guessing a default."""
    return VehicleConfig(
        vehicle_id=vehicle_id,
        display_name=data["display_name"],
        speed=data["speed"],
        turn_rate=data["turn_rate"],
        hp=data["hp"],
        seats=tuple(data["seats"]),
        mounted_weapon_id=data.get("mounted_weapon_id"),
        weapon_seat=data.get("weapon_seat"),
    )


@dataclass
class Vehicle:
    """One spawned vehicle. `weapon_state` is None for an unarmed vehicle
    (the buggy); otherwise it's a real WeaponState wired to the same
    ammo/cooldown/reload tracking a player's own weapon uses."""

    vehicle_id: int
    config: VehicleConfig
    x: float
    y: float
    z: float
    facing: float = 0.0
    hp: float = field(init=False)
    occupants: dict[str, int] = field(default_factory=dict)
    """seat name -> occupying entity_id."""
    weapon_state: WeaponState | None = None

    def __post_init__(self) -> None:
        self.hp = self.config.hp

    @property
    def destroyed(self) -> bool:
        return self.hp <= 0

    def seat_for(self, entity_id: int) -> str | None:
        for seat, occupant_id in self.occupants.items():
            if occupant_id == entity_id:
                return seat
        return None

    def first_empty_seat(self) -> str | None:
        for seat in self.config.seats:
            if seat not in self.occupants:
                return seat
        return None

    def apply_damage(self, amount: float) -> bool:
        """Returns True if this hit destroyed the vehicle (hp crossed
        zero this call, not if it was already destroyed)."""
        if self.destroyed:
            return False
        self.hp = max(0.0, self.hp - amount)
        return self.destroyed

    def state(self) -> dict:
        return {
            "id": self.vehicle_id,
            "vehicle_type": self.config.vehicle_id,
            "x": self.x,
            "y": self.y,
            "z": self.z,
            "facing": self.facing,
            "hp": self.hp,
            "destroyed": self.destroyed,
        }


@dataclass
class VehicleSim:
    """Owns every spawned vehicle for one world."""

    _next_id: int = 1
    vehicles: dict[int, Vehicle] = field(default_factory=dict)

    def spawn(
        self,
        config: VehicleConfig,
        x: float,
        y: float,
        z: float,
        mounted_weapon: WeaponConfig | None = None,
    ) -> Vehicle:
        vehicle = Vehicle(
            vehicle_id=self._next_id,
            config=config,
            x=x,
            y=y,
            z=z,
            weapon_state=WeaponState(config=mounted_weapon) if mounted_weapon else None,
        )
        self.vehicles[vehicle.vehicle_id] = vehicle
        self._next_id += 1
        return vehicle

    def drive(self, vehicle_id: int, dx: float, dy: float, world: World) -> bool:
        """A driver's move intent, interpreted as forward/backward
        throttle relative to the vehicle's OWN facing -- a vehicle can't
        strafe, so only the forward-projected component of the intent's
        (player-walk-scaled) dx/dy matters; magnitude always comes from
        config.speed, never the intent's own magnitude."""
        vehicle = self.vehicles.get(vehicle_id)
        if vehicle is None or vehicle.destroyed:
            return False
        theta = calculate_theta(vehicle.facing)
        forward_x, forward_y = math.sin(theta), math.cos(theta)
        forward_component = dx * forward_x + dy * forward_y
        if abs(forward_component) < 1e-9:
            return False
        direction = 1.0 if forward_component > 0 else -REVERSE_SPEED_FACTOR
        step = vehicle.config.speed * MOVE_INTERVAL * direction

        new_x = vehicle.x + forward_x * step
        new_y = vehicle.y + forward_y * step
        target_z = world.ground_height(new_x, new_y)
        if target_z is None or abs(target_z - vehicle.z) > MAX_STEP_UP:
            return False
        vehicle.x, vehicle.y, vehicle.z = new_x, new_y, target_z
        self._sync_occupants(vehicle, world)
        return True

    def turn(self, vehicle_id: int, target_facing: float, world: World) -> bool:
        vehicle = self.vehicles.get(vehicle_id)
        if vehicle is None or vehicle.destroyed:
            return False
        vehicle.facing = turn_toward(vehicle.facing, target_facing % 360, vehicle.config.turn_rate)
        self._sync_occupants(vehicle, world)
        return True

    def _sync_occupants(self, vehicle: Vehicle, world: World) -> None:
        for entity_id in vehicle.occupants.values():
            entity = world.entities.get(entity_id)
            if entity is not None:
                entity.x, entity.y, entity.z = vehicle.x, vehicle.y, vehicle.z
                entity.facing = vehicle.facing

    def states(self) -> list[dict]:
        return [v.state() for v in self.vehicles.values()]
