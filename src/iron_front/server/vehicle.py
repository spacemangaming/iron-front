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

WATER_TILETYPES = frozenset({"water", "deepwater"})
"""Platform tiletypes a config.terrain == "water" vehicle may enter, and a
"ground" vehicle may not. Matches content/sounds/footsteps.json's existing
(previously unused) water/deepwater step-sound entries -- not new
vocabulary invented for this feature."""


@dataclass(frozen=True, slots=True)
class VehicleConfig:
    vehicle_id: str
    display_name: str
    speed: float  # world units/second, forward (reverse is slower, see REVERSE_SPEED_FACTOR)
    turn_rate: float  # degrees a turn intent may rotate the vehicle (or its turret), per press
    hp: float
    seats: tuple[str, ...]
    mounted_weapon_id: str | None = None
    weapon_seat: str | None = None
    """Which seat operates mounted_weapon_id -- must be one of `seats`.
    None if the vehicle carries no weapon."""
    turreted: bool = False
    """The mounted weapon aims independently of the hull -- weapon_seat's
    own turn intents swing the turret through the full 360 degrees
    (Vehicle.turret_facing) instead of being ignored, and it fires along
    wherever the turret is currently pointed rather than the hull's
    facing. A hull-mounted gun (turreted: false, the default) can only
    hit what the driver is already facing."""
    terrain: str = "ground"
    """Which surface drive() will allow -- "ground" (the default) or
    "water" (Phase 2.4 Tier 2). Checked against the tiletype of the
    platform under the vehicle's destination, not the vehicle's own
    physics: a ground vehicle can never enter a WATER_TILETYPES platform,
    a water vehicle can never leave one. No buoyancy/depth model, no
    restriction on where a *player on foot* can walk -- this only gates
    vehicles."""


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
        turreted=data.get("turreted", False),
        terrain=data.get("terrain", "ground"),
    )


@dataclass(frozen=True, slots=True)
class GunAim:
    """A read-only Aimer (combat/weapon.py's targeting Protocol) for
    wherever a vehicle's mounted weapon is actually pointed -- see
    Vehicle.aim_point."""

    x: float
    y: float
    facing: float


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
    """The hull's own facing -- always what drive()/turn() move, and
    always what a non-weapon-seat occupant's own facing tracks."""
    turret_facing: float = 0.0
    """Only meaningful when config.turreted -- independent of `facing`,
    turned by the weapon_seat occupant's own turn intents instead."""
    hp: float = field(init=False)
    occupants: dict[str, int] = field(default_factory=dict)
    """seat name -> occupying entity_id."""
    weapon_state: WeaponState | None = None

    def __post_init__(self) -> None:
        self.hp = self.config.hp

    @property
    def destroyed(self) -> bool:
        return self.hp <= 0

    @property
    def gun_facing(self) -> float:
        """Where the mounted weapon actually points -- the turret's own
        facing if turreted, otherwise the hull's (a fixed/coaxial gun can
        only shoot where the vehicle is pointed)."""
        return self.turret_facing if self.config.turreted else self.facing

    @property
    def aim_point(self) -> GunAim:
        """An Aimer (combat/weapon.py) view of gun_facing -- lets
        resolve_hitscan target along the turret's facing instead of the
        hull's without Vehicle.facing itself having to mean two things."""
        return GunAim(x=self.x, y=self.y, facing=self.gun_facing)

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
        if not self._passable(vehicle.config.terrain, new_x, new_y, world):
            return False
        target_z = world.ground_height(new_x, new_y)
        if target_z is None or abs(target_z - vehicle.z) > MAX_STEP_UP:
            return False
        vehicle.x, vehicle.y, vehicle.z = new_x, new_y, target_z
        self._sync_occupants(vehicle, world)
        return True

    def _passable(self, terrain: str, x: float, y: float, world: World) -> bool:
        """Surface-type gate for drive() -- a "water" vehicle may only be
        where the topmost platform is a WATER_TILETYPES surface, a
        "ground" vehicle may never be. Independent of ground_height's own
        None/step-up check, which still applies afterward."""
        platform = world.map_data.platform_at(x, y)
        is_water = platform is not None and platform.tiletype in WATER_TILETYPES
        return is_water if terrain == "water" else not is_water

    def turn(self, vehicle_id: int, target_facing: float, world: World) -> bool:
        """Turn the hull -- the driver's own turn intents. Never
        restricted by turreted: the hull always turns the whole vehicle
        regardless of whether the gun on top can also swivel on its own."""
        vehicle = self.vehicles.get(vehicle_id)
        if vehicle is None or vehicle.destroyed:
            return False
        vehicle.facing = turn_toward(vehicle.facing, target_facing % 360, vehicle.config.turn_rate)
        self._sync_occupants(vehicle, world)
        return True

    def turn_turret(self, vehicle_id: int, target_facing: float, world: World) -> bool:
        """Turn a turreted weapon -- the weapon_seat occupant's own turn
        intents, independent of the hull. A no-op for a non-turreted
        vehicle (nothing to swivel separately from the hull)."""
        vehicle = self.vehicles.get(vehicle_id)
        if vehicle is None or vehicle.destroyed or not vehicle.config.turreted:
            return False
        vehicle.turret_facing = turn_toward(
            vehicle.turret_facing, target_facing % 360, vehicle.config.turn_rate
        )
        self._sync_occupants(vehicle, world)
        return True

    def _sync_occupants(self, vehicle: Vehicle, world: World) -> None:
        for seat, entity_id in vehicle.occupants.items():
            entity = world.entities.get(entity_id)
            if entity is None:
                continue
            entity.x, entity.y, entity.z = vehicle.x, vehicle.y, vehicle.z
            if vehicle.config.turreted and seat == vehicle.config.weapon_seat:
                entity.facing = vehicle.turret_facing
            else:
                entity.facing = vehicle.facing

    def states(self) -> list[dict]:
        return [v.state() for v in self.vehicles.values()]
