#!/bin/sh
# Copy the front-end libraries pinned in package.json into the package.
# Run `npm ci` first, or use `make vendor`, which does both.
set -eu

cd "$(dirname "$0")/.."

SOURCE="node_modules"
TARGET="sqladmin/statics/vendor"

echo "- Copying htmx"
mkdir -p "$TARGET/htmx"
cp "$SOURCE/htmx.org/dist/htmx.min.js" "$TARGET/htmx/htmx.min.js"
cp "$SOURCE/htmx.org/LICENSE" "$TARGET/htmx/LICENSE"
