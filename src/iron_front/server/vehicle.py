"""Vehicles (Phase 2.4, README §7c): seats, a driver, and an optional
mounted weapon that reuses the existing weapon system verbatim. Terrain
profiles: ground and water (Phase 2.4) and air (Phase 2.5 -- helicopters
and fixed-wing, with altitude/climb and a per-tick advance so a flying
wing keeps moving without a key held).

A separate sim object, not an Entity subtype (server/entity.py's Entity is
player-shaped -- footsteps, jump, sprint budget -- none of which applies to
a vehicle), same idea as combat/projectile.py's ProjectileSim/DeployableSim.

Movement is mostly driven synchronously by intents, the same as a player's
own move/turn intents drive World.apply_move directly (server/main.py
redirects a seated driver's intents here instead) -- a parked vehicle has
nothing to do on its own each tick. The one per-tick exception is
VehicleSim.step(): an airborne fixed-wing can't hover, so the *world*
keeps it moving at cruise speed whether or not the pilot's client is
sending anything -- which is also what makes a jet flyby audible as a
timing problem (it passes whether you react or not).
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
    """Which surface drive() will allow -- "ground" (the default), "water"
    (Phase 2.4 Tier 2), or "air" (Phase 2.5). Ground/water are checked
    against the tiletype of the platform under the vehicle's destination,
    not the vehicle's own physics: a ground vehicle can never enter a
    WATER_TILETYPES platform, a water vehicle can never leave one. Air
    ignores that gate entirely (the whole point of altitude is that
    surface types don't block you) and uses the altitude fields instead.
    No buoyancy/depth model, no restriction on where a *player on foot*
    can walk -- this only gates vehicles."""
    fixed_wing: bool = False
    """Air only. While airborne, the vehicle always advances at
    config.speed along its own facing every tick (VehicleSim.step) --
    a wing that needs airflow over it can't hover or stop in flight, so
    forward motion isn't throttled per-intent the way a helicopter's is.
    A fixed-wing vehicle that isn't airborne is on the ground: it rolls
    forward on throttle like a ground vehicle until climb input lifts it
    to min_altitude."""
    min_altitude: float | None = None
    """Air only: the "wheels-off" line. At or above this z the vehicle is
    airborne (Vehicle.airborne); descending below it touches down. Not a
    hover floor -- a helicopter parks on the ground like anything else --
    it's the threshold at which drive()'s ground branch hands over to the
    air branch (and, for fixed_wing, at which step() takes over forward
    motion)."""
    max_altitude: float | None = None
    """Air only: ceiling. Climb input clamps here; nothing else in Tier 1
    pushes a vehicle up."""
    climb_rate: float | None = None
    """Air only: world units/second of vertical movement while the driver
    holds a climb/descend input (move intent dz != 0)."""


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
        fixed_wing=data.get("fixed_wing", False),
        min_altitude=data.get("min_altitude"),
        max_altitude=data.get("max_altitude"),
        climb_rate=data.get("climb_rate"),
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
    def airborne(self) -> bool:
        """Air vehicles only: at or above the config's wheels-off line.
        Always False for ground/water vehicles -- there is no z at which a
        tank is flying."""
        min_altitude = self.config.min_altitude
        return min_altitude is not None and self.z >= min_altitude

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
    _events: list[dict] = field(default_factory=list, repr=False)
    """Takeoff/landing transitions, drained once per tick by the server
    (server/main.py) into its broadcast event stream. They are what the
    client turns into "Airborne."/"Landed." speech -- a flight-state
    change a pilot can't see has to be said out loud, and engine pitch
    alone doesn't distinguish "just landed" from "stalled"."""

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

    def drain_events(self) -> list[dict]:
        events, self._events = self._events, []
        return events

    def drive(self, vehicle_id: int, dx: float, dy: float, world: World, dz: float = 0.0) -> bool:
        """A driver's move intent.

        Ground/water (as before): interpreted as forward/backward throttle
        relative to the vehicle's OWN facing -- a vehicle can't strafe, so
        only the forward-projected component of the intent's
        (player-walk-scaled) dx/dy matters; magnitude always comes from
        config.speed, never the intent's own magnitude.

        Air: the same forward projection, but there is no reverse -- an
        aircraft has no reverse gear, so a backward-projected intent is
        ignored rather than slowing it. `dz` is the climb/descend input
        (nonzero = hold a climb/descend key), scaled by climb_rate the
        same way throttle is scaled by speed. A grounded air vehicle rolls
        on throttle and climbs on dz; once airborne, dz is all a
        fixed-wing responds to (step() owns forward motion in flight),
        while a hovering-capable aircraft keeps throttling from drive().
        """
        vehicle = self.vehicles.get(vehicle_id)
        if vehicle is None or vehicle.destroyed:
            return False
        theta = calculate_theta(vehicle.facing)
        forward_x, forward_y = math.sin(theta), math.cos(theta)
        forward_component = dx * forward_x + dy * forward_y

        if vehicle.config.terrain == "air":
            return self._drive_air(vehicle, forward_component, dz, world)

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

    def _drive_air(
        self, vehicle: Vehicle, forward_component: float, dz: float, world: World
    ) -> bool:
        """The air branch of drive().

        Forward motion: for a hovering-capable aircraft, throttle as usual
        (minus reverse); for a fixed-wing this only matters while grounded
        (the takeoff/landing roll) -- in flight, step() advances it every
        tick regardless of input, so honoring throttle here too would let
        a pilot double-dip past config.speed by holding the very key step()
        already assumes.

        Vertical motion is _apply_climb below.
        """
        moved = False

        # Hover-capable throttle, or a fixed-wing's ground roll (a
        # fixed-wing in flight is advanced by step() instead).
        if not (vehicle.config.fixed_wing and vehicle.airborne) and forward_component > 1e-9:
            # ...and there is no reverse -- aircraft don't back up.
            theta = calculate_theta(vehicle.facing)
            step = vehicle.config.speed * MOVE_INTERVAL
            new_x = vehicle.x + math.sin(theta) * step
            new_y = vehicle.y + math.cos(theta) * step
            if self._air_path_clear(vehicle, new_x, new_y, vehicle.z, world):
                vehicle.x, vehicle.y = new_x, new_y
                moved = True

        if dz != 0.0 and self._apply_climb(vehicle, dz, world):
            moved = True

        if moved:
            self._sync_occupants(vehicle, world)
        return moved

    def _apply_climb(self, vehicle: Vehicle, dz: float, world: World) -> bool:
        """One drive() call's worth of vertical movement (climb_rate *
        MOVE_INTERVAL in the dz direction).

        Climbing clamps at the ceiling. Descending never hovers in the
        band between the wheels-off line and the ground: crossing the
        line downward snaps the rest of the way to the surface (a
        landing), and below the line it just settles back toward the
        terrain height. Crossing the line either way emits took_off /
        landed so the client can say so.
        """
        config = vehicle.config
        vertical = (config.climb_rate or 0.0) * MOVE_INTERVAL
        if vertical <= 0.0:
            return False
        was_airborne = vehicle.airborne

        if dz > 0:
            ceiling = config.max_altitude
            new_z = min(vehicle.z + vertical, ceiling if ceiling is not None else vehicle.z + vertical)
        else:
            new_z = vehicle.z - vertical
            ground = world.ground_height(vehicle.x, vehicle.y)
            if ground is not None:
                new_z = max(new_z, ground)
            min_altitude = config.min_altitude
            if was_airborne and min_altitude is not None and new_z < min_altitude:
                # Descending across the wheels-off line is a landing:
                # snap to the surface rather than hovering in the band
                # between the line and the ground.
                new_z = self._touchdown_z(vehicle, world)

        if new_z == vehicle.z:
            return False
        vehicle.z = new_z
        # Position-anchored so interest filtering delivers them to anyone
        # at the vehicle -- i.e. its occupants, whose own entity sits at
        # the vehicle's coordinates every tick.
        anchor = {
            "vehicle_id": vehicle.vehicle_id,
            "x": vehicle.x,
            "y": vehicle.y,
            "z": vehicle.z,
        }
        if not was_airborne and vehicle.airborne:
            self._events.append({"type": "took_off", **anchor})
        elif was_airborne and not vehicle.airborne:
            self._events.append({"type": "landed", **anchor})
        return True

    def _touchdown_z(self, vehicle: Vehicle, world: World) -> float:
        """The z a landing settles to: exactly the ground height here --
        the same height a parked vehicle spawns at, so "landed" and
        "parked" are the same state and no separate hover band exists
        between the wheels-off line and the surface. Falls back to
        min_altitude when the ground is unreadable (over a wall
        footprint): Tier 1 won't plant an aircraft on a surface it can't
        measure, it just refuses to go below the line there."""
        ground = world.ground_height(vehicle.x, vehicle.y)
        if ground is None:
            min_altitude = vehicle.config.min_altitude
            return min_altitude if min_altitude is not None else vehicle.z
        return ground

    def _air_path_clear(
        self, vehicle: Vehicle, new_x: float, new_y: float, new_z: float, world: World
    ) -> bool:
        """Whether (new_x, new_y, new_z) is flyable: not inside a wall at
        this altitude, and not below terrain rising up to meet the flight
        path. No water/ground tiletype gate -- altitude is the whole
        point of being up here."""
        map_data = world.map_data
        if map_data.is_blocked(new_x, new_y, new_z):
            return False
        ground = world.ground_height(new_x, new_y)
        return ground is None or ground <= new_z

    def step(self, dt: float, world: World) -> None:
        """Per-tick advance (server tick loop): carries airborne
        fixed-wing vehicles forward at config.speed -- a wing keeps moving
        whether or not the pilot is sending intents, which is exactly what
        makes a jet flyby a timing problem you can *hear* rather than a
        turret you have to keep a key held for."""
        for vehicle in self.vehicles.values():
            if vehicle.destroyed or not vehicle.config.fixed_wing or not vehicle.airborne:
                continue
            theta = calculate_theta(vehicle.facing)
            step = vehicle.config.speed * dt
            new_x = vehicle.x + math.sin(theta) * step
            new_y = vehicle.y + math.cos(theta) * step
            if self._air_path_clear(vehicle, new_x, new_y, vehicle.z, world):
                vehicle.x, vehicle.y = new_x, new_y
                self._sync_occupants(vehicle, world)
            # Blocked: hold position this tick. Tier 1 has no crash model
            # -- a jet that runs out of sky hovers at the wall rather
            # than either passing through it or exploding.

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
