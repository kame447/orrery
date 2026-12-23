"""Download the pinned voice files for the read-aloud helper, or reuse verified copies."""
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import urllib.request

FILES = (
    ("simulacra-inc/chibi-tts", "f1d97065f3bd87586e2af41aef24e9acc8569c95", "chibi-runtime/chibi-tts-int4.gguf",
     3100096, "1679d028b8a70e3fe5838b1b96be94ec3f97dd375dfd7122b038b9cdd1004fe2"),
    ("simulacra-inc/chibi-yomi", "d76d99c3c193db5bdd3086cb1723e80fb70749fd", "chibi-runtime/chibi-yomi-int4.gguf",
     6764960, "a3257c28c7c8666c9918bcd59e9865098d94382af58bb515198816bade85a873"),
    ("simulacra-inc/chibi-yomi", "d76d99c3c193db5bdd3086cb1723e80fb70749fd", "words.tsv",
     193974, "81fe65501b38d1428b8b23b721163d4cd80a2add9789f30fa1b66f799c0e5c3e"),
)


def matches(data, size, digest):
    return len(data) == size and hashlib.sha256(data).hexdigest() == digest


def fetch(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for repository, revision, name, size, digest in FILES:
        target = folder / Path(name).name
        if target.is_file() and matches(target.read_bytes(), size, digest):
            continue
        url = f"https://huggingface.co/{repository}/resolve/{revision}/{name}"
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read(size + 1)
        if not matches(data, size, digest):
            sys.exit(f"{target.name}: the download does not match the pinned size and SHA-256")
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as part:
            part.write(data)
        os.replace(part.name, target)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: fetch_models.py FOLDER")
    fetch(Path(sys.argv[1]))
