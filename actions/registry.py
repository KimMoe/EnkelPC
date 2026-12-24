"""Action registry mapping action names to allowlisted BaseAction instances."""

from __future__ import annotations

from typing import Any

from actions.base import ActionContext, ActionResult, BaseAction
from actions.core_actions import (
    AudioControlAction,
    FindFilesAction,
    InstallAppAction,
    LaunchAppAction,
    NetworkHelpAction,
    OpenFolderAction,
    OpenSettingAction,
    OpenUrlAction,
    PayBillsAction,
    PowerAction,
    PrintDocumentAction,
    PrinterHelpAction,
    RemoteAccessWarningAction,
    SavePreferenceAction,
    ScamCheckAction,
    SwitchAudioOutputAction,
    SwitchWifiAction,
    TurnOnWifiAction,
    SystemStatusAction,
)
from actions.everyday_actions import (
    CleanupPcAction,
    CloseHungAppAction,
    ListInstalledAppsAction,
    OrganizePhotosAction,
    SearchPhotosAction,
    UninstallAppAction,
    EmptyRecycleBinAction,
    ScreenshotForFamilyAction,
)
from actions.routines import run_safe_routine


class RunRoutineAction(BaseAction):
    """Execute a saved safe Level-1 routine by id or name."""

    name = "run_routine"
    safety_level = 1

    def __init__(self, registry: "ActionRegistry") -> None:
        self._registry = registry

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        target = str(params.get("routine_id") or params.get("name") or "").strip().lower()
        for routine in ctx.routines:
            rid = str(routine.get("id") or "").strip().lower()
            rname = str(routine.get("name") or "").strip().lower()
            if target and (target == rid or target == rname or target in rname):
                return run_safe_routine(routine, self._registry, ctx)
        return ActionResult(ok=False, message_no=f"Jeg fant ingen rutine som heter «{target}».")


class ActionRegistry:
    """Central registry of all allowlisted actions in EnkelPC."""

    def __init__(self) -> None:
        self._actions: dict[str, BaseAction] = {}
        for action in (
            OpenUrlAction(),
            PayBillsAction(),
            OpenSettingAction(),
            OpenFolderAction(),
            LaunchAppAction(),
            AudioControlAction(),
            SwitchAudioOutputAction(),
            PrinterHelpAction(),
            NetworkHelpAction(),
            SwitchWifiAction(),
            TurnOnWifiAction(),
            SystemStatusAction(),
            FindFilesAction(),
            ScamCheckAction(),
            RemoteAccessWarningAction(),
            SavePreferenceAction(),
            InstallAppAction(),
            PowerAction(),
            PrintDocumentAction(),
            CloseHungAppAction(),
            EmptyRecycleBinAction(),
            CleanupPcAction(),
            ListInstalledAppsAction(),
            SearchPhotosAction(),
            OrganizePhotosAction(),
            UninstallAppAction(),
            ScreenshotForFamilyAction(),
            RunRoutineAction(self),
        ):
            self._actions[action.name] = action

    def get(self, name: str) -> BaseAction | None:
        return self._actions.get(name)

    def execute(
        self,
        action_name: str,
        params: dict[str, Any],
        ctx: ActionContext,
        confirmed: bool = False,
    ) -> ActionResult:
        action = self.get(action_name)
        if action is None:
            return ActionResult(
                ok=False,
                message_no=f"Handlingen «{action_name}» er ikke i den godkjente listen min.",
            )
        return action.execute(params, ctx, confirmed=confirmed)
