"""Shapes shared between the agent's modules."""
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class CommandResult:
    status: Literal["done", "failed"]
    detail: str | None = None
    data: dict | None = None
