from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Entity:
    entity_id: int
    x: float = 0.0
    y: float = 0.0
    hp: float = 100.0

    def to_state(self) -> dict:
        return {"id": self.entity_id, "x": self.x, "y": self.y, "hp": self.hp}


@dataclass
class World:
    entities: dict[int, Entity] = field(default_factory=dict)
    _next_id: int = 1

    def spawn(self) -> Entity:
        entity = Entity(entity_id=self._next_id)
        self.entities[entity.entity_id] = entity
        self._next_id += 1
        return entity

    def despawn(self, entity_id: int) -> None:
        self.entities.pop(entity_id, None)

    def apply_move(self, entity_id: int, dx: float, dy: float) -> None:
        entity = self.entities.get(entity_id)
        if entity is None:
            return
        entity.x += dx
        entity.y += dy

    def snapshot(self) -> list[dict]:
        return [e.to_state() for e in self.entities.values()]
