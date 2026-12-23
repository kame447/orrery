"""What the clipboard endpoints answer and which files they will read.

No reader program runs: starting one is replaced for every test, so the real
clipboard is neither read nor changed, wherever the code that reads it lives.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

BRIDGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BRIDGE))
import host_apps  # noqa: E402
import orrery_backend as ob  # noqa: E402


class Request:
    def __init__(self, payload=None, *, length=2):
        self.payload = {} if payload is None else payload
        self.content_length = length

    async def json(self):
        return self.payload


@pytest.fixture
def host(monkeypatch):
    """Pretend to be on a host whose reader programs answer ``replies``."""
    ran = []

    def pretend(kind, **replies):
        monkeypatch.setattr(host_apps, "_sys_platform", lambda: "darwin" if kind == "mac" else "linux")
        monkeypatch.setattr(host_apps, "_proc_version", lambda: "microsoft" if kind == "wsl" else "generic")
        monkeypatch.setattr(shutil, "which", lambda name: "/fixture/" + name)

        async def start(*argv, **options):
            ran.append(argv)
            reply = replies[Path(argv[0]).name.split(".")[0]]
            if isinstance(reply, Exception):
                raise reply
            code, output = reply(argv) if callable(reply) else reply

            class Process:
                returncode = code

                async def communicate(self):
                    return output, b"reader said no" if code else b""

            return Process()

        monkeypatch.setattr(asyncio, "create_subprocess_exec", start)
        return ran

    return pretend


def answer(handler, *args, **options):
    response = asyncio.run(handler(Request(*args, **options)))
    return response.status, json.loads(response.body)


@pytest.mark.parametrize("reply,expected", [
    ((0, b'{"changeCount": 5, "files": ["/a.pdf", "", 3]}'), {"files": ["/a.pdf"]}),
    ((0, b'["/old-reader.pdf"]'), {"files": ["/old-reader.pdf"]}),
    ((0, b'{"changeCount": 5, "files": []}'), {"files": []}),
    ((0, b'{"changeCount": 0, "files": []}'), {"files": [], "error": "clipboard_no_session"}),
    ((0, b"not json"), {"files": [], "error": "clipboard_unreadable"}),
    ((0, b""), {"files": [], "error": "clipboard_unreadable", "detail": ""}),
    ((1, b""), {"files": [], "error": "clipboard_unreadable", "detail": "reader said no"}),
    (OSError("missing"), {"files": [], "error": "clipboard_unavailable"}),
])
def test_mac_files_tell_an_empty_clipboard_from_a_failed_reader(host, reply, expected):
    ran = host("mac", osascript=reply)
    assert answer(ob.serve_clipboard_files) == (200, expected)
    script = (BRIDGE / "clipboard_mac.jxa").read_text(encoding="utf-8")
    assert ran == [("osascript", "-l", "JavaScript", "-e", script)]


@pytest.mark.parametrize("reply,expected", [
    ((0, b'{"changeCount": 5, "attachments": [{"name": "a"}]}'), {"attachments": [{"name": "a"}]}),
    ((0, b'{"changeCount": 0, "attachments": []}'), {"error": "clipboard_no_session"}),
    ((0, b'{"changeCount": 5, "attachments": "x"}'), {"error": "clipboard_unavailable"}),
    ((0, b"not json"), {"error": "clipboard_unavailable"}),
    ((1, b"{}"), {"error": "clipboard_unavailable"}),
    (OSError("missing"), {"error": "clipboard_unavailable"}),
])
def test_mac_attachments_are_only_what_the_reader_returned(host, reply, expected):
    ran = host("mac", osascript=reply)
    assert answer(ob.serve_clipboard_attachments) == (200, expected)
    script = (BRIDGE / "clipboard_mac.jxa").read_text(encoding="utf-8")
    assert ran == [("osascript", "-l", "JavaScript", "-e", script, "--", "snapshot")]


@pytest.mark.parametrize("payload,length", [
    ({"path": "/etc/hosts"}, 22), ({"files": []}, 13), ([], 2), ("x", 3), ({}, 65), ({}, None),
])
@pytest.mark.parametrize("kind", ["mac", "wsl", "linux"])
def test_a_request_that_carries_anything_reads_nothing(host, kind, payload, length):
    ran = host(kind)
    assert answer(ob.serve_clipboard_attachments, payload, length=length) == (
        400, {"error": "clipboard_request_invalid"})
    assert ran == []


def test_plain_linux_has_no_clipboard_attachments(host):
    ran = host("linux")
    assert answer(ob.serve_clipboard_attachments) == (200, {"error": "clipboard_unsupported"})
    assert ran == []


def copied(host, paths):
    """The attachments for files copied on Windows, already spelled for WSL."""
    listed = "".join(f"F\tC:\\{index}\r\n" for index in range(len(paths)))
    host("wsl", powershell=(0, ("S\t1\r\n" + listed).encode()),
         wslpath=lambda argv: (0, str(paths[int(argv[-1][3:])]).encode()))
    status, body = answer(ob.serve_clipboard_attachments)
    assert status == 200
    return body


def test_only_regular_files_with_an_absolute_path_are_read(host, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    good = tmp_path / "note.md"
    good.write_bytes(b"# Draft")
    link = tmp_path / "link.md"
    link.symlink_to(good)
    empty = tmp_path / "empty.md"
    empty.touch()
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe)
    assert copied(host, [link, empty, pipe, tmp_path]) == {"attachments": [], "skipped": 4}
    body = copied(host, [good, "note.md", tmp_path / "missing"])
    assert body["skipped"] == 2
    [attachment] = body["attachments"]
    assert attachment["name"] == "note.md" and base64.b64decode(attachment["data"]) == b"# Draft"


def test_files_over_the_upload_limits_are_not_read(host, tmp_path, monkeypatch):
    import mobile_file
    import mobile_image
    monkeypatch.setattr(mobile_file, "MAX_FILE_BYTES", 100)
    monkeypatch.setattr(mobile_image, "MAX_IMAGE_BYTES", 10)
    for name, size in (("big.txt", 101), ("photo.png", 11), ("one.txt", 60), ("two.txt", 60)):
        (tmp_path / name).write_bytes(b"x" * size)
    body = copied(host, [tmp_path / name for name in ("big.txt", "photo.png", "one.txt", "two.txt")])
    assert [attachment["name"] for attachment in body["attachments"]] == ["one.txt"]
    assert body["oversized"] == 3 and body["skipped"] == 0
