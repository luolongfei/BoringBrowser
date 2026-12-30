#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Preserve the matching project source and upstream pins with a candidate.
set -euo pipefail
root="$(cd "${BB_BUILD_ROOT:?}" && pwd)"
out="$root/packages/source"
mkdir -p "$out"
cp "$root/src/LICENSE" "$out/LICENSE.chromium"
cp LICENSE "$out/LICENSE.boringbrowser"
# Non-official builds use a sample credits page. Generate the shipped notices.
(
  cd "$root/src"
  export PATH="$root/depot_tools:$PATH" DEPOT_TOOLS_UPDATE=0
  python3 tools/licenses/licenses.py credits --target-os=linux "$out/THIRD_PARTY_NOTICES.html"
  test -s "$out/THIRD_PARTY_NOTICES.html"
)
cp "$root/report/args.gn" core/revisions.env "$out/"
git archive --format=zip --prefix=BoringBrowser/ -o "$out/BoringBrowser-source.zip" HEAD
{
  echo "BoringBrowser $(git rev-parse HEAD)"
  echo "Chromium $(git -C "$root/src" rev-parse HEAD)"
  echo "depot_tools $(git -C "$root/depot_tools" rev-parse HEAD)"
  echo "Build instructions: BoringBrowser/core/README.md"
  # A rollback probe leaves experiment.sha256 with object hashes.
  marker="$root/report/image-limit-applied.sha256"
  if [[ -f "$marker" ]]; then
    patch=0002-image-response-limit.patch
    cp "core/experiments/$patch" "$out/"
    (cd "$out" && sha256sum "$patch" | cmp - "$marker") >&2
    echo "ImageResponseLimit: included, disabled by default"
  else
    echo "ImageResponseLimit: not included"
  fi
} > "$out/revisions.txt"
(cd "$out" && sha256sum ./* > SHA256SUMS)
