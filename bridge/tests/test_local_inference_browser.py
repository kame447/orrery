"""Exercise model controls in the real cockpit against an isolated service fixture."""

from contextlib import contextmanager
from copy import deepcopy
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import threading
from urllib.parse import urlsplit

import pytest


BRIDGE = Path(__file__).resolve().parents[1]
ENDPOINT = "/api/local-inference"
REMOTE = "/telemetry/peer-relay/fixture-gpu" + ENDPOINT
PANEL = "#localInferencePopover"


class InferenceFixture:
    def __init__(self):
        self.lock = threading.RLock()
        self.reset()

    def reset(self):
        self.reads = {"local": 0, "peer": 0}
        self.actions = []
        self.failure = None
        self.reply = None
        self.state = {
            "supported": True, "phase": "idle", "current_model": None,
            "active_requests": 0, "active_sessions": 0, "idle_seconds": 300,
            "gpu": {"used_mib": 140, "total_mib": 24576, "free_mib": 24436},
            "models": [
                {"id": "fixture-a", "label": "Fixture A", "state": "unloaded",
                 "required_free_mib": 21000, "can_load": True, "can_unload": False},
                {"id": "fixture-b", "label": "Fixture B", "state": "unloaded",
                 "required_free_mib": 19000, "can_load": True, "can_unload": False},
            ],
        }

    def snapshot(self, machine):
        with self.lock:
            self.reads[machine] += 1
            if self.failure is not None:
                return self.failure
            if machine == "local":
                return {"supported": False, "reason": "No managed models on this machine."}, 200
            return deepcopy(self.state), 200

    def action(self, machine, body):
        with self.lock:
            self.actions.append((machine, body))
            if self.reply is not None:
                return self.reply
            if body["action"] == "load":
                self.state.update(phase="loading", requested_model=body["model"])
                for model in self.state["models"]:
                    model["can_load"] = model["can_unload"] = False
                    if model["id"] == body["model"]:
                        model["state"] = "loading"
            elif body["action"] == "unload":
                self.state.update(phase="stopping")
            elif body["action"] == "configure":
                self.state.update(idle_seconds=body["idle_seconds"])
            return deepcopy(self.state), 202

    def complete(self, model=None):
        with self.lock:
            self.state.update(phase="ready" if model else "idle", current_model=model)
            self.state.pop("requested_model", None)
            self.state["gpu"].update(used_mib=20480 if model else 140, free_mib=4096 if model else 24436)
            for item in self.state["models"]:
                item.update(state="ready" if item["id"] == model else "unloaded",
                            can_load=item["id"] != model, can_unload=item["id"] == model)


@contextmanager
def serve(telemetry):
    class Handler(SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=BRIDGE, **kwargs)

        def log_message(self, *_):
            pass

        def answer(self, data, status=200):
            payload = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            path = urlsplit(self.path).path
            if path in (ENDPOINT, REMOTE):
                self.answer(*telemetry.snapshot("local" if path == ENDPOINT else "peer"))
            elif path in ("/api/peer-snapshot", "/telemetry/peer-snapshot"):
                self.answer({"configured": True, "machines": [
                    {"id": "fixture-local", "name": "This Mac", "isLocal": True},
                    {"id": "fixture-remote", "name": "Fixture GPU", "peer_label": "fixture-gpu", "isLocal": False},
                ], "agents": [], "messages": []})
            elif path == "/api/version":
                self.answer({"api": 85, "local_inference": True, "machine_resources": False})
            elif path == "/telemetry/prefs":
                self.answer({"prefs": {"oc-settings-reader": "0"}, "rev": 0})
            elif path.startswith(("/api/", "/telemetry/")):
                self.answer({"agents": [], "messages": [], "prefs": {}, "providers": []})
            else:
                super().do_GET()

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            if self.path in (ENDPOINT + "/action", REMOTE + "/action"):
                self.answer(*telemetry.action("local" if self.path == ENDPOINT + "/action" else "peer", body))
            else:
                self.answer({"error": "not_found"}, 404)

        def do_PUT(self):
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            self.answer({"prefs": {}, "rev": 0})

    class Server(ThreadingHTTPServer):
        request_queue_size = 32

    with Server(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/cockpit.html"
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture(scope="module")
def cockpit_origin():
    endpoint = os.environ.get("ORRERY_TEST_CDP_URL")
    if not endpoint:
        pytest.skip("set ORRERY_TEST_CDP_URL to an isolated test browser")
    from tools.docs_media.browser import camera

    telemetry = InferenceFixture()
    with serve(telemetry) as url, camera(endpoint, (1440, 900)) as page:
        page.page.call = partial(page.page.call, timeout=45)
        yield telemetry, page, url


@pytest.fixture
def cockpit(cockpit_origin):
    telemetry, page, url = cockpit_origin
    telemetry.reset()
    page.open(url, "typeof currentCrewPeerSnapshot === 'function' && document.querySelector('#localInferenceBtn')?.hidden === false")
    yield cockpit_origin
    page.page.call("Page.navigate", url="about:blank")


def open_peer(page):
    page.click("#localInferenceBtn")
    page.wait("document.querySelector('#localInferenceMachine option[value=\"fixture-gpu\"]')")
    page.js("""(() => {
      const select = document.querySelector('#localInferenceMachine');
      select.value = 'fixture-gpu'; select.dispatchEvent(new Event('change'));
    })()""")
    page.wait("document.querySelectorAll('input[name=localInferenceModel]').length === 2 && !document.querySelector('#localInferenceLoad').disabled")


def test_remote_load_switch_unload_and_vram(cockpit):
    telemetry, page, _ = cockpit
    assert telemetry.reads == {"local": 0, "peer": 0}, "closed controls must not poll"
    open_peer(page)
    page.click("input[name=localInferenceModel][value=fixture-b]")
    assert not telemetry.actions, "selection alone must not stop a loaded model"
    page.click("#localInferenceLoad")
    page.wait("document.querySelector('#localInferencePopover').dataset.phase === 'loading'")
    assert telemetry.actions == [("peer", {"action": "load", "model": "fixture-b"})]
    assert page.js("document.querySelector('#localInferenceLoad').disabled")
    telemetry.complete("fixture-b")
    page.wait("document.querySelector('#localInferencePopover').dataset.phase === 'ready'")
    assert page.js("document.querySelector('#localInferenceVRAM').textContent") == "20.00 / 24.00 GiB"
    assert page.js("document.querySelector('#localInferenceStatus').textContent") == "Model is ready."
    page.click("input[name=localInferenceModel][value=fixture-a]")
    assert page.js("document.querySelector('#localInferenceLoad').textContent") == "Switch model"
    page.click("#localInferenceLoad")
    page.wait("document.querySelector('#localInferencePopover').dataset.phase === 'loading'")
    telemetry.complete("fixture-a")
    page.wait("document.querySelector('#localInferencePopover').dataset.phase === 'ready'")
    page.click("#localInferenceUnload")
    page.wait("document.querySelector('#localInferencePopover').dataset.phase === 'stopping'")
    telemetry.complete()
    page.wait("document.querySelector('#localInferencePopover').dataset.phase === 'idle'")
    assert telemetry.actions[-1] == ("peer", {"action": "unload", "model": "fixture-a"})
    assert page.js("document.querySelector('#localInferenceVRAM').textContent") == "0.14 / 24.00 GiB"


def test_busy_gpu_protects_work_and_configures_idle(cockpit):
    telemetry, page, _ = cockpit
    telemetry.complete("fixture-a")
    telemetry.state.update(active_requests=1, active_sessions=1)
    # Deliberately permissive model flags: active work must still disable destructive controls.
    telemetry.state["models"][1]["can_load"] = True
    page.click("#localInferenceBtn")
    page.wait("document.querySelector('#localInferenceMachine option[value=\"fixture-gpu\"]')")
    page.js("document.querySelector('#localInferenceMachine').value='fixture-gpu';document.querySelector('#localInferenceMachine').dispatchEvent(new Event('change'))")
    page.wait("document.querySelector('#localInferencePopover').dataset.phase === 'ready'")
    page.click("input[name=localInferenceModel][value=fixture-b]")
    assert page.js("document.querySelector('#localInferenceLoad').disabled && document.querySelector('#localInferenceUnload').disabled")
    assert "In use" in page.js("document.querySelector('#localInferenceReason').textContent")
    page.js("document.querySelector('#localInferenceIdle').value='30';document.querySelector('#localInferenceIdle').dispatchEvent(new Event('input'))")
    assert page.js("document.querySelector('#localInferenceSave').disabled")
    page.js("document.querySelector('#localInferenceIdle').value='600';document.querySelector('#localInferenceIdle').dispatchEvent(new Event('input'))")
    page.click("#localInferenceSave")
    page.wait("document.querySelector('#localInferenceStatus').textContent === 'Idle timeout saved.'")
    assert telemetry.actions == [("peer", {"action": "configure", "idle_seconds": 600})]
    assert not page.js("document.querySelector('#localInferenceIdle').disabled")


def test_unsupported_errors_and_missing_vram_are_explicit(cockpit):
    telemetry, page, _ = cockpit
    page.click("#localInferenceBtn")
    page.wait("document.querySelector('#localInferenceStatus').textContent.includes('No managed models')")
    assert page.js("document.querySelector('#localInferenceBody').hidden")
    telemetry.state["gpu"] = None
    telemetry.state["models"][0].update(can_load=False, reason="<img src=x onerror=window.injected=true> GPU occupied")
    page.js("document.querySelector('#localInferenceMachine').value='fixture-gpu';document.querySelector('#localInferenceMachine').dispatchEvent(new Event('change'))")
    page.wait("document.querySelectorAll('input[name=localInferenceModel]').length === 2")
    assert page.js("document.querySelector('#localInferenceVRAMMeter').hidden")
    assert page.js("document.querySelector('#localInferenceVRAM').textContent") == "Not available"
    assert page.js("document.querySelector('#localInferenceLoad').disabled")
    assert page.js("document.querySelector('#localInferencePopover img') === null && !window.injected")
    telemetry.failure = ({"error": "Peer unreachable"}, 503)
    page.click("#localInferenceRefresh")
    page.wait("document.querySelector('#localInferenceStatus').textContent === 'Peer unreachable'")
    assert page.js("document.querySelector('#localInferenceBody').hidden")


def test_closed_hidden_and_keyboard_controls(cockpit):
    telemetry, page, _ = cockpit
    open_peer(page)
    page.js("document.querySelector('#localInferenceRefresh').focus()")
    page.key("Escape")
    page.wait("!document.querySelector('#localInferencePopover').matches(':popover-open')")
    page.wait("document.activeElement.id === 'localInferenceBtn'")
    before = deepcopy(telemetry.reads)
    page.js("new Promise(resolve => setTimeout(resolve, 5600))")
    assert telemetry.reads == before
    page.js("document.querySelector('#localInferenceBtn').focus()")
    # Native button activation needs the character event as well as keyDown.
    page.page.call("Input.dispatchKeyEvent", type="keyDown", key="Enter", code="Enter",
                   windowsVirtualKeyCode=13, text="\r", unmodifiedText="\r")
    page.page.call("Input.dispatchKeyEvent", type="keyUp", key="Enter", code="Enter",
                   windowsVirtualKeyCode=13)
    page.wait("document.querySelector('#localInferencePopover').matches(':popover-open')")
    page.wait("!document.querySelector('#localInferenceBody').hidden")
    page.js("Object.defineProperty(document,'hidden',{configurable:true,value:true});document.dispatchEvent(new Event('visibilitychange'))")
    before = deepcopy(telemetry.reads)
    page.js("new Promise(resolve => setTimeout(resolve, 5600))")
    assert telemetry.reads == before
    page.js("delete document.hidden;document.dispatchEvent(new Event('visibilitychange'))")
    page.wait("!document.querySelector('#localInferenceBody').hidden")
