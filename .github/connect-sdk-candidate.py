"""Read-only release candidate verifier. Never execute or extract candidate content."""
import hashlib
import json
import re
import sys
import tarfile
from pathlib import Path, PurePosixPath

ROLES = {"clientst0r": "python", "rem0te": "typescript", "opnmgr": "php", "st0r": "typescript"}
LIMIT = 64 * 1024 * 1024
LOCK = Path(__file__).with_name("connect-sdk-lock.json")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def version(value):
    require(isinstance(value, str) and re.fullmatch(r"(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})", value), "invalid stable version")
    return tuple(map(int, value.split(".")))


def read_json(path):
    def pairs(items):
        out = {}
        for k, v in items:
            require(k not in out, "duplicate JSON key")
            out[k] = v
        return out
    return json.loads(path.read_text(), object_pairs_hook=pairs)


def acceptable(lock, tag, remote_floor=None, revoked=()):
    require(isinstance(tag, str) and tag.startswith("v"), "invalid tag")
    v = version(tag[1:])
    require(v >= version(lock["minimum_version"]), "below local security floor")
    installed = lock["installed_version"]
    if installed is not None:
        require(v >= version(installed), "downgrade refused")
        require(installed not in revoked, "installed SDK revoked: halt and remediate")
    if remote_floor is not None:
        require(v >= version(remote_floor), "below upstream security floor")
    require(tag[1:] not in lock["denied_versions"] and tag[1:] not in revoked, "release denied/revoked")
    return v


def select(lock, release):
    require(release.get("draft") is False and release.get("prerelease") is False and release.get("immutable") is True,
            "release must be stable, published and immutable")
    role = lock["role"]
    require(role in ROLES, "invalid host role")
    tag = release["tag_name"]
    acceptable(lock, tag)
    for name in ("sdk-release.json", f"{role}-kit.tar.gz"):
        assets = [a for a in release["assets"] if a["name"] == name]
        require(len(assets) == 1 and assets[0]["state"] == "uploaded" and 0 < assets[0]["size"] <= LIMIT,
                "required release asset missing, duplicated or too large")
    return tag


def manifest(lock, doc, tag):
    require(doc["schema"] == "agit8or-connect/sdk-release/1" and doc["tag"] == tag, "manifest/tag mismatch")
    require(re.fullmatch(r"[0-9a-f]{40}", doc["source_commit"]), "invalid source SHA")
    require(isinstance(doc["revoked_versions"], list), "invalid revocation list")
    for v in doc["revoked_versions"]:
        version(v)
    acceptable(lock, tag, doc["minimum_version"], doc["revoked_versions"])
    if lock["installed_version"] == tag[1:]:
        require(lock["installed_source_commit"] == doc["source_commit"], "same version has changed source")
    entry = doc["kits"][lock["role"]]
    require(entry["asset"] == f'{lock["role"]}-kit.tar.gz' and entry["sdk"] == ROLES[lock["role"]], "kit role mismatch")
    require(re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]), "invalid SHA-256")
    require(type(entry["bytes"]) is int and 0 < entry["bytes"] <= LIMIT, "invalid kit size")
    return entry


def read_archive_members(path, role):
    files, seen, total = {}, set(), 0
    with tarfile.open(path, "r:gz") as archive:
        for item in archive:
            require(len(seen) < 3000, "too many archive members")
            name = PurePosixPath(item.name)
            require(not name.is_absolute() and ".." not in name.parts and name.parts and name.parts[0] == role,
                    "unsafe archive path")
            require(item.name not in seen, "duplicate archive path")
            seen.add(item.name)
            require(item.isdir() or item.isfile(), "non-regular archive member")
            if item.isdir():
                continue
            require(len(name.parts) > 1 and item.size >= 0, "invalid archive member")
            total += item.size
            require(total <= LIMIT, "uncompressed kit too large")
            data = archive.extractfile(item).read()
            rel = str(PurePosixPath(*name.parts[1:]))
            require(rel not in files, "duplicate normalized file")
            files[rel] = data
    return files


def verify_member_contents(files, role):
    expected = json.loads(files.pop("SHA256SUMS.json"))
    require(set(files) == set(expected), "kit inventory mismatch")
    require(all(hashlib.sha256(v).hexdigest() == expected[k] for k, v in files.items()), "kit member digest mismatch")
    host = json.loads(files["host.json"])
    require(host["app"] == role and host["hub"] == "clientst0r" and host["enabled"] is False and
            host["grants"] == [] and host["connections"] == [], "kit has unsafe activation settings")
    for docname in ("AGENTS.md", "docs/SECURE_SDK_UPDATES.md", "docs/CLAUDE_INTEGRATION_GUIDE.md"):
        require(docname in files, "missing reviewed instruction document")


def verify_kit(lock, doc, tag, directory):
    entry = manifest(lock, doc, tag)
    path = directory / entry["asset"]
    require(path.stat().st_size == entry["bytes"], "kit size mismatch")
    require(hashlib.sha256(path.read_bytes()).hexdigest() == entry["sha256"], "kit digest mismatch")
    role = lock["role"]
    files = read_archive_members(path, role)
    verify_member_contents(files, role)
    # Deliberately retain only the inert archive. Do not extract or execute its files.
    (directory / "candidate.json").write_text(json.dumps({"role": role, "version": tag[1:],
        "source_commit": doc["source_commit"], "sha256": entry["sha256"], "status": "review_required"}, indent=2) + "\n")


def self_test():
    lock = {"role": "st0r", "minimum_version": "1.3.0", "installed_version": "1.3.1",
            "installed_source_commit": "a"*40, "denied_versions": ["1.3.2"]}
    assert acceptable(lock, "v1.4.0") == (1, 4, 0)
    for tag in ("v1.3.0", "v1.3.2", "v2.0.0-rc.1", "v1.4.0\n"):
        try:
            acceptable(lock, tag)
        except ValueError:
            pass
        else:
            raise AssertionError("unsafe version was accepted")
    try:
        acceptable(lock, "v1.4.0", revoked=["1.4.0"])
    except ValueError:
        pass
    else:
        raise AssertionError("revoked version accepted")
    try:
        select(lock, {"draft": False, "prerelease": False, "immutable": False})
    except ValueError:
        pass
    else:
        raise AssertionError("mutable release accepted")


if __name__ == "__main__":
    command = sys.argv[1]
    if command == "self-test":
        self_test()
        sys.exit(0)
    lock = read_json(LOCK)
    directory = Path(sys.argv[2])
    if command == "select":
        print(select(lock, read_json(directory / "release.json")))
    elif command == "manifest":
        doc = read_json(directory / "sdk-release.json")
        manifest(lock, doc, sys.argv[3])
        print(doc["source_commit"])
    elif command == "verify":
        verify_kit(lock, read_json(directory / "sdk-release.json"), sys.argv[3], directory)
    else:
        raise ValueError("unknown command")
