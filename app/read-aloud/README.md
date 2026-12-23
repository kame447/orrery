# PDF read-aloud helpers

Source of two macOS command-line helpers for reading a PDF aloud:

- `orrery-chibi-speak`: Japanese text on stdin (up to 512 bytes), a WAV on stdout. The voice files are embedded, so it
  needs no network. It opens no audio device.
- `orrery-pdf-page-reader`: built from `../src-tauri/helpers/pdf-page-reader.swift`.

No released app includes or runs them yet: the app build does not use this folder, and CI does not build it. They need
Apple silicon and macOS 13 or later.

## Build

Requires the Xcode command-line tools, Rust with the `aarch64-apple-darwin` target, and Python 3:

```sh
bash app/read-aloud/build.sh
```

The first build downloads about 10 MB of voice files from Hugging Face and checks their size and SHA-256. They are kept
in `target/`, which Git ignores. The helpers are written to `target/bundle/`. The build ends with `check_cli.py`, which
checks the output of `orrery-chibi-speak` without playing it.

See [NOTICE.md](NOTICE.md) for licenses.
