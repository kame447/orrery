# Read-aloud helper: third-party notices

`orrery-chibi-speak` contains the parts below. ORRERY's own files are under the repository's LICENSE.

## chibi-runtime v0.2.0

- Source: https://github.com/simulacra-inc/chibi-runtime, commit 2f92f5b1e471a8f871525d7263858e7fcabace5b
- Copyright 2026 Sakasegawa. Apache License 2.0 (`chibi-runtime/LICENSE`)
- Changes by ORRERY:
  - Only the `core`, `tts` and `yomi` crates are included. Their `src` folders are unchanged.
  - The `examples` folders and their entries in `Cargo.toml` were removed, and `Cargo.lock` was reduced to match.
  - `crates/orrery-native` was added: a C interface for the helper.
  - `chibi-frontend.js` is `js/frontend.js` with the export at the end replaced.

## Voice files

Downloaded at build time by `fetch_models.py`, checked by SHA-256 and embedded in the helper unchanged.

- chibi-tts, int4: https://huggingface.co/simulacra-inc/chibi-tts, revision f1d97065f3bd87586e2af41aef24e9acc8569c95
- chibi-yomi, int4, and `words.tsv`: https://huggingface.co/simulacra-inc/chibi-yomi, revision d76d99c3c193db5bdd3086cb1723e80fb70749fd

The files are not in this repository. Both model pages state the Apache License 2.0 for these files, including
`words.tsv`, and list the training data. chibi-tts learned from synthetic speech of Irodori-TTS v4.1-Small (MIT), in
voices designed from text captions. The page of Irodori-TTS adds ethical restrictions to its license: no impersonation
of a person without their consent, and no speech meant to mislead. chibi-yomi learned from Japanese Wikipedia sentences
(CC BY-SA 4.0) and synthetic sentences.

This project relies on the publisher's statement that the resulting files are under the Apache License 2.0, including the
model trained on CC BY-SA 4.0 text. That is this project's own reading, not legal advice. Anyone who distributes a built
helper, which embeds these files, should check it for themselves.

## Rust crates

serde_json, serde_core, itoa (MIT or Apache-2.0), zmij (MIT) and memchr (Unlicense or MIT, Copyright (c) 2015 Andrew
Gallant) are used under the MIT License:

Permission is hereby granted, free of charge, to any
person obtaining a copy of this software and associated
documentation files (the "Software"), to deal in the
Software without restriction, including without
limitation the rights to use, copy, modify, merge,
publish, distribute, sublicense, and/or sell copies of
the Software, and to permit persons to whom the Software
is furnished to do so, subject to the following
conditions:

The above copyright notice and this permission notice
shall be included in all copies or substantial portions
of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF
ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED
TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A
PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT
SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION
OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR
IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER
DEALINGS IN THE SOFTWARE.
