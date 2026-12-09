"""The browser tests' static servers must listen with a backlog a browser can fill."""

from pathlib import Path
from unittest import mock

import pytest

from asset_server import AssetServer

HERE = Path(__file__).parent
BROWSER_SERVER_FILES = (
    "test_split_remote_agents.py", "test_demo_mode_browser.py",
    "test_peer_row_hover_card.py", "test_peer_graph.py",
    "test_button_language_browser.py", "test_context_rotation_browser.py",
    "test_roster_bulk_reboot.py", "test_roster_edit.py", "test_tooltip.py",
)


def test_listen_runs_with_the_backlog_the_browser_needs():
    # The backlog is read inside the constructor's listen(), so it has to be set before
    # construction; the stdlib default of 5 overflows when a page asks for ~50 assets.
    with mock.patch("socket.socket.listen") as listen:
        server = AssetServer(("127.0.0.1", 0), mock.Mock())
        server.server_close()
    listen.assert_called_once_with(32)


@pytest.mark.parametrize("name", BROWSER_SERVER_FILES)
def test_browser_tests_serve_the_page_from_the_asset_server(name):
    source = (HERE / name).read_text(encoding="utf-8")
    assert "AssetServer((" in source
    assert "ThreadingHTTPServer((" not in source
    assert "request_queue_size" not in source  # an assignment after construction has no effect
