"""Check the built read-aloud helper with fixed sentences. It plays no sound."""
import io
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import wave

assert len(sys.argv) == 2, "pass exact helper binary"
binary = Path(sys.argv[1]).resolve(strict=True)
started = time.monotonic()
checks = 0
with tempfile.TemporaryDirectory(prefix="chibi-cli-fixture-") as tmp:
    env = {"PATH": os.defpath, "HOME": tmp, "TMPDIR": tmp, "LC_CTYPE": "UTF-8"}
    def run(raw, *args):
        return subprocess.run([str(binary), *args], input=raw, capture_output=True,
                              cwd=tmp, env=env, timeout=15, check=False)
    def expect(result, code, reason):
        global checks
        assert (result.returncode, result.stdout, result.stderr) == (code, b"", reason), reason
        checks += 1
    for text in ("こんにちは。今日は晴れです。", "研究結果を確認します。"):
        result = run((text + "\n").encode())
        assert result.returncode == 0 and not result.stderr, (result.returncode, result.stderr)
        assert 44 < len(result.stdout) <= 960044
        with wave.open(io.BytesIO(result.stdout), "rb") as wav:
            assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getcomptype()) == (1, 2, 24000, "NONE")
            size = wav.getnframes()
            pcm = wav.readframes(size)
            assert len(result.stdout) == 44 + 2 * size and any(pcm) and len(pcm) == 2 * size
        checks += 1
    expect(run(b"\xff"), 65, b"invalid_input\n")
    expect(run(b" \t"), 65, b"invalid_input\n")
    expect(run(b"An English paper only."), 65, b"japanese_text_required\n")
    expect(run("段落一。\n段落二。".encode()), 65, b"invalid_input\n")
    expect(run("あ".encode() * 171), 65, b"input_too_large\n")
    expect(run(b"", "unused-test-argument"), 64, b"arguments_not_supported\n")
    child = subprocess.Popen([str(binary)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             cwd=tmp, env=env)
    try:
        child.stdin.write("入力途中。".encode())
        child.stdin.flush()  # no EOF: helper must not synthesize
        child.terminate()  # this exact test child only
        status = child.wait(timeout=2)
        assert status == -signal.SIGTERM and child.stdout.read() == b""
        checks += 1
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=2)
        child.stdin.close()
        child.stdout.close()
        child.stderr.close()
assert checks == 9, checks
print(f"orrery-chibi-speak: {checks}/9, {time.monotonic()-started:.3f}s")
