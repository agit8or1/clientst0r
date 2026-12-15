#!/usr/bin/env bash
# Download one pinned scanner binary from its official GitHub release, check it against the SHA-256 recorded
# here (not one fetched at run time), and install it into a directory on PATH.
#
#   scripts/ci/fetch_tool.sh <gitleaks|trufflehog|osv-scanner|trivy|actionlint|cosign> [install dir, default /usr/local/bin]
#
# To upgrade a tool: change its version and hash below together, taking the hash from the release's
# published checksums file after checking that file's signature/provenance where the project offers one.
set -euo pipefail

tool="${1:?usage: fetch_tool.sh <tool> [dir]}"
dest="${2:-/usr/local/bin}"

case "$tool" in
  gitleaks)
    url=https://github.com/gitleaks/gitleaks/releases/download/v8.30.1/gitleaks_8.30.1_linux_x64.tar.gz
    sha=551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb ;;
  trufflehog)
    url=https://github.com/trufflesecurity/trufflehog/releases/download/v3.100.1/trufflehog_3.100.1_linux_amd64.tar.gz
    sha=b2460688116f29ce33f1afe16d14fef3fa3db928e74ba55a6c9fed392c60ad69 ;;
  osv-scanner)
    url=https://github.com/google/osv-scanner/releases/download/v2.7.1/osv-scanner_linux_amd64
    sha=fb7dab19a8bd9bbe5c3189f09d4b7ee1820c9553a23bac202648a56efd2f6ee8 ;;
  trivy)
    url=https://github.com/aquasecurity/trivy/releases/download/v0.77.0/trivy_0.77.0_Linux-64bit.tar.gz
    sha=c9504e6ff8184b91e8e7266c84ad8538f76347f1e5488e07cb083855883cd9a6 ;;
  actionlint)
    url=https://github.com/rhysd/actionlint/releases/download/v1.7.12/actionlint_1.7.12_linux_amd64.tar.gz
    sha=8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8 ;;
  cosign)
    # Image signing (docker-image.yml, roadmap 117.56). Hash from the release's cosign_checksums.txt.
    url=https://github.com/sigstore/cosign/releases/download/v3.1.6/cosign-linux-amd64
    sha=318a99ade4156a0c4113aa983b46c0a0830fa7896a096c63121ee47b610a94c6 ;;
  *) echo "unknown tool: $tool" >&2; exit 2 ;;
esac

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
file="$work/$(basename "$url")"
curl -fsSL --retry 3 --proto '=https' --tlsv1.2 -o "$file" "$url"
echo "$sha  $file" | sha256sum -c --quiet - || { echo "::error::$tool download does not match the pinned SHA-256" >&2; exit 1; }
if [[ "$file" == *.tar.gz ]]; then
  tar -xzf "$file" -C "$work" "$tool"
  bin="$work/$tool"
else
  bin="$file"
fi
install -m 0755 "$bin" "$dest/$tool"
"$dest/$tool" --version 2>/dev/null | head -1 || "$dest/$tool" version 2>/dev/null | head -1 || true
