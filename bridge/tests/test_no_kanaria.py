"""This fork listens with Whisper only.

Upstream also offers Kanaria, a Japanese model of about 350 MB. It was refused
here. A sync that brings it back in any of these places fails one of these tests.
"""
import asyncio
from pathlib import Path
import re
import sys

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

BRIDGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BRIDGE))
import orrery_backend
import voice_gateway
import voice_profiles
import voice_setup


@pytest.mark.parametrize("interactive", [True, False])
@pytest.mark.parametrize("language", ["auto", "ja", "en"])
@pytest.mark.parametrize("choice", voice_profiles.MODEL_CHOICES)
@pytest.mark.parametrize("profile", voice_profiles.PROFILES)
def test_setup_never_asks_for_or_downloads_kanaria(tmp_path, monkeypatch, profile, choice, language, interactive):
    root = tmp_path / "voice"
    (root / profile).mkdir(mode=0o700, parents=True)
    root.chmod(0o700)
    events, models = [], []
    monkeypatch.setattr(voice_profiles, "ROOT", root)
    monkeypatch.setattr(voice_profiles, "emit", lambda **event: events.append(event))
    monkeypatch.setattr(voice_profiles, "model", models.append)
    monkeypatch.setattr(voice_setup, "installed", lambda folder, name: name == profile)
    monkeypatch.setattr(voice_setup, "build", lambda *_: pytest.fail("built another environment"))

    # Whisper is installed and Kanaria is not, so there is nothing left to set up.
    assert voice_profiles.provision(profile, interactive, choice, language=language)

    assert not [event for event in events if "install" in event]
    assert set(models) == {profile}
    assert "japanese" not in voice_profiles.details(profile, choice)
    assert not voice_profiles.use_kanaria(profile, choice, language)


def test_every_voice_session_uses_whisper_and_the_waiting_worker(monkeypatch):
    sessions = []

    async def session(ws, **options):
        sessions.append((options.get("model"), options.get("allow_standby")))
        await ws.close()

    async def run():
        gateway = voice_gateway.Gateway(orrery_backend.request_from_own_page,
                                        orrery_backend.BackendActivity().prepare_websocket)
        app = web.Application()
        app.router.add_post("/voice/session", gateway.issue)
        app.router.add_get("/voice/ws", gateway.connect)
        async with TestClient(TestServer(app)) as client:
            headers = {"Origin": str(client.make_url("/")).rstrip("/")}
            # The last two are what a browser still sends after an earlier choice.
            for query in ("", "?language=ja", "?language=ja&model=kanaria", "?model=whisper"):
                ticket = await (await client.post("/voice/session", headers=headers)).json()
                ws = await client.ws_connect("/voice/ws" + query, headers=headers)
                await ws.send_str(ticket["ticket"])
                await ws.receive(timeout=5)

    monkeypatch.setattr(voice_gateway, "session", session)
    asyncio.run(asyncio.wait_for(run(), timeout=20))
    assert sessions == [("whisper", True)] * 4


def test_settings_does_not_show_kanaria():
    page = (BRIDGE / "cockpit.html").read_text(encoding="utf-8")
    rows = re.split(r'(?=<div class="settings-row")', page)
    shown = [row[:120] for row in rows if re.search("kanaria", row, re.IGNORECASE)
             and not row.startswith('<div class="settings-row" hidden>')]
    assert shown == []
