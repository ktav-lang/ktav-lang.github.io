"""Stage the runtime-sdk originals referenced by the candidate provenance profile.

The candidate stage copies provenance/tree-sitter-runtime-sdk.json, but the
71 vendored originals the profile lists under
vendor/tree-sitter/runtime-sdk/ (Emscripten/musl/compiler-rt licenses,
AUTHORS/COPYRIGHT, generated sysroot headers and inventory sources) must also
be staged byte-for-byte, or the candidate profile would point at absent
paths. This script copies exactly the profile-listed originals from the
verified source tree into the stage and re-checks every copied byte against
the profile identity. It refuses symlinks anywhere on either side and fails
closed on any mismatch, missing file or unsafe member path. It does not
verify the aggregate notice; run ci/check-tree-sitter-runtime-notices.py
STAGE after the candidate notice has been generated for that.

usage: stage-runtime-sdk-materials.py ROOT STAGE
"""

import hashlib
import importlib.util
import json
import sys
from pathlib import Path, PurePosixPath

_BASE = Path(__file__).resolve().parent


def _checker():
    spec = importlib.util.spec_from_file_location(
        "check_tree_sitter_runtime_notices", _BASE / "check-tree-sitter-runtime-notices.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def safe_path(root, name):
    pure = PurePosixPath(name)
    if pure.is_absolute() or ".." in pure.parts or "\\" in name:
        raise SystemExit(f"Unsafe runtime-sdk material path: {name!r}")
    path = root
    for part in pure.parts:
        path /= part
        if path.is_symlink():
            raise SystemExit(f"Runtime-sdk path is a symlink: {name!r}")
    return path


def main(argv):
    if len(argv) != 3:
        raise SystemExit("usage: stage-runtime-sdk-materials.py ROOT STAGE")
    root, stage = Path(argv[1]), Path(argv[2])
    checker = _checker()
    checker.verify(root)  # fail closed unless the source tree matches the pinned profile
    profile_rel = checker.PROFILE
    materials = json.loads(safe_path(root, profile_rel).read_bytes())["materials"]
    staged = 0
    for name in [profile_rel, *(item["path"] for item in materials)]:
        source = safe_path(root, name)
        if not source.is_file():
            raise SystemExit(f"Runtime-sdk material is missing: {name!r}")
        raw = source.read_bytes()
        destination = safe_path(stage, name)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(raw)
        copied = destination.read_bytes()
        if copied != raw:
            raise SystemExit(f"Runtime-sdk material changed during staging: {name!r}")
        item = next((m for m in materials if m["path"] == name), None)
        if item is not None:
            if len(copied) != item["bytes"] or hashlib.sha256(copied).hexdigest() != item["sha256"]:
                raise SystemExit(f"Staged material differs from profile identity: {name!r}")
        staged += 1
    print(json.dumps({"staged_paths": staged, "materials": len(materials)}, sort_keys=True))


if __name__ == "__main__":
    main(sys.argv)
