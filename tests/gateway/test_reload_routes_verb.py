"""``reload-routes``: a ``profile_routes`` edit reaches the running gateway, and a broken config.yaml
never costs it the routes it is serving."""

from __future__ import annotations

import asyncio
import threading

import pytest

from gateway import run_profile_routes_verb
from gateway.profile_routing import ProfileRoute
from hermes_constants import get_hermes_home

_ROUTE_BLOCK = """
gateway:
  profile_routes:
    - name: alice
      platform: feishu
      profile: u_alice
      user_id: "u_alice_tenant"
    - name: bob
      platform: feishu
      profile: u_bob
      chat_id: "oc_bob"
"""


class _Runner:
    """The one thing the verb reads: the config object dispatch resolves routes from."""

    def __init__(self, routes):
        self.config = type("Config", (), {"profile_routes": routes})()


def _verb(runner):
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    try:
        return run_profile_routes_verb.reload_routes_verb(runner, loop)({})
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=5)
        loop.close()


def _live_route():
    return ProfileRoute(name="carol", platform="feishu", profile="u_carol", user_id="u_carol_tenant")


@pytest.fixture
def config_file():
    home = get_hermes_home()
    path = home / "config.yaml"
    path.write_text(_ROUTE_BLOCK, encoding="utf-8")
    return path


def test_appended_route_applies_without_a_restart(config_file):
    """Boot was the only writer of ``profile_routes``; after an edit, dispatch must see the new list."""
    live = [_live_route()]
    runner = _Runner(live)

    answer = _verb(runner)

    assert answer["applied"] is True and answer["changed"] is True
    assert answer["routes"] == 2 and answer["previous"] == 1
    assert answer["routes_by_profile"] == ["u_alice", "u_bob"]
    assert [(r.name, r.user_id, r.chat_id) for r in runner.config.profile_routes] == [
        ("alice", "u_alice_tenant", None), ("bob", None, "oc_bob")]
    # The swap replaces the list instead of mutating it: dispatch holds no lock.
    assert [r.name for r in live] == ["carol"]


def test_unreadable_config_keeps_the_routes_in_service(config_file):
    """A YAML failure must not read as "no routes": the gateway keeps routing as it was."""
    config_file.write_text("gateway:\n  profile_routes: [unclosed\n", encoding="utf-8")
    live = [_live_route()]
    runner = _Runner(live)

    answer = _verb(runner)

    assert answer["applied"] is False and answer["reason"] == "config_unreadable"
    assert answer["routes"] == 1
    assert runner.config.profile_routes is live
