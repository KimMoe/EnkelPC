"""Base types and 3-tier safety levels for EnkelPC actions."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from platform_layer.base import PlatformBackend


@dataclass
class ActionContext:
    """Shared runtime context passed into every action."""

    backend: PlatformBackend
    catalog: dict[str, Any]
    user_prefs: dict[str, Any]
    routines: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ActionResult:
    """Structured outcome returned by an action."""

    ok: bool
    message_no: str
    requires_confirmation: bool = False
    confirmation_title: str = ""
    confirmation_prompt: str = ""
    pending_action: str = ""
    pending_params: dict[str, Any] = field(default_factory=dict)
    official_site: tuple[str, str] | None = None  # (label, safe_url)
    is_warning: bool = False
    data: dict[str, Any] = field(default_factory=dict)


class BaseAction(ABC):
    """Base class for allowlisted EnkelPC actions."""

    name: str = ""
    safety_level: int = 1  # 1 = auto-run, 2 = confirmation card required

    @abstractmethod
    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        """Run or prepare the action."""
