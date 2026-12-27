"""Two real Chromium windows on one real Bridge; only the Dashboard is a stand-in."""
from contextlib import ExitStack, contextmanager
import asyncio
import json
import os
import sys
import threading
import time
import urllib.request
from urllib.parse import urlsplit

import pytest
from aiohttp import web

import test_cockpit_portrait_fallback_and_crew_counts as fixture
from test_demo_mode_browser import wait
from tools.theme_axis_browser_test import _WebSocket


QUERY = "?all=1&topology_only=1"
BRIDGE_PATH = "/telemetry/graph"
DASHBOARD_PATH = "/api/graph"
CLOCK = r"""
(() => {
  // Only time is adapted, using the clock idiom in test_cockpit_poll_schedule.py.
  let now = INITIAL, next = 0;
  const timers = new Map();
  const nativeClear = window.clearTimeout.bind(window);
  Date.now = () => now;
  window.setTimeout = (fn, delay = 0, ...args) => {
    if (typeof fn !== "function") throw new Error("unexpected string timer");
    const id = --next;
    timers.set(id, {fn, args, at: now + Math.max(0, Number(delay) || 0)});
    return id;
  };
  window.clearTimeout = id => id < 0 ? timers.delete(id) : nativeClear(id);
  async function flush() { for (let i = 0; i < 50; i++) await Promise.resolve(); }
  window.__topologyTestAdvanceTo = async target => {
    if (!Number.isSafeInteger(target) || target < now) throw new Error("invalid test deadline");
    await flush();
    for (let i = 0; i < 400; i++) {
      let best;
      for (const [id, t] of timers)
        if (t.at <= target && (best === undefined || t.at < timers.get(best).at)) best = id;
      if (best === undefined) { now = target; await flush(); return now; }
      const timer = timers.get(best);
      timers.delete(best);
      now = timer.at;
      Reflect.apply(timer.fn, window, timer.args);
      await flush();
    }
    throw new Error("test clock exceeded timer budget");
  };
})();
"""


VISIBILITY_WITNESS = r"""
(() => {
  const read = () => ({state: document.visibilityState, hidden: document.hidden});
  const initial = read(), changes = [];
  document.addEventListener("visibilitychange", event => {
    changes.push({...read(), trusted: event.isTrusted});
  }, {capture: true});
  window.__topologyVisibilitySnapshot = () => ({initial, current: read(), changes: changes.slice()});
})();
"""


def _json(url):
    with urllib.request.urlopen(url, timeout=3) as response:
        return json.load(response)


def _socket_url(url, port, kind):
    parts = urlsplit(url)
    assert parts.scheme == "ws" and parts.netloc == f"127.0.0.1:{port}"
    assert parts.path.startswith(f"/devtools/{kind}/")
    return url


@contextmanager
def _real_window(browser, endpoint, port):
    target = browser.call("Target.createTarget", url="about:blank", newWindow=True)["targetId"]
    page = None
    try:
        window = browser.call("Browser.getWindowForTarget", targetId=target)["windowId"]
        deadline = time.monotonic() + 3
        item = None
        while time.monotonic() < deadline:
            item = next((p for p in _json(endpoint + "/json/list") if p["id"] == target), None)
            if item:
                break
            time.sleep(0.03)
        assert item and item["type"] == "page", "Chrome did not expose the owned new window"
        page = _WebSocket(_socket_url(item["webSocketDebuggerUrl"], port, "page"), timeout=5)
        yield page, window
    finally:
        try:
            if page is not None:
                page.socket.close()
        finally:
            browser.call("Target.closeTarget", targetId=target)


def _prepare_page(page, origin, initial):
    seen = set()
    receive = page._message

    def observe(deadline):
        msg = receive(deadline)
        if msg.get("method") == "Network.requestWillBeSent":
            info = msg["params"]
            request = info["request"]
            if request["method"] == "GET" and request["url"] == origin + BRIDGE_PATH + QUERY:
                seen.add(info["requestId"])
        return msg

    def js(expression):
        result = page.call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        assert "exceptionDetails" not in result, result.get("exceptionDetails")
        return result.get("result", {}).get("value")

    page._message = observe
    page.call("Page.enable")
    page.call("Runtime.enable")
    page.call("Network.enable")
    page.call("Network.setCacheDisabled", cacheDisabled=True)
    source = f"if (location.origin === {json.dumps(origin)}) {{ {VISIBILITY_WITNESS}\n{CLOCK.replace('INITIAL', str(initial))} }}"
    page.call("Page.addScriptToEvaluateOnNewDocument", source=source)
    return js, seen


def test_visible_topology_polls_share_one_dashboard_get_without_delaying_start(tmp_path, monkeypatch):
    endpoint = os.environ.get("ORRERY_TEST_CDP_URL", "").rstrip("/")
    if not endpoint:
        pytest.skip("requires an isolated Chromium from scripts/test-browser.sh")
    parsed = urlsplit(endpoint)
    assert (parsed.scheme == "http" and parsed.hostname == "127.0.0.1" and parsed.port
            and endpoint == f"http://127.0.0.1:{parsed.port}")
    browser_url = _socket_url(_json(endpoint + "/json/version")["webSocketDebuggerUrl"], parsed.port, "browser")

    admitted, upstream = [], []
    state_lock = threading.Lock()
    gates = {}
    base = fixture._fixture_cockpit_app

    def observed_bridge(*args, **kwargs):
        app, session = base(*args, **kwargs)
        backend = sys.modules["_cockpit_fixture_backend"]
        get = backend.shared_fetch
        dashboard_origin = args[2]

        def observe(inflight, http_session, path, url, *rest, **options):
            task = get(inflight, http_session, path, url, *rest, **options)
            if path == BRIDGE_PATH and url == dashboard_origin + DASHBOARD_PATH + QUERY:
                with state_lock:
                    admitted.append((task, task.done()))
            return task

        monkeypatch.setattr(backend, "shared_fetch", observe)
        return app, session

    def dashboard(app):
        @web.middleware
        async def hold_topology(request, handler):
            if request.method != "GET" or request.path_qs != DASHBOARD_PATH + QUERY:
                return await handler(request)
            with state_lock:
                upstream.append(request.path_qs)
                number = len(upstream)
            # Keep each observed request outstanding until both browser requests
            # actually join it; the clock driver never advances beyond the due tick.
            if number in (3, 4):
                await asyncio.wait_for(gates[number].wait(), timeout=10)
            parent = {3: "NewFixture", 4: "FreshFixture"}.get(number, "BootFixture")
            return web.json_response({
                "topology_only": True, "nodes": [], "edges": [],
                "spawn": [{"source": parent, "target": "KidFixture"}],
            })

        gates.update({number: asyncio.Event() for number in (3, 4)})
        app.middlewares.append(hold_topology)

    def count():
        with state_lock:
            return (len(admitted), len(upstream))

    def assert_visible(js):
        visible = "document.visibilityState==='visible' && !document.hidden"
        assert wait(js, visible, seconds=3), "needs two truly visible Chrome windows"
        witness = js("__topologyVisibilitySnapshot()")
        assert all(row["state"] == "visible" and row["hidden"] is False
                   for row in (witness["initial"], witness["current"], *witness["changes"])), (
            f"hidden window makes the measured run invalid: {witness!r}"
        )
        assert all(row["trusted"] is True for row in witness["changes"]), (
            f"synthetic visibilitychange makes the measured run invalid: {witness!r}"
        )

    def parent_visible(js, name):
        predicate = "typeof lineageParent!=='undefined' && lineageParent.get('KidFixture')===" + json.dumps(name)
        assert wait(js, predicate, seconds=4), f"real topology did not deliver {name}"

    monkeypatch.setattr(fixture, "_fixture_cockpit_app", observed_bridge)
    thread, holder = fixture._start_cockpit_servers(
        tmp_path, monkeypatch, local_agents_fn=lambda: [],
        peer_snapshot_fn=lambda: (200, {"configured": False}), network_core_js="",
        configure_dashboard=dashboard,
    )
    origin = f"http://127.0.0.1:{holder['backend_port']}"
    epoch = int(time.time() * 1000) // 6000 * 6000
    try:
        with ExitStack() as stack:
            browser = _WebSocket(browser_url, timeout=5)
            stack.callback(browser.socket.close)
            a, a_window = stack.enter_context(_real_window(browser, endpoint, parsed.port))
            b, b_window = stack.enter_context(_real_window(browser, endpoint, parsed.port))
            assert a_window != b_window
            a_js, a_seen = _prepare_page(a, origin, epoch + 100)
            b_js, b_seen = _prepare_page(b, origin, epoch + 800)
            a.call("Page.navigate", url=origin + "/cockpit.html")
            parent_visible(a_js, "BootFixture")
            assert_visible(a_js)
            assert (len(a_seen), count()) == (1, (1, 1)), "A's first read must be immediate"
            b.call("Page.navigate", url=origin + "/cockpit.html")
            parent_visible(b_js, "BootFixture")
            assert (len(a_seen), len(b_seen), count()) == (1, 1, (2, 2))
            assert_visible(a_js)
            assert_visible(b_js)
            with state_lock:
                assert admitted[0][0] is not admitted[1][0], "warm-up did not send distinct origin requests"

            for round_index, name in enumerate(("NewFixture", "FreshFixture"), start=1):
                tick = epoch + 6000 * round_index
                # If baseline timers are still due at +6100/+6800, this check
                # fails: a longer server hold cannot turn them into a pass.
                for js in (a_js, b_js):
                    assert_visible(js)
                    assert js(f"__topologyTestAdvanceTo({tick})") == tick
                expected = (2 + 2 * round_index, 2 + round_index)
                expression = f"Date.now()==={tick}"
                expected_browser = (1 + round_index,) * 2

                def arrived(probe):
                    return (a_js(probe) and b_js(probe) and count() == expected
                            and (len(a_seen), len(b_seen)) == expected_browser)

                arrived_in_window = wait(arrived, expression, seconds=3)
                assert_visible(a_js)
                assert_visible(b_js)
                assert arrived_in_window, (
                    f"Chrome/Bridge/Dashboard counts: {(len(a_seen), len(b_seen))!r}, {count()!r}"
                )
                with state_lock:
                    (first, first_done), (second, second_done) = admitted[-2:]
                    assert first is second and not (first_done or second_done or first.done()), (
                        "two accepted wire requests must share the same unfinished real task"
                    )
                holder["loop"].call_soon_threadsafe(gates[expected[1]].set)
                parent_visible(a_js, name)
                parent_visible(b_js, name)
                assert_visible(a_js)
                assert_visible(b_js)
                assert count() == expected
    finally:
        for gate in gates.values():
            holder["loop"].call_soon_threadsafe(gate.set)
        fixture._stop_cockpit_servers(thread, holder)
