#!/bin/bash
# Build the two PDF read-aloud helpers (Apple silicon only). Plays no sound.
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")"
out="$PWD/target"
mkdir -p "$out/bundle"
python3 fetch_models.py "$out/models"
CHIBI_ASSET_DIR="$out/models" CARGO_TARGET_DIR="$out/rust" cargo build --release --locked \
  --manifest-path chibi-runtime/Cargo.toml --target aarch64-apple-darwin -p orrery-chibi-native
{
  cat ChibiEngine.swift
  printf 'private let embeddedFrontend = "%s"\n' "$(base64 < chibi-frontend.js | tr -d '\n')"
  cat ChibiSpeak.swift
} > "$out/ChibiSpeak.swift"
xcrun swiftc -O -parse-as-library -module-name ChibiSpeak -target arm64-apple-macos13.0 \
  -import-objc-header chibi-runtime/crates/orrery-native/include/orrery_chibi_native.h \
  "$out/ChibiSpeak.swift" "$out/rust/aarch64-apple-darwin/release/liborrery_chibi_native.a" \
  -o "$out/bundle/orrery-chibi-speak"
xcrun swiftc -O -target arm64-apple-macos13.0 ../src-tauri/helpers/pdf-page-reader.swift \
  -o "$out/bundle/orrery-pdf-page-reader"
codesign --force --sign - "$out/bundle/orrery-chibi-speak" "$out/bundle/orrery-pdf-page-reader"
python3 check_cli.py "$out/bundle/orrery-chibi-speak"
