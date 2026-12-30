#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Preserve the matching project source and upstream pins with a candidate.
set -euo pipefail
root="$(cd "${BB_BUILD_ROOT:?}" && pwd)"
out="$root/packages/source"
# Probe reports contain object hashes even after a successful rollback.
patch=0002-image-response-limit.patch
file="$PWD/core/experiments/$patch"
marker="$root/report/image-limit-applied.sha256"
can_apply() {
  git -C "$root/src" apply --check "$@" "$file" 2>/dev/null
}
if [[ -f "$marker" && ! -L "$marker" ]] && can_apply -R && ! can_apply; then
  (cd core/experiments && sha256sum "$patch" | cmp - "$marker") >&2
  included=1
elif [[ ! -e "$marker" && ! -L "$marker" ]] && can_apply && ! can_apply -R; then
  included=0
else
  echo "Inconsistent image-limit source or marker. Check the patch before packaging." >&2
  exit 1
fi
project="$(git rev-parse --verify HEAD)"
chromium="$(git -C "$root/src" rev-parse --verify HEAD)"
depot="$(git -C "$root/depot_tools" rev-parse --verify HEAD)"
mkdir -p "$root/packages"
mkdir "$out"
if (( included )); then cp "$file" "$out/"; fi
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
git archive --format=zip --prefix=BoringBrowser/ -o "$out/BoringBrowser-source.zip" "$project"
{
  echo "BoringBrowser $project"
  echo "Chromium $chromium"
  echo "depot_tools $depot"
  echo "Build instructions: BoringBrowser/core/README.md"
  if (( included )); then
    echo "ImageResponseLimit: included, disabled by default"
  else
    echo "ImageResponseLimit: not included"
  fi
} > "$out/revisions.txt"
(cd "$out" && sha256sum ./* > SHA256SUMS)
