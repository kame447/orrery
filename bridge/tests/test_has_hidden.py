"""A `:has()` that tests `[hidden]` stalls typing: see hidden_mirror.js."""
import re
from pathlib import Path

BRIDGE = Path(__file__).resolve().parents[1]


def has_arguments(css):
    for found in re.finditer(r":has\(", css):
        end, depth = found.end(), 1
        while depth:
            depth += {"(": 1, ")": -1}.get(css[end], 0)
            end += 1
        yield css[found.end():end - 1]


def stylesheets():
    for path in sorted(BRIDGE.glob("*.css")):
        yield path.name, path.read_text()
    for path in sorted(BRIDGE.glob("*.html")):
        yield path.name, "".join(re.findall(r"<style[^>]*>(.*?)</style>", path.read_text(), re.S))


def test_no_has_argument_tests_hidden():
    assert [(name, inner) for name, css in stylesheets()
            for inner in has_arguments(re.sub(r"/\*.*?\*/", "", css, flags=re.S)) if "[hidden" in inner] == []


def test_every_data_off_element_is_mirrored():
    """A `[data-off]` rule on an element the script does not copy onto never matches."""
    script = (BRIDGE / "hidden_mirror.js").read_text()
    targets = {t.strip() for t in re.search(r"TARGETS=`(.*?)`", script, re.S)[1].split(",")}
    missing = []
    for name, css in stylesheets():
        for inner in has_arguments(re.sub(r"/\*.*?\*/", "", css, flags=re.S)):
            inner = inner.replace(":not([data-off])", "[data-off]")
            inner = re.sub(r":is\([^()]*\)", "", inner)
            for compound in re.split(r"[\s>+~,]+", inner):
                if "[data-off]" not in compound:
                    continue
                simple = set(re.findall(r"^[a-z]+|[.#][\w-]+|\[[^\]]+\]", compound.split("[data-off]")[0]))
                if not simple & targets:
                    missing.append((name, compound))
    assert missing == []
