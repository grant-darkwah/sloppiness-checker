#!/usr/bin/env bash
# Install a released version of the skill for Claude Code, separate from the working copy.
# Each version has its own folder, so the one in use isn't touched until the new one works.
# Usage: tools/install.sh v0.4.2
set -euo pipefail

version="${1:?Give the version to install, for example: tools/install.sh v0.4.2}"
source="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
versions="${DATA_HYGIENE_HOME:-$HOME/.local/share/data-hygiene-versions}"
copy="$versions/$version"
link="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/data-hygiene"

if ! git -C "$source" rev-parse -q --verify "refs/tags/$version" >/dev/null; then
  echo "There is no released version called $version. Released: $(git -C "$source" tag | tr '\n' ' ')" >&2
  exit 2
fi
if [[ -e "$link" && ! -L "$link" ]]; then
  echo "$link is a real folder, not a link, so it was left alone. Move it away first." >&2
  exit 2
fi

works() {
  [[ "$("$copy/skills/data-hygiene/scripts/hygiene" --version 2>/dev/null)" == "${version#v}" ]] &&
    "$copy/.venv/bin/python" -c "import sqlglot, yaml" 2>/dev/null
}

if [[ ! -e "$copy" ]]; then
  mkdir -p "$versions"
  git -c advice.detachedHead=false clone -q --branch "$version" --depth 1 "file://$source" "$copy"
  python3 -m venv "$copy/.venv"
  "$copy/.venv/bin/pip" install -q --disable-pip-version-check -r "$copy/requirements.txt"
fi
if ! works; then
  echo "The copy in $copy doesn't work, so nothing was switched. Remove that folder and try again." >&2
  exit 1
fi

mkdir -p "$(dirname "$link")"
ln -sfn "$copy/skills/data-hygiene" "$link"
echo "Claude Code now uses data-hygiene ${version#v}, from $copy"
