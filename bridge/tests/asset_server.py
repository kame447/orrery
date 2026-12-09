"""Static-asset test server with a listen backlog sized for a browser.

cockpit.html pulls about fifty scripts and styles at once over HTTP/1.0. The
stdlib default backlog is 5, and it is applied when the server is constructed,
so it must be a class attribute: assigning it to an instance afterwards does
nothing. Test servers that a real browser loads the cockpit from use this class.
"""

from http.server import ThreadingHTTPServer


class AssetServer(ThreadingHTTPServer):
    request_queue_size = 32
