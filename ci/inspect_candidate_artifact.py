"""Verify the accepted JS candidate artifact without executing anything.

The accepted artifact `native-npm-release-packages` contains nine npm
`.tgz` packages and a `native-npm-release-manifest.json`. The manifest
is parsed as JSON (fail-closed) and verified to reference every npm
tarball member. No file under the extracted artifact is ever imported
or executed; everything is read as bytes/data only.

The workflow downloads the artifact zip into a freshly created empty
directory; this script only reads that archive in place. It hashes every zip
top-level package manifest as data, selects exactly the main package
tarball by the expected name/version from the pinned candidate source
build, and extracts only that tarball's legal files, package manifest
and `ktav_bg.wasm` members. Nothing extracted is ever executed or
imported here; the archive is used as comparison data only.

Archive handling is bounded and fail-closed: member types, sizes and
path safety are prechecked before any extraction.
"""

import hashlib
import io
import json
import sys
import tarfile
import zipfile
from os.path import basename
from pathlib import Path, PurePosixPath

MAX_ZIP_MEMBERS = 1000
MAX_ZIP_MEMBER_BYTES = 256 << 20
MAX_ZIP_TOTAL_BYTES = 1 << 30
MAX_TAR_MEMBERS = 20000
MAX_TAR_MEMBER_BYTES = 256 << 20

EXPECTED_TARBALL_COUNT = 9
MANIFEST_MEMBER_SUFFIX = "native-npm-release-manifest.json"


# Manifest JSON string values that are recognized as file-name/reference
# fields; a tarball member name may legitimately appear in more than one of
# these fields. Appearance in any other (non-recognized) string field is
# allowed only exactly once per tarball member.
REF_FIELD_SUFFIXES = (
    "file", "files", "filename", "filenames", "name", "tarball", "tarballs",
    "path", "ref", "reference", "source", "artifact", "member", "url",
    "location", "entry",
)


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def identities(raw):
    """Exact byte identity of an original: size, SHA-256 and Git blob SHA-1."""
    blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
    return {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(), "git_blob": blob}


def is_legal_file(name):
    return basename(name).upper().startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE"))


def safe_member_path(name):
    """Reject absolute paths, drive letters, backslashes and traversal."""
    if not name or name.startswith("/") or "\\" in name or ":" in name.split("/", 1)[0]:
        raise SystemExit(f"Unsafe archive member path: {name!r}")
    pure = PurePosixPath(name)
    if pure.is_absolute() or ".." in pure.parts:
        raise SystemExit(f"Unsafe archive member path: {name!r}")
    return pure


def require_empty_dir(path, label):
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    if any(path.iterdir()):
        raise SystemExit(f"{label} directory must be freshly created and empty")
    return path


def extract_zip_member(archive, name, dest_root, total_left):
    pure = safe_member_path(name)
    info = archive.getinfo(name)
    if info.is_dir():
        raise SystemExit(f"Expected a regular file member, got directory: {name!r}")
    if info.file_size > MAX_ZIP_MEMBER_BYTES:
        raise SystemExit(f"Archive member too large: {name!r}")
    if info.file_size > total_left[0]:
        raise SystemExit(f"Archive members exceed total size bound: {name!r}")
    total_left[0] -= info.file_size
    dest = dest_root / pure
    # dest_root is freshly created and empty, so no pre-existing symlinks can
    # redirect these writes; keep the destination provably inside it anyway.
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_symlink() or dest.exists() or not dest.resolve().is_relative_to(dest_root.resolve()):
        raise SystemExit(f"Unsafe extraction destination: {name!r}")
    with archive.open(name) as src, open(dest, "wb") as out:
        remaining = info.file_size
        while True:
            chunk = src.read(1 << 20)
            if not chunk:
                break
            remaining -= len(chunk)
            if remaining < 0:
                raise SystemExit(f"Archive member larger than declared size: {name!r}")
            out.write(chunk)
    if remaining != 0:
        raise SystemExit(f"Archive member shorter than declared size: {name!r}")
    return dest


def write_tar_member_bytes(tar, name, dest_root, total_left):
    """Read one prechecked regular member verbatim and write it at its exact
    archive path beneath the fresh empty dest_root. No tar extraction, no
    links, no code execution; bytes come only from tar.extractfile."""
    pure = safe_member_path(name)
    member = tar.getmember(name)
    if not member.isreg():
        raise SystemExit(f"Expected a regular file member, got: {name!r}")
    if member.size > MAX_TAR_MEMBER_BYTES or member.size > total_left[0]:
        raise SystemExit(f"Tar member exceeds size bound: {name!r}")
    dest = dest_root / pure
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_symlink() or dest.exists() or not dest.resolve().is_relative_to(dest_root.resolve()):
        raise SystemExit(f"Unsafe extraction destination: {name!r}")
    raw = tar.extractfile(member).read()
    if len(raw) != member.size:
        raise SystemExit(f"Tar member bytes differ from declared size: {name!r}")
    total_left[0] -= len(raw)
    dest.write_bytes(raw)
    return raw


def collect_json_strings(value, path=()):
    """Yield (field_path, string) for every string in a JSON value."""
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from collect_json_strings(item, path + (str(key),))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from collect_json_strings(item, path + (str(index),))
    elif value is None or isinstance(value, (bool, int, float)):
        return
    else:
        raise SystemExit(f"Native manifest contains a non-JSON value at {path!r}")


def verify_manifest_references(manifest, tarballs):
    """Shape-tolerant but exact reference check: every occurrence of a
    tarball member name inside the parsed manifest must sit in a
    recognized file-name/ref field whose value ends exactly with the
    member name (the value is a file name/path, not prose); at least one
    such occurrence is required per tarball. Fail closed on zero
    references, on any occurrence in an unrecognized field, and on any
    occurrence embedded as a substring of a longer unrecognized value."""
    strings = list(collect_json_strings(manifest))
    references = {}
    for name in tarballs:
        fields = []
        unrecognized = []
        for path, value in strings:
            if name in value:
                producer_archive = len(path) == 3 and path[0] == "packages" and path[1].isdigit() and path[2] == "archive"
                if (producer_archive and value == name) or (_recognized(path) and value.endswith(name)):
                    fields.append("/".join(path))
                else:
                    unrecognized.append("/".join(path))
        if not fields or unrecognized:
            references[name] = {
                "count": len(fields),
                "ref_fields": sorted(set(fields)),
                "unrecognized": sorted(set(unrecognized)),
            }
            continue
        references[name] = {"count": len(fields), "ref_fields": sorted(set(fields))}
    bad = {
        name: info
        for name, info in references.items()
        if info["count"] == 0 or info.get("unrecognized")
    }
    if bad:
        raise SystemExit(f"Native manifest tarball references are not exact/recognized: {bad}")
    return references


def _recognized(path):
    """A field path is recognized when the nearest dict key (ignoring list
    indices) is a recognized file-name/ref field name."""
    keys = [part for part in path if not part.isdigit()]
    return bool(keys) and keys[-1].lower().endswith(REF_FIELD_SUFFIXES)


def read_tar_member_bytes(tar, name):
    """Read one prechecked regular member verbatim as data only."""
    member = tar.getmember(name)
    if not member.isreg():
        raise SystemExit(f"Expected a regular file member, got: {name!r}")
    if member.size > MAX_TAR_MEMBER_BYTES:
        raise SystemExit(f"Tar member too large: {name!r}")
    raw = tar.extractfile(member).read()
    if len(raw) != member.size:
        raise SystemExit(f"Tar member bytes differ from declared size: {name!r}")
    return raw


def precheck_tar(tar):
    members = tar.getmembers()
    if len(members) > MAX_TAR_MEMBERS:
        raise SystemExit(f"Tarball has too many members: {len(members)}")
    total = 0
    for member in members:
        safe_member_path(member.name)
        if member.isdir():
            # Ordinary npm tarballs carry directory entries. Accept only safe,
            # zero-size directory entries; everything else non-regular
            # (symlinks, hardlinks, devices, FIFOs, nonzero dirs) fails closed.
            if member.size != 0:
                raise SystemExit(f"Tarball contains a nonzero-size directory member: {member.name!r}")
            continue
        if not member.isreg():
            raise SystemExit(f"Tarball contains a non-regular, non-directory member: {member.name!r}")
        if member.size > MAX_TAR_MEMBER_BYTES:
            raise SystemExit(f"Tar member too large: {member.name!r}")
        total += member.size
        if total > MAX_ZIP_TOTAL_BYTES:
            raise SystemExit("Tarball members exceed total size bound")
    return members


def select_wasm_members(members):
    """Identify the web and bundler ktav_bg.wasm members produced by the
    pinned build recipe (scripts/build-wasm.mjs emits dist/wasm/web and
    dist/wasm/bundler entries with --out-name ktav). Fail closed on any
    other count or layout rather than guessing."""
    web = [m.name for m in members if m.isreg() and m.name.endswith("web/ktav_bg.wasm")]
    bundler = [m.name for m in members if m.isreg() and m.name.endswith("bundler/ktav_bg.wasm")]
    other = [
        m.name
        for m in members
        if m.isreg()
        and m.name.endswith(".wasm")
        and m.name not in web
        and m.name not in bundler
    ]
    if len(web) != 1:
        raise SystemExit(f"Expected exactly one web/ktav_bg.wasm in the main tarball, found: {web}")
    if len(bundler) != 1:
        raise SystemExit(f"Expected exactly one bundler/ktav_bg.wasm in the main tarball, found: {bundler}")
    if other:
        raise SystemExit(f"Main tarball contains unexpected .wasm members: {other}")
    return {"web": web[0], "bundler": bundler[0]}


def inspect(
    zip_path,
    tarball_dir,
    inputs,
    expected_package,
    manifest_path=None,
    source_identity=None,
):
    zip_path = Path(zip_path)
    tarball_dir = require_empty_dir(tarball_dir, "Tarball extraction")

    expected_name = expected_package.get("name")
    expected_version = expected_package.get("version")
    if not expected_name or not expected_version:
        raise SystemExit("Expected package identity (name, version) is required from the pinned source build")

    total_left = [MAX_ZIP_TOTAL_BYTES]
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise SystemExit("Duplicate ZIP member name in candidate artifact")
        if len(names) > MAX_ZIP_MEMBERS:
            raise SystemExit(f"Artifact zip has too many members: {len(names)}")
        zip_members = {}
        total = 0
        for name in names:
            safe_member_path(name)
            size = archive.getinfo(name).file_size
            if size > MAX_ZIP_MEMBER_BYTES:
                raise SystemExit(f"Archive member too large: {name!r}")
            total += size
            zip_members[name] = size
        if total > MAX_ZIP_TOTAL_BYTES:
            raise SystemExit("Artifact zip exceeds total size bound")

        tarballs = [name for name in names if name.endswith((".tgz", ".tar.gz"))]
        if len(tarballs) != EXPECTED_TARBALL_COUNT:
            raise SystemExit(
                f"Expected exactly {EXPECTED_TARBALL_COUNT} npm tarballs in the artifact, found {len(tarballs)}: {sorted(tarballs)}"
            )
        manifest_members = [name for name in names if name.endswith(MANIFEST_MEMBER_SUFFIX)]
        if len(manifest_members) != 1:
            raise SystemExit(
                f"Expected exactly one {MANIFEST_MEMBER_SUFFIX} in the artifact, found: {manifest_members}"
            )
        standalone_js = [name for name in names if name.endswith(".js")]
        if standalone_js:
            raise SystemExit(
                "The accepted artifact is expected to contain only npm tarballs and the "
                f"native manifest, found standalone JS members: {standalone_js}"
            )

        manifest_raw = archive.read(manifest_members[0])
        manifest_text = manifest_raw.decode("utf-8")
        try:
            manifest = json.loads(manifest_text)
        except (ValueError, UnicodeDecodeError) as error:
            raise SystemExit(f"Native manifest is not valid JSON: {error}") from None
        if not isinstance(manifest, (dict, list)):
            raise SystemExit("Native manifest JSON must be an object or array")
        manifest_references = verify_manifest_references(manifest, tarballs)

        # Read every tarball's top-level package manifest as data only; no
        # tarball bytes are extracted or executed here.
        overview = []
        selected = None
        for name in sorted(tarballs):
            with tarfile.open(fileobj=io.BytesIO(archive.read(name)), mode="r:gz") as tar:
                precheck_tar(tar)
                package_members = [
                    m.name
                    for m in tar.getmembers()
                    if m.isreg() and m.name == "package/package.json"
                ]
                if len(package_members) != 1:
                    raise SystemExit(
                        f"Expected exactly one top-level package.json in {name!r}, found: {package_members}"
                    )
                package_raw = read_tar_member_bytes(tar, package_members[0])
                package = json.loads(package_raw.decode("utf-8"))
            overview.append(
                {
                    "member": name,
                    "zip_sha256": hashlib.sha256(archive.read(name)).hexdigest(),
                    "package_manifest_member": package_members[0],
                    "package_manifest": identities(package_raw),
                    "package_name": package.get("name"),
                    "package_version": package.get("version"),
                }
            )
            if package.get("name") == expected_name and package.get("version") == expected_version:
                if selected is not None:
                    raise SystemExit(
                        f"More than one artifact tarball matches the expected package "
                        f"{expected_name!r}@{expected_version!r}"
                    )
                selected = name
        if selected is None:
            found = sorted({(entry["package_name"], entry["package_version"]) for entry in overview})
            raise SystemExit(
                f"No artifact tarball matches the expected package {expected_name!r}@{expected_version!r}; found: {found}"
            )

        # Extract only the selected main tarball: legal files, the package
        # manifest and the two wasm-bindgen wasm entries. No extractall.
        tarball_path = extract_zip_member(archive, selected, tarball_dir, total_left)

    with tarfile.open(tarball_path, "r:gz") as tar:
        members = precheck_tar(tar)
        package_members = [
            m.name for m in members if m.isreg() and m.name == "package/package.json"
        ]
        if len(package_members) != 1:
            raise SystemExit(f"Expected exactly one top-level package.json in tarball, found: {package_members}")
        legal = [
            m.name for m in members if m.isreg() and m.name.count("/") == 1 and is_legal_file(m.name)
        ]
        if not legal:
            raise SystemExit(
                "Candidate npm tarball contains no legal file; provenance is unverified"
            )
        legal_identities = {}
        for name in sorted(legal):
            legal_identities[name] = identities(
                write_tar_member_bytes(tar, name, tarball_dir, total_left)
            )
        package_raw = write_tar_member_bytes(tar, package_members[0], tarball_dir, total_left)
        package_manifest = identities(package_raw)
        package = json.loads(package_raw.decode("utf-8"))

        wasm_members = select_wasm_members(members)
        # Write exactly the selected web/bundler wasm members into the fresh
        # tarball dir (data-only, verbatim bytes) so the build script can
        # compare its source-built wasm against these extracted files; the
        # recorded identities are the extracted bytes. The wasm is compared
        # as data only, never instantiated.
        wasm_identities = {
            role: identities(write_tar_member_bytes(tar, name, tarball_dir, total_left))
            for role, name in sorted(wasm_members.items())
        }

    if package.get("version") != expected_version:
        raise SystemExit(f"Candidate package version is {package.get('version')!r}, expected {expected_version!r}")
    if package.get("name") != expected_name:
        raise SystemExit(f"Candidate package name is {package.get('name')!r}, expected {expected_name!r}")

    report = {
        "artifact_sha256": sha256_file(zip_path),
        "zip_members": {
            name: {"bytes": size, "sha256": None} for name, size in sorted(zip_members.items())
        },
        "native_manifest": {
            "member": manifest_members[0],
            "identity": identities(manifest_raw),
            "parsed_json": True,
            "scope": (
                "parsed with json.loads as data only (fail-closed on invalid JSON); "
                "every npm tarball member must be referenced exactly once or only in "
                "recognized file-name/ref fields; no manifest file is ever imported "
                "or executed"
            ),
            "references_all_tarballs": True,
            "tarball_references": manifest_references,
        },
        "tarballs": [
            {**entry, "selected": entry["member"] == selected}
            for entry in overview
        ],
        "tarball": {
            "member": selected,
            "sha256": next(e["zip_sha256"] for e in overview if e["member"] == selected),
            "package_name": package["name"],
            "package_version": package["version"],
            "package_manifest_member": package_members[0],
            "package_manifest": package_manifest,
            "license_files": sorted(legal),
            "license_file_identities": legal_identities,
            "license_provenance": "original tarball bytes hashed verbatim; no identity inferred",
            "wasm_members": wasm_members,
            "wasm_member_identities": wasm_identities,
            "wasm_extraction": (
                "selected web/bundler ktav_bg.wasm members written verbatim as data "
                "into the tarball dir for byte comparison; never instantiated or executed"
            ),
        },
    }
    # Fill in the per-member zip hashes that were skipped to avoid re-reading.
    with zipfile.ZipFile(zip_path) as archive:
        for name in report["zip_members"]:
            with archive.open(name) as stream:
                digest = hashlib.sha256()
                for chunk in iter(lambda: stream.read(1 << 20), b""):
                    digest.update(chunk)
            report["zip_members"][name]["sha256"] = digest.hexdigest()

    # Compare against the pinned candidate source package manifest only when
    # one was explicitly provided; otherwise record that no comparison was
    # made and that the source identity is explicitly unverified. The recorded
    # identity is stable (repo@sha:path), never a runner-local absolute path.
    if manifest_path is not None:
        if not source_identity:
            raise SystemExit("Source manifest provided without a pinned source identity")
        source = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        for field in ("name", "version"):
            if source.get(field) != package.get(field):
                raise SystemExit(
                    f"Source manifest {field} {source.get(field)!r} does not match tarball {field} {package.get(field)!r}"
                )
        source_license = source.get("license")
        if source_license is not None and source_license != package.get("license"):
            raise SystemExit(
                f"Source manifest license {source_license!r} does not match tarball license {package.get('license')!r}"
            )
        report["source_manifest"] = {
            "identity": source_identity,
            "compared": True,
            "name": source.get("name"),
            "version": source.get("version"),
            "license": source_license,
        }
    else:
        report["source_manifest"] = {
            "compared": False,
            "verified": False,
            "identity": source_identity,
            "reason": "no source package manifest path provided; source manifest unverified",
        }

    report["pinned_inputs"] = inputs
    return report


def main(argv):
    usage = (
        "usage: inspect_candidate_artifact.py ARCHIVE.zip TARBALL_DIR INPUTS.json OUT.json "
        "EXPECTED_PACKAGE.json [SOURCE_PACKAGE.json]"
    )
    if len(argv) not in (6, 7):
        raise SystemExit(usage)
    inputs = json.loads(Path(argv[3]).read_text(encoding="utf-8"))
    expected_package = json.loads(Path(argv[5]).read_text(encoding="utf-8"))
    source_identity = f"ktav-lang/js@{inputs['js']['full']}:package.json"
    report = inspect(
        argv[1],
        argv[2],
        inputs,
        expected_package,
        manifest_path=argv[6] if len(argv) == 7 else None,
        source_identity=source_identity,
    )
    Path(argv[4]).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv)
