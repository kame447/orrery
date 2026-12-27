"""What the open endpoints accept, and the exact command a value may become.

The process launcher itself is replaced, not a function of the backend, so
these checks hold wherever the code that starts a program lives.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import orrery_backend as ob  # noqa: E402


class Request:
    def __init__(self, payload):
        self.payload = payload

    async def json(self):
        return self.payload


@pytest.fixture
def started(monkeypatch):
    """Every command that would have started, on a pretended Mac."""
    commands = []

    class Process:
        returncode = 0

        def __init__(self, argv, **options):
            assert isinstance(argv, list) and not options.get("shell")
            commands.append(argv)

        def communicate(self, input=None, timeout=None):
            return b"", b""

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(subprocess, "Popen", Process)
    return commands


def post(handler, payload):
    response = asyncio.run(handler(Request(payload)))
    return response.status, json.loads(response.body)


@pytest.mark.parametrize("payload", [
    None, [], "https://example.com", {}, {"url": None}, {"url": ""}, {"url": 5}, {"url": ["https://example.com"]},
    {"url": "file:///etc/hosts"}, {"url": "FILE:///Applications/Example.app"}, {"url": "/Applications/Example.app"},
    {"url": "javascript:alert(1)"}, {"url": "data:text/html,x"}, {"url": "ssh://example.com"},
    {"url": "vscode://file/x"}, {"url": "mailto:a@example.com"}, {"url": "example.com"}, {"url": "//example.com"},
    {"url": "-a"}, {"url": "--args"}, {"url": "https:"}, {"url": "https:///path"}, {"url": "https://[broken"},
    {"url": "https://example.com/a b"}, {"url": " https://example.com"}, {"url": "https://example.com\n-a"},
    {"url": "https://example.com/\x00"}, {"url": "https://example.com/" + "a" * 4096},
])
def test_open_url_starts_nothing_for_anything_but_a_web_address(started, payload):
    status, body = post(ob.open_url, payload)
    assert status == 400 and body["ok"] is False
    assert started == []


@pytest.mark.parametrize("url", [
    "https://example.com/?a=1&b=%22'#x", "http://127.0.0.1:8791/;$(id)`id`", "HTTPS://example.com/資料",
])
def test_open_url_hands_a_web_address_over_as_one_unchanged_argument(started, url):
    assert post(ob.open_url, {"url": url}) == (200, {"ok": True})
    assert started == [["open", url]]


@pytest.mark.parametrize("payload", [
    None, [], {}, {"path": None}, {"path": ""}, {"path": 5}, {"path": "notes/a.md"}, {"path": "-a"},
    {"path": "file:///etc/hosts"}, {"path": "https://example.com"}, {"path": "/tmp\x00/x"}, {"path": "/" + "a" * 4096},
])
def test_reveal_path_starts_nothing_for_anything_but_an_absolute_path(started, payload):
    status, body = post(ob.reveal_path, payload)
    assert status == 400 and body["ok"] is False
    assert started == []


@pytest.mark.parametrize("literal", [False, True])
def test_reveal_path_starts_nothing_for_a_missing_path(started, tmp_path, literal):
    status, _ = post(ob.reveal_path, {"path": str(tmp_path / "missing"), "literal": literal})
    assert status == 404 and started == []


def test_only_a_plain_folder_or_a_regular_html_file_is_opened(started, tmp_path):
    page = tmp_path / "page.html"
    page.write_text("<!doctype html>")
    link = tmp_path / "link.html"
    link.symlink_to(page)
    script = tmp_path / "run.command"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755)
    app = tmp_path / "Example.app"
    app.mkdir()
    folder = tmp_path / "folder"
    folder.mkdir()
    folder_link = tmp_path / "folder-link"
    folder_link.symlink_to(folder)
    kinds = {}
    for path in (page, link, script, app, folder, folder_link):
        status, body = post(ob.reveal_path, {"path": str(path)})
        assert status == 200
        kinds[path] = body["kind"]
    assert kinds == {page: "html", link: "file", script: "file", app: "bundle", folder: "dir", folder_link: "bundle"}
    assert started == [
        ["open", str(page)], ["open", "-R", str(link)], ["open", "-R", str(script)],
        ["open", "-R", str(app)], ["open", str(folder)], ["open", "-R", str(folder_link)]]
