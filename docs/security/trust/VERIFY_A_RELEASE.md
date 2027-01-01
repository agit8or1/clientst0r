# Verify a release

Check what you install before you install it. Replace `3.17.937` with your version.

| What you use | Command | What it proves |
|---|---|---|
| Source from git | `git -c gpg.ssh.allowedSignersFile=deploy/root-helper/allowed_signers verify-tag v3.17.937` | The maintainer's key signed this version |
| Container image | `scripts/verify_image_signature.sh ghcr.io/agit8or1/clientst0r:3.17.937` | This repository's image workflow published it. The script prints the digest to pin |
| Files on a release page | `sha256sum -c SHA256SUMS`, then `gh attestation verify FILE -R agit8or1/clientst0r --signer-workflow agit8or1/clientst0r/.github/workflows/release-evidence.yml` | The files are complete, and this repository's workflow built them |
| In-app update | Nothing to do | The root helper refuses a release tag without a valid signature |

**Get the key from a place you already trust.** The first command uses the key file inside the copy you are checking.
For a first install, compare that file with the one on GitHub, or with one from an install you already have.

## What is missing

- **Release files before v3.17.932:** most earlier releases have none. A workflow adds them after publication, and
  v3.17.932 is the first release with the full set. The files can appear up to about an hour after the release.
- **Image reports named after the commit:** these are extra copies from the image workflow and are not in `SHA256SUMS`.
- **Browser extension:** it is not signed for browsers and not in a browser store. Releases since v3.17.932 have a ZIP
  with a checksum. The ZIP the app itself offers is built on request and has a different checksum.
- **Mobile app:** it is built outside this repository. No component list or build provenance is published.
- **Container image:** only linux/amd64.

## Rebuild the source archive yourself

```bash
git clone https://github.com/agit8or1/clientst0r && cd clientst0r
python3 scripts/security/release_files.py build v3.17.937 3.17.937 /tmp/check
sha256sum /tmp/check/*
```

The same commit gives the same bytes with the same zlib version. Compare the result with `SHA256SUMS` on the release.

## If a check fails

Don't install it. Keep the file, and [report it privately](https://github.com/agit8or1/clientst0r/security/advisories/new).
