#!/bin/bash
# Run the project's justfile without installing just: `./just app`, `./just run`, `./just --list`.
# On first use this downloads the just release CI uses, checks it against the SHA-256 below, and keeps
# it in .tools/ (ignored by Git). Later runs work offline. An installed `just` works the same way.
# Supports Linux (including WSL) and macOS, on Intel and ARM. Needs curl and tar.
set -eo pipefail

JUST_VERSION="1.59.0"
# CDPATH is cleared so `cd` neither prints nor jumps to a folder from the CDPATH search list.
ROOT="$(CDPATH='' cd -- "$(dirname "$0")" && pwd)"

# Checksums from the release's SHA256SUMS, matching GitHub's recorded asset digests.
case "$(uname -s)-$(uname -m)" in
    Linux-x86_64)
        TARGET=x86_64-unknown-linux-musl
        SHA256=409044617b6f06517c1035e55ca38c8c856ff8b650e41bc2aa1ef82d5903a23e ;;
    Linux-aarch64 | Linux-arm64)
        TARGET=aarch64-unknown-linux-musl
        SHA256=23871b1702bfd550fb5f901778fd4290ecf2ee034a45a889fbe96d89b188086d ;;
    Darwin-x86_64)
        TARGET=x86_64-apple-darwin
        SHA256=036ead9df9bc31dbae9934ae3b4236ed124d0bafcffd33439460ae084d5c9cb7 ;;
    Darwin-arm64)
        TARGET=aarch64-apple-darwin
        SHA256=6574cea774ed4cae12e24b6aa11857de33e80dab4667cf628fd5840df96a2a9d ;;
    *)
        echo "./just has no pinned build for $(uname -s) $(uname -m). On Windows, run it in a WSL terminal;" >&2
        echo "otherwise install just $JUST_VERSION: https://just.systems/man/en/packages.html" >&2
        exit 1 ;;
esac
# Per platform, so a clone shared with a container or another machine never runs the wrong build.
BIN="$ROOT/.tools/just-$JUST_VERSION-$TARGET/just"

if [ ! -x "$BIN" ]; then
    echo "Downloading just $JUST_VERSION for $TARGET into .tools/ (first run only)..." >&2
    mkdir -p "$ROOT/.tools"
    TMP="$(mktemp -d "$ROOT/.tools/download.XXXXXX")"
    trap 'rm -rf "$TMP"' EXIT
    URL="https://github.com/casey/just/releases/download/$JUST_VERSION/just-$JUST_VERSION-$TARGET.tar.gz"
    curl --proto '=https' --tlsv1.2 -fsSL --retry 3 --connect-timeout 20 --max-time 300 "$URL" -o "$TMP/just.tar.gz"
    # Hashed from stdin, so an unusual path cannot change the output format.
    if command -v sha256sum >/dev/null 2>&1; then
        ACTUAL="$(sha256sum < "$TMP/just.tar.gz" | cut -d ' ' -f 1)"
    else
        ACTUAL="$(shasum -a 256 < "$TMP/just.tar.gz" | cut -d ' ' -f 1)"  # macOS
    fi
    if [ "$ACTUAL" != "$SHA256" ]; then
        echo "Checksum mismatch for $URL (expected $SHA256, got $ACTUAL); not using it." >&2
        exit 1
    fi
    tar -xzf "$TMP/just.tar.gz" -C "$TMP" just
    mkdir -p "$(dirname "$BIN")"
    mv "$TMP/just" "$BIN"  # same folder tree, so the binary appears in one step
    rm -rf "$TMP"          # now, since exec below skips the EXIT trap
    trap - EXIT
fi

exec "$BIN" "$@"
