#!/usr/bin/env bash
# Verify the cosign signature of a published Clientst0r container image before running it (roadmap 117.56).
#
#   scripts/verify_image_signature.sh [image]      default: ${CLIENTST0R_IMAGE:-ghcr.io/agit8or1/clientst0r:latest}
#
# The image workflow (.github/workflows/docker-image.yml) signs every image it publishes with Sigstore keyless
# signing: the signature's certificate names the workflow file and the ref it ran on, issued for GitHub Actions'
# OIDC token. This accepts only a signature made by that workflow in this repository on `main` or a `v*` tag, and
# prints the verified digest; pin it (CLIENTST0R_IMAGE=<repository>@sha256:...) so `docker compose up` runs exactly
# the image that was verified. Needs cosign (https://docs.sigstore.dev/cosign/system_config/installation/) and
# network access to the registry and Sigstore's public transparency log.
#
# Exit status: 0 verified, 1 not verified, 2 usage or missing cosign.
set -euo pipefail

image="${1:-${CLIENTST0R_IMAGE:-ghcr.io/agit8or1/clientst0r:latest}}"
repo="${CLIENTST0R_SIGNING_REPO:-agit8or1/clientst0r}"

command -v cosign >/dev/null 2>&1 || { echo "cosign is not installed" >&2; exit 2; }

# shellcheck disable=SC2016  # $ and ( are regex characters to escape, not an expansion
repo_re="$(printf '%s' "$repo" | sed 's/[.[\*^$()+?{|]/\\&/g')"
identity="^https://github\.com/${repo_re}/\.github/workflows/docker-image\.yml@refs/(heads/main|tags/v[0-9]+\.[0-9]+\.[0-9]+)$"

if ! out="$(cosign verify \
        --certificate-identity-regexp "$identity" \
        --certificate-oidc-issuer https://token.actions.githubusercontent.com \
        --output json "$image" 2>/dev/null)"; then
    echo "NOT VERIFIED: $image has no valid signature from $repo's image workflow on main or a release tag" >&2
    exit 1
fi
digest="$(printf '%s' "$out" | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["critical"]["image"]["docker-manifest-digest"])')"
echo "verified: $image"
echo "digest:   $digest"
name="${image%@*}"
last="${name##*/}"
[[ "$last" == *:* ]] && name="${name%:*}"
echo "pin it:   CLIENTST0R_IMAGE=$name@$digest"
