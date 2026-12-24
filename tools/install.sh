#!/usr/bin/env bash
# Install a released version of the skill for Claude Code, separate from the working copy.
# Usage: tools/install.sh v0.4.1
set -euo pipefail

version="${1:?Give the version to install, for example: tools/install.sh v0.4.1}"
source="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
copy="${DATA_HYGIENE_HOME:-$HOME/.local/share/data-hygiene}"
link="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/data-hygiene"

if ! git -C "$source" rev-parse -q --verify "refs/tags/$version" >/dev/null; then
  echo "There is no released version called $version. Released: $(git -C "$source" tag | tr '\n' ' ')" >&2
  exit 2
fi
if [[ -e "$link" && ! -L "$link" ]]; then
  echo "$link is a real folder, not a link, so it was left alone. Move it away first." >&2
  exit 2
fi
if [[ -e "$copy" && ! -d "$copy/.git" ]]; then
  echo "$copy already holds something else, so it was left alone." >&2
  exit 2
fi

[[ -d "$copy" ]] || git clone -q --no-checkout "$source" "$copy"
git -C "$copy" fetch -q "$source" "refs/tags/$version:refs/tags/$version"
git -C "$copy" checkout -q --detach "$version"
[[ -x "$copy/.venv/bin/python" ]] || python3 -m venv "$copy/.venv"
"$copy/.venv/bin/pip" install -q --disable-pip-version-check -r "$copy/requirements.txt"

# Link to the new copy only once it's known to work.
"$copy/skills/data-hygiene/scripts/hygiene" explain GOV-01 >/dev/null
mkdir -p "$(dirname "$link")"
ln -sfn "$copy/skills/data-hygiene" "$link"
echo "Claude Code now uses data-hygiene $("$link/scripts/hygiene" --version), from $copy"
