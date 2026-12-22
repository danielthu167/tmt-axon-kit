#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RELEASE_DIR="${ROOT_DIR}/release"

# Override from the environment when needed:
#   RELEASE_NAME=axon RELEASE_VERSION=1.0.0 ./scripts/build-release.sh
#   RELEASE_PASSWORD=my-own-pass ./scripts/build-release.sh
RELEASE_NAME="${RELEASE_NAME:-tmt-plugins-official}"
RELEASE_VERSION="${RELEASE_VERSION:-$(
  python3 - "${ROOT_DIR}/.claude-plugin/marketplace.json" <<'PY'
import json
import pathlib
import sys

manifest = pathlib.Path(sys.argv[1])
version = json.loads(manifest.read_text(encoding="utf-8")).get("version")
if not version:
    print("Missing version in marketplace.json", file=sys.stderr)
    sys.exit(1)
print(version)
PY
)}"

# The archive is a password protected .7z with an encrypted header (-mhe=on), so
# opening it prompts for the password immediately and the file listing stays
# hidden until it is entered. Plain .zip cannot do this: it encrypts entry
# contents but leaves the central directory readable, which is why Explorer can
# show the tree of a password protected ZIP without asking for anything.
#
# The password is printed at the end of the build on purpose.
RELEASE_PASSWORD="${RELEASE_PASSWORD:-$(
  python3 - <<'PY'
import secrets
import string

alphabet = string.ascii_letters + string.digits
print("".join(secrets.choice(alphabet) for _ in range(8)))
PY
)}"

# Local build time, so repeated builds of the same version never overwrite
# each other.
BUILD_TIMESTAMP="$(date +%y%m%d%H%M%S)"

ARCHIVE_NAME="${RELEASE_NAME}-${RELEASE_VERSION}-${BUILD_TIMESTAMP}.7z"
ARCHIVE_PATH="${RELEASE_DIR}/${ARCHIVE_NAME}"
CHECKSUM_PATH="${ARCHIVE_PATH}.sha256"
STAGING_DIR="$(mktemp -d "${TMPDIR:-/tmp}/axon-release.XXXXXX")"
PACKAGE_ROOT="${STAGING_DIR}/${RELEASE_NAME}"

# Public marketplace files required after extracting the archive.
INCLUDE_FILES=(
  ".claude-plugin/marketplace.json"
  ".agents/plugins/marketplace.json"
  "README.md"
  "LICENSE"
  "NOTICE"
  "THIRD_PARTY_NOTICES.md"
  "AGENTS.md"
  "CLAUDE.md"
  ".gitattributes"
  "CONTRIBUTING.md"
)

# User documentation and AXON runtime. Tests and repository-development data are
# deliberately absent because this is an allowlist, not a copy-then-exclude flow.
INCLUDE_DIRS=(
  "docs"
  "plugins/axon/.claude-plugin"
  "plugins/axon/.codex-plugin"
  "plugins/axon/.copilot-plugin"
  "plugins/axon/agents"
  "plugins/axon/commands"
  "plugins/axon/hooks"
  "plugins/axon/platforms"
  "plugins/axon/scripts"
  "plugins/axon/skills"
)

# Runtime package files that live directly under the plugin root.
PLUGIN_ROOT_FILES=(
  "plugins/axon/LICENSE"
  "plugins/axon/THIRD_PARTY_NOTICES.md"
)

cleanup() {
  rm -rf "${STAGING_DIR}"
}
trap cleanup EXIT

copy_path() {
  local relative_path="$1"
  local source_path="${ROOT_DIR}/${relative_path}"
  local target_path="${PACKAGE_ROOT}/${relative_path}"

  if [[ ! -e "${source_path}" ]]; then
    echo "Missing release input: ${relative_path}" >&2
    exit 1
  fi

  mkdir -p "$(dirname "${target_path}")"
  cp -R "${source_path}" "${target_path}"
}

mkdir -p "${PACKAGE_ROOT}" "${RELEASE_DIR}"

for path in "${INCLUDE_FILES[@]}" "${PLUGIN_ROOT_FILES[@]}" "${INCLUDE_DIRS[@]}"; do
  copy_path "${path}"
done

# Remove generated local artifacts that may exist inside allowlisted directories.
find "${PACKAGE_ROOT}" -type d \
  \( -name "__pycache__" -o -name ".pytest_cache" -o -name ".mypy_cache" -o -name ".ruff_cache" \) \
  -prune -exec rm -rf {} +
find "${PACKAGE_ROOT}" -type f \
  \( -name "*.pyc" -o -name "*.pyo" -o -name ".DS_Store" \) \
  -delete

SEVENZIP=""
for candidate in 7zz 7z 7za; do
  if command -v "${candidate}" >/dev/null 2>&1; then
    SEVENZIP="${candidate}"
    break
  fi
done

if [[ -z "${SEVENZIP}" ]]; then
  echo "Missing required command: 7zz (install with: brew install sevenzip)" >&2
  exit 1
fi

rm -f "${ARCHIVE_PATH}" "${CHECKSUM_PATH}"
(
  cd "${STAGING_DIR}"
  "${SEVENZIP}" a -t7z -mhe=on -p"${RELEASE_PASSWORD}" -bso0 -bsp0 \
    "${ARCHIVE_PATH}" "${RELEASE_NAME}"
)

if command -v shasum >/dev/null 2>&1; then
  (cd "${RELEASE_DIR}" && shasum -a 256 "${ARCHIVE_NAME}" > "${ARCHIVE_NAME}.sha256")
else
  (cd "${RELEASE_DIR}" && sha256sum "${ARCHIVE_NAME}" > "${ARCHIVE_NAME}.sha256")
fi

echo "Created ${ARCHIVE_PATH}"
echo "Checksum ${CHECKSUM_PATH}"
echo "Password ${RELEASE_PASSWORD}"
echo "Extract with: 7z x -p${RELEASE_PASSWORD} ${ARCHIVE_NAME}"
echo "Included:"
printf '  %s\n' "${INCLUDE_FILES[@]}" "${PLUGIN_ROOT_FILES[@]}" "${INCLUDE_DIRS[@]}"
