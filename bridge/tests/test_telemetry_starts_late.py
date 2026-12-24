"""Telemetry can start after the app: the files it serves to the page are asked for until they arrive."""
import json
import os
import sys
import threading
import time
import urllib.request
from collections import Counter
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

BRIDGE = Path(__file__).resolve().parents[1]
FILES = {
    '/telemetry/static/network_graph.css': ('text/css', 'html{--graph:here}'),
    '/mail_node_reader.css': ('text/css', 'html{--reader:here}'),
    '/mail_node_reader.js': ('text/javascript', 'window.OrreryMailNodeReader={fixture:true};'),
}
STATE = """(()=>{const style=getComputedStyle(document.documentElement),
  sheets=[...document.querySelectorAll('link[rel=stylesheet]')].map(link=>link.getAttribute('href'));
  return {graph:style.getPropertyValue('--graph').trim(),reader:style.getPropertyValue('--reader').trim(),
    script:window.OrreryMailNodeReader?.fixture===true,after:sheets.slice(sheets.indexOf('orrery_view.css'),sheets.indexOf('orrery_view.css')+4)};})()"""


@pytest.mark.parametrize('refused', [0, 2])
def test_files_from_telemetry_arrive_whichever_starts_first(refused):
    endpoint = os.environ.get('ORRERY_TEST_CDP_URL')
    if not endpoint:
        pytest.skip('set ORRERY_TEST_CDP_URL to an existing CDP browser')
    sys.path.insert(0, str(BRIDGE.parent))
    from tools.theme_axis_browser_test import _WebSocket
    asked = Counter()

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(BRIDGE), **kwargs)

        def log_message(self, *_):
            pass

        def do_GET(self):
            path = self.path.split('?')[0]
            if path in FILES:
                asked[path] += 1
                if asked[path] <= refused:
                    self.send_error(503)
                    return
                kind, body = FILES[path]
                self.send_response(200)
                self.send_header('Content-Type', kind)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body.encode())
            elif path.startswith(('/telemetry/', '/ws', '/api/')):
                self.send_error(404)
            else:
                super().do_GET()

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    tab = json.load(urllib.request.urlopen(
        urllib.request.Request(endpoint + '/json/new?about:blank', method='PUT'), timeout=5))
    client = _WebSocket(tab['webSocketDebuggerUrl'])
    try:
        client.call('Page.enable')
        client.call('Runtime.enable')
        client.call('Page.navigate', url=f'http://127.0.0.1:{server.server_port}/cockpit.html')
        expected = {'graph': 'here', 'reader': 'here', 'script': True,
                    'after': ['orrery_view.css', '/telemetry/static/network_graph.css',
                              '/mail_node_reader.css', 'mail_graph_effects.css']}
        deadline = time.monotonic() + 20
        state = None
        while state != expected and time.monotonic() < deadline:
            time.sleep(.2)
            state = client.call('Runtime.evaluate', expression=STATE, returnByValue=True).get('result', {}).get('value')
        assert state == expected
        # Nothing is asked for again once it has arrived.
        time.sleep(3.5)
        assert asked == {path: refused + 1 for path in FILES}
    finally:
        server.shutdown()
        try:
            urllib.request.urlopen(endpoint + '/json/close/' + tab['id'], timeout=5)
        except OSError:
            pass
