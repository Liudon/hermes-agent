"""``reload-routes`` control verb: a ``gateway.profile_routes`` edit applied without a restart.

Routes are read from ``runner.config.profile_routes`` on every inbound message, so an edit in
``config.yaml`` takes effect the moment that attribute names the new list — the only thing standing
between the two is that boot is the sole writer today. Provisioning flows that append a route (a new
profile taking over a chat on the shared bot) had to restart the gateway, dropping every live session,
to pick up one line of config.

The swap is a whole-list replacement done on the loop: dispatch reads the attribute without a lock, so
it must observe either the old list or the new one, never a list being appended to. A failed read keeps
the routes the gateway is already serving — the same fail-closed verdict ``reconcile-platforms`` makes,
through the same one strict config read.
"""

from __future__ import annotations

import os
import threading
from typing import Any, Callable


def _route_keys(routes: Any) -> list[tuple]:
    """The fields that make one route match, for the ``changed`` answer only."""
    return [(str(getattr(route, "name", "") or ""), str(getattr(route, "platform", "") or ""),
             str(getattr(route, "profile", "") or ""), str(getattr(route, "chat_id", "") or ""),
             str(getattr(route, "user_id", "") or "")) for route in routes or []]


def _apply(runner) -> dict[str, Any]:
    """Re-read ``profile_routes`` and adopt the fresh list. Runs on the loop."""
    from gateway.run_platform_reconcile import PlatformConfigUnreadable, load_platform_config_strict

    live = getattr(runner.config, "profile_routes", None) or []
    try:  # one strict read: the loader's env-only fallback would drop every YAML-held route
        fresh = load_platform_config_strict()
    except PlatformConfigUnreadable as exc:
        return {"applied": False, "changed": False, "reason": "config_unreadable",
                "routes": len(live), "error": str(exc)}
    new = list(getattr(fresh, "profile_routes", None) or [])
    changed = _route_keys(live) != _route_keys(new)
    runner.config.profile_routes = new
    return {"applied": True, "changed": changed, "routes": len(new), "previous": len(live),
            "routes_by_profile": sorted({route.profile for route in new})}


def reload_routes_verb(runner, loop) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Handler for the control socket: reads the config on its executor thread, swaps on the loop."""

    def _handler(params: dict[str, Any]) -> dict[str, Any]:
        box: list[dict[str, Any]] = []
        done = threading.Event()

        def _collect() -> None:
            try:
                box.append(_apply(runner))
            except Exception as exc:  # an unloadable config must not read as "routes applied"
                box.append({"applied": False, "changed": False, "reason": "reload_failed",
                            "routes": len(getattr(runner.config, "profile_routes", None) or []),
                            "error": f"{type(exc).__name__}: {exc}"})
            finally:
                done.set()

        loop.call_soon_threadsafe(_collect)
        if not done.wait(timeout=5.0) or not box:
            raise RuntimeError("reload-routes: the gateway loop did not answer")
        return {**box[0], "pid": os.getpid()}

    return _handler
