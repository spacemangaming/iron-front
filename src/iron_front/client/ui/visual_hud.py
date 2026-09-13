"""Optional visual HUD for sighted players (Phase 8; donor: ZHA
`ui/visual_hud.py`, trimmed to what this game can honestly show).

This is an audio-first game -- the HUD is an *extra*, off until
IRON_FRONT_VISUAL_HUD=1, and it draws only what the deltas already
carry: positions, facing, HP, smoke. It exists so a sighted player
can play alongside a screen-reader user, not as a second game UI.

Geometry is pure (screen math, no pygame calls) so it is testable
headless; draw() takes surfaces the tests create with the dummy video
driver.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

BACKGROUND = (12, 12, 12)
GRID = (32, 32, 32)
SELF_COLOR = (240, 240, 240)
ENEMY_COLOR = (220, 60, 60)
VEHICLE_COLOR = (80, 140, 240)
SMOKE_COLOR = (140, 140, 140)
TEXT_COLOR = (200, 200, 200)
MARKER_RADIUS = 4
GRID_STEP_U = 50.0
HUD_MARGIN = 8


def visual_hud_enabled() -> bool:
    return os.environ.get("IRON_FRONT_VISUAL_HUD", "") == "1"


@dataclass(frozen=True)
class Marker:
    """One drawable thing, already in screen space."""

    x: int
    y: int
    color: tuple[int, int, int]
    label: str


def world_to_screen(
    wx: float, wy: float, maxx: float, maxy: float, width: int, height: int
) -> tuple[int, int]:
    """World units -> pixels. World y grows "north" (screen up); the
    HUD is the only place that convention becomes pixels."""
    if maxx <= 0 or maxy <= 0:
        return width // 2, height // 2
    sx = int(wx / maxx * width)
    sy = int((1.0 - wy / maxy) * height)
    return max(0, min(width - 1, sx)), max(0, min(height - 1, sy))


def facing_endpoint(
    x: int, y: int, facing_degrees: float, length: int = 14
) -> tuple[int, int]:
    """A short tick from the self marker showing where you face
    (0 = north/up, clockwise, matching the server's convention)."""
    import math

    radians = math.radians(facing_degrees)
    return (
        int(x + length * math.sin(radians)),
        int(y - length * math.cos(radians)),
    )


def compute_markers(
    own: dict,
    entities: dict[int, dict],
    vehicles: dict[int, dict],
    maxx: float,
    maxy: float,
    width: int,
    height: int,
) -> list[Marker]:
    """Everything on the HUD, one pure function: self (with facing
    tick label), other entities, vehicles. HP rides on the label."""
    markers: list[Marker] = []
    for entity_id, entity in entities.items():
        sx, sy = world_to_screen(
            float(entity.get("x", 0.0)),
            float(entity.get("y", 0.0)),
            maxx,
            maxy,
            width,
            height,
        )
        if entity_id == own.get("id"):
            continue  # self is drawn last, with the facing tick
        hp = int(float(entity.get("hp", 0.0)))
        markers.append(
            Marker(sx, sy, ENEMY_COLOR, f"{entity.get('username', entity_id)} {hp}")
        )
    for vehicle in vehicles.values():
        if vehicle.get("destroyed"):
            continue
        sx, sy = world_to_screen(
            float(vehicle.get("x", 0.0)),
            float(vehicle.get("y", 0.0)),
            maxx,
            maxy,
            width,
            height,
        )
        markers.append(Marker(sx, sy, VEHICLE_COLOR, "vehicle"))
    own_x, own_y = world_to_screen(
        float(own.get("x", 0.0)),
        float(own.get("y", 0.0)),
        maxx,
        maxy,
        width,
        height,
    )
    markers.append(
        Marker(own_x, own_y, SELF_COLOR, f"you {int(float(own.get('hp', 0.0)))}")
    )
    return markers


class VisualHud:
    """Owns the second window. Created lazily by the session when
    enabled; every failure degrades to 'no HUD', never to a crash."""

    def __init__(self, maxx: float, maxy: float, size: tuple[int, int] = (480, 480)) -> None:
        import pygame

        self.maxx = maxx
        self.maxy = maxy
        self.size = size
        self.screen = pygame.display.set_mode(size)
        pygame.display.set_caption("Iron Front -- visual HUD")
        self._font = None

    def _font_or_none(self):
        import pygame

        if self._font is None:
            try:
                self._font = pygame.font.Font(None, 18)
            except Exception:  # noqa: BLE001 -- no font = dots only
                return None
        return self._font

    def draw(self, own: dict, entities: dict[int, dict], vehicles: dict[int, dict]) -> None:
        import pygame

        width, height = self.size
        self.screen.fill(BACKGROUND)
        for gx in range(0, int(self.maxx) + 1, int(GRID_STEP_U)):
            sx, _ = world_to_screen(gx, 0, self.maxx, self.maxy, width, height)
            pygame.draw.line(self.screen, GRID, (sx, 0), (sx, height))
        for gy in range(0, int(self.maxy) + 1, int(GRID_STEP_U)):
            _, sy = world_to_screen(0, gy, self.maxx, self.maxy, width, height)
            pygame.draw.line(self.screen, GRID, (0, sy), (width, sy))

        font = self._font_or_none()
        for marker in compute_markers(
            own, entities, vehicles, self.maxx, self.maxy, width, height
        ):
            pygame.draw.circle(self.screen, marker.color, (marker.x, marker.y), MARKER_RADIUS)
            if font is not None and marker.label:
                self.screen.blit(font.render(marker.label, True, TEXT_COLOR),
                                 (marker.x + MARKER_RADIUS + 2, marker.y - MARKER_RADIUS))
            if marker.color == SELF_COLOR:
                end = facing_endpoint(marker.x, marker.y, float(own.get("facing", 0.0)))
                pygame.draw.line(self.screen, SELF_COLOR, (marker.x, marker.y), end)

        pygame.display.flip()
