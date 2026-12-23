"""Minimal Chrome DevTools client shared by the browser tests."""

from __future__ import annotations

import json
import time


def reload_page(client, timeout: float = 15, **params):
    """Reload, and return only once the new document is the one answering.

    The old document can still answer for a moment after Page.reload returns,
    so a wait for something it already had would pass on it.
    """
    client.call("Runtime.evaluate", expression="window.__beforeReload=true")
    client.call("Page.reload", **params)
    probe = "!window.__beforeReload&&document.readyState!=='loading'"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = client.call("Runtime.evaluate", expression=probe, returnByValue=True)
        except RuntimeError:  # the old document went away mid-evaluation
            result = {}
        if result.get("result", {}).get("value") is True:
            return
        time.sleep(0.05)
    raise AssertionError("The page did not reload")


class _MiniCDP:
    def __init__(self, ws_url: str):
        import websockets.sync.client as ws_sync

        self.ws = ws_sync.connect(ws_url, max_size=16 * 1024 * 1024)
        self.seq = 0

    def call(self, method: str, **params):
        self.seq += 1
        req_id = self.seq
        self.ws.send(json.dumps({"id": req_id, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv(timeout=15))
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} failed: {msg['error']}")
                return msg.get("result", {})

    def eval(self, expression: str):
        res = self.call(
            "Runtime.evaluate",
            expression=expression,
            awaitPromise=True,
            returnByValue=True,
        )
        if "exceptionDetails" in res:
            raise RuntimeError(f"JS exception: {res['exceptionDetails']}")
        return res.get("result", {}).get("value")

    def close(self):
        self.ws.close()
