"""The local fleet sync role and its cockpit route."""
import asyncio
from pathlib import Path
import subprocess
import sys

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fleet_role  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_machine(tmp_path, monkeypatch):
    """No test reads or writes this machine's role or status."""
    monkeypatch.setenv("ORRERY_FLEET_ROLE_PATH", str(tmp_path / "role/fleet.json"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))


@pytest.mark.parametrize("content", [None, "not json", "[]", '{"role":"leader"}', '{"role":"sub"}',
                                     '{"role":"sub","main":"../x"}', '{"role":"main","main":"lab"}'])
def test_missing_or_invalid_role_is_off(content):
    if content is not None:
        fleet_role.role_path().parent.mkdir(parents=True)
        fleet_role.role_path().write_text(content)
    assert fleet_role.read() == {"role": "off", "main": None}


def test_saving_a_role_starts_nothing_and_drops_the_old_report(monkeypatch):
    fleet_role.status_path().parent.mkdir(parents=True)
    fleet_role.status_path().write_text('{"status":"current"}')
    for name in ("run", "Popen", "check_output"):
        monkeypatch.setattr(subprocess, name, lambda *args, **kw: pytest.fail("must not start anything"))
    for role, main in (("main", None), ("sub", "lab"), ("off", None)):
        fleet_role.write(role, main)
        assert fleet_role.read() == {"role": role, "main": main}
    assert not fleet_role.status_path().exists()
    with pytest.raises(ValueError):
        fleet_role.write("sub", None)


def test_role_route_is_local_only():
    import orrery_backend as backend

    async def check():
        app = web.Application(middlewares=[backend.own_page_only, backend.json_writes_only])
        app.router.add_get("/telemetry/fleet-role", backend.fleet_role_setting)
        app.router.add_post("/telemetry/fleet-role", backend.fleet_role_setting)
        async with TestClient(TestServer(app)) as client:
            url = "/telemetry/fleet-role"
            assert (await (await client.get(url)).json())["role"] == "off"
            foreign = await client.post(url, json={"role": "main"}, headers={"Origin": "http://example.com"})
            assert foreign.status == 403
            bad = await client.post(url, json={"role": "sub", "main": "a/b"})
            assert bad.status == 400 and fleet_role.read()["role"] == "off"
            saved = await client.post(url, json={"role": "sub", "main": "lab"})
            assert saved.status == 200 and fleet_role.read() == {"role": "sub", "main": "lab"}
    asyncio.run(check())
    assert not any("fleet-role" in tail
                   for tail in backend.PEER_RELAY_GET_TAILS | backend.PEER_RELAY_POST_TAILS)
