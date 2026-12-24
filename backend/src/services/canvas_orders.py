"""Validated, signed snapshot for one node execution, independent of its transport."""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from services.canvas_store import CanvasModel, Mode, Ratio
from services.studio_assets import CardID
from services.studio_runtime import Charge


class Target(CanvasModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]{0,63}$")
    name: str
    kind: Literal["image", "video"]
    version: int
    steps: int
    needs_image: bool
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    output: str
    frames: int | None = None
    fps: float | None = None
    models: list[str]


class Request(CanvasModel):
    request_id: CardID
    node_id: CardID
    revision: int = Field(ge=0)
    real: bool = False


class Order(Request):
    project_revision: int
    tool: str
    tool_version: int
    params: dict
    name: str
    kind: Literal["image", "video"]
    prompt: str
    ratio: Ratio
    mode: Mode
    inputs: list[CardID]
    references: list[str]
    digests: list[str] = Field(default_factory=list)
    model: str
    resolution: str = ""
    duration: int | None = None
    estimate: dict | None = None
    budget_fen: int | None = None
    fps: int | None = None
    target: Target | None = None

    def charge(self) -> Charge:
        estimate = self.estimate["estimated_fen"] if self.estimate else 0
        return Charge("canvas_" + self.kind, 0, self.kind, 1, self.model_dump(mode="json"), estimate)
