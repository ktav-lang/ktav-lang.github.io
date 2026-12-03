import hashlib
import io
import json
import sys
import tarfile
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import inspect_candidate_artifact

LICENSE = b"MIT License\n"
WEB_WASM = b"web wasm bytes\n"
BUNDLER_WASM = b"bundler wasm bytes\n"


def main_tarball(version="0.9.0", name="@ktav-lang/ktav", web_wasm=WEB_WASM, bundler_wasm=BUNDLER_WASM, extra_members=()):
    inner = io.BytesIO()
    with tarfile.open(fileobj=inner, mode="w:gz") as tar:
        info = tarfile.TarInfo("package/")
        info.type = tarfile.DIRTYPE
        tar.addfile(info)
        manifest = json.dumps({"name": name, "version": version, "license": "MIT"}).encode()
        info = tarfile.TarInfo("package/package.json")
        info.size = len(manifest)
        tar.addfile(info, io.BytesIO(manifest))
        license = LICENSE
        info = tarfile.TarInfo("package/LICENSE-MIT")
        info.size = len(license)
        tar.addfile(info, io.BytesIO(license))
        for member, payload in (
            ("package/dist/wasm/web/ktav_bg.wasm", web_wasm),
            ("package/dist/wasm/bundler/ktav_bg.wasm", bundler_wasm),
        ):
            info = tarfile.TarInfo(member)
            info.size = len(payload)
            tar.addfile(info, io.BytesIO(payload))
        # The inline JS is part of the main package, as built by the pinned
        # recipe; the artifact has no standalone ktav.inline.js.
        inline = b"// inline wasm glue (data only; never executed here)\n"
        info = tarfile.TarInfo("package/dist/wasm/web/ktav.inline.js")
        info.size = len(inline)
        tar.addfile(info, io.BytesIO(inline))
        # Optional extra members (e.g. a symlink for fail-closed tests) are
        # written in the same single w:gz pass: appending to a compressed
        # archive (mode 'a:gz') is not supported by tarfile.
        for member in extra_members:
            tar.addfile(member)
    return inner.getvalue()


def build_artifact(tmp, version="0.9.0", name="@ktav-lang/ktav", tarball_count=9,
                   include_manifest=True, extra_zip_members=()):
    payload = main_tarball(version=version, name=name)
    with zipfile.ZipFile(tmp / "artifact.zip", "w") as zip_file:
        zip_file.writestr(f"packages/ktav-{version}.tgz", payload)
        # Platform packages carry distinct package identities (namespace not
        # guessed here; only distinctness matters for selection).
        for index in range(tarball_count - 1):
            platform = main_tarball(version=version, name=f"@example/ktav-platform-{index}")
            zip_file.writestr(f"packages/ktav-platform-{index}.tgz", platform)
        if include_manifest:
            zip_file.writestr(
                "packages/native-npm-release-manifest.json",
                json.dumps({"packages": [{"archive": n} for n in sorted(zip_file.namelist())]}).encode(),
            )
        for member, data in extra_zip_members:
            zip_file.writestr(member, data)
    return tmp / "artifact.zip"


INPUTS = {
    "js": {"repo": "ktav-lang/js", "short": "ae91b6a", "full": "a" * 40, "tree_sha": "t" * 40},
    "source_tree": {"expected": "t" * 40, "js": "t" * 40, "run": "t" * 40, "equal": True},
    "run": {"repo": "ktav-lang/js", "id": "47119177410", "artifact": "native-npm-release-packages",
            "head_sha": "b" * 40, "status": "completed", "conclusion": "success"},
}

EXPECTED = {"name": "@ktav-lang/ktav", "version": "0.9.0"}


def _symlink_member():
    link = tarfile.TarInfo("package/link")
    link.type = tarfile.SYMTYPE
    link.linkname = "ktav_bg.wasm"
    return link


class InspectCandidateArtifactTest(unittest.TestCase):
    def test_selects_main_tarball_and_extracts_wasm_entries(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            archive = build_artifact(tmp)
            tarball_dir = tmp / "tarball"
            report = inspect_candidate_artifact.inspect(archive, tarball_dir, INPUTS, EXPECTED)
            self.assertEqual(len(report["tarballs"]), 9)
            selected = [entry for entry in report["tarballs"] if entry["selected"]]
            self.assertEqual(len(selected), 1)
            self.assertEqual(selected[0]["member"], "packages/ktav-0.9.0.tgz")
            self.assertEqual(report["tarball"]["package_name"], "@ktav-lang/ktav")
            self.assertEqual(report["tarball"]["package_version"], "0.9.0")
            self.assertEqual(report["tarball"]["license_files"], ["package/LICENSE-MIT"])
            legal = report["tarball"]["license_file_identities"]["package/LICENSE-MIT"]
            self.assertEqual(legal["sha256"], hashlib.sha256(LICENSE).hexdigest())
            self.assertEqual(
                report["tarball"]["wasm_members"],
                {
                    "web": "package/dist/wasm/web/ktav_bg.wasm",
                    "bundler": "package/dist/wasm/bundler/ktav_bg.wasm",
                },
            )
            self.assertEqual(
                report["tarball"]["wasm_member_identities"]["web"]["sha256"],
                hashlib.sha256(WEB_WASM).hexdigest(),
            )
            self.assertEqual(
                report["tarball"]["wasm_member_identities"]["bundler"]["sha256"],
                hashlib.sha256(BUNDLER_WASM).hexdigest(),
            )
            self.assertTrue(report["native_manifest"]["references_all_tarballs"])
            self.assertEqual(len(report["zip_members"]), 10)
            self.assertFalse(report["source_manifest"]["compared"])
            self.assertTrue((tarball_dir / "package/LICENSE-MIT").is_file())
            self.assertTrue((tarball_dir / "package/package.json").is_file())
            self.assertTrue((tarball_dir / "package/dist/wasm/web/ktav_bg.wasm").is_file())
            self.assertTrue((tarball_dir / "package/dist/wasm/bundler/ktav_bg.wasm").is_file())
            # Regression: the selected web/bundler wasm members must actually
            # be written into the fresh tarball dir (data-only extraction),
            # and the report identities must be the extracted bytes.
            written_web = (tarball_dir / "package/dist/wasm/web/ktav_bg.wasm").read_bytes()
            written_bundler = (tarball_dir / "package/dist/wasm/bundler/ktav_bg.wasm").read_bytes()
            self.assertEqual(written_web, WEB_WASM)
            self.assertEqual(written_bundler, BUNDLER_WASM)
            self.assertEqual(
                report["tarball"]["wasm_member_identities"]["web"]["sha256"],
                hashlib.sha256(written_web).hexdigest(),
            )
            self.assertEqual(
                report["tarball"]["wasm_member_identities"]["bundler"]["sha256"],
                hashlib.sha256(written_bundler).hexdigest(),
            )
            self.assertIn("never instantiated", report["tarball"]["wasm_extraction"])
            # No inline WASM/JS comparison is claimed anywhere.
            self.assertNotIn("wasm_inline", report["tarball"])
            self.assertNotIn("wasm_inline", report)
            # Regression: the manifest is JSON-parsed and every tarball
            # member must be referenced exactly once (this fixture writes
            # one exact path reference per tarball).
            self.assertTrue(report["native_manifest"]["parsed_json"])
            refs = report["native_manifest"]["tarball_references"]
            self.assertEqual(len(refs), 9)
            for name, info in refs.items():
                self.assertEqual(info["count"], 1, name)
                self.assertTrue(info["ref_fields"], name)
                self.assertNotIn("unrecognized", info)

    def test_rejects_manifest_not_json(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            payload = main_tarball()
            with zipfile.ZipFile(tmp / "artifact.zip", "w") as zip_file:
                for index in range(8):
                    zip_file.writestr(
                        f"packages/p-{index}.tgz",
                        main_tarball(name=f"@example/ktav-platform-{index}"),
                    )
                zip_file.writestr("packages/ktav-0.9.0.tgz", payload)
                zip_file.writestr("packages/native-npm-release-manifest.json", b"not json {")
            with self.assertRaises(SystemExit):
                inspect_candidate_artifact.inspect(tmp / "artifact.zip", tmp / "tarball", INPUTS, EXPECTED)

    def test_rejects_manifest_missing_tarball_reference(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            payload = main_tarball()
            with zipfile.ZipFile(tmp / "artifact.zip", "w") as zip_file:
                names = ["packages/ktav-0.9.0.tgz"]
                for index in range(8):
                    names.append(f"packages/p-{index}.tgz")
                    zip_file.writestr(
                        names[-1],
                        main_tarball(name=f"@example/ktav-platform-{index}"),
                    )
                zip_file.writestr("packages/ktav-0.9.0.tgz", payload)
                zip_file.writestr(
                    "packages/native-npm-release-manifest.json",
                    json.dumps({"tarballs": names[1:]}).encode(),
                )
            with self.assertRaises(SystemExit):
                inspect_candidate_artifact.inspect(tmp / "artifact.zip", tmp / "tarball", INPUTS, EXPECTED)

    def test_rejects_duplicate_tarball_reference_outside_ref_fields(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            payload = main_tarball()
            with zipfile.ZipFile(tmp / "artifact.zip", "w") as zip_file:
                names = []
                for index in range(8):
                    names.append(f"packages/p-{index}.tgz")
                    zip_file.writestr(
                        names[-1],
                        main_tarball(name=f"@example/ktav-platform-{index}"),
                    )
                names.append("packages/ktav-0.9.0.tgz")
                zip_file.writestr(names[-1], payload)
                # The selected main tarball is referenced twice: once in the
                # recognized "packages" field and once as prose in an
                # unrecognized field; this must fail closed.
                zip_file.writestr(
                    "packages/native-npm-release-manifest.json",
                    json.dumps({"tarballs": names, "notes": names[-1]}).encode(),
                )
            with self.assertRaises(SystemExit):
                inspect_candidate_artifact.inspect(tmp / "artifact.zip", tmp / "tarball", INPUTS, EXPECTED)

    def test_compares_source_manifest_when_given(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            archive = build_artifact(tmp)
            manifest = tmp / "source-package.json"
            manifest.write_text(json.dumps({"name": "@ktav-lang/ktav", "version": "0.9.0", "license": "MIT"}))
            report = inspect_candidate_artifact.inspect(
                archive, tmp / "tarball", INPUTS, EXPECTED,
                manifest_path=manifest,
                source_identity="ktav-lang/js@candidate:package.json",
            )
            self.assertTrue(report["source_manifest"]["compared"])
            self.assertEqual(report["source_manifest"]["name"], "@ktav-lang/ktav")

    def test_rejects_wrong_tarball_count(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            archive = build_artifact(tmp, tarball_count=3)
            with self.assertRaises(SystemExit):
                inspect_candidate_artifact.inspect(archive, tmp / "tarball", INPUTS, EXPECTED)

    def test_rejects_duplicate_zip_member_names(self):
        # Negative fixture: zipfile itself only warns about a duplicated
        # central-directory entry name but still writes it, so the artifact
        # zip can carry two entries under one name. The inspector must fail
        # closed with the specific duplicate-path error BEFORE the tarball
        # count/dict inventory runs, not silently pick one entry.
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            payload = main_tarball()
            with warnings.catch_warnings():
                # zipfile warns ("Duplicate name: ...") but still creates the
                # duplicate entry; the warning is expected in this fixture.
                warnings.simplefilter("ignore", UserWarning)
                with zipfile.ZipFile(tmp / "artifact.zip", "w") as zip_file:
                    for index in range(8):
                        zip_file.writestr(
                            f"packages/p-{index}.tgz",
                            main_tarball(name=f"@example/ktav-platform-{index}"),
                        )
                    zip_file.writestr("packages/ktav-0.9.0.tgz", payload)
                    zip_file.writestr("packages/ktav-0.9.0.tgz", b"tampered duplicate bytes")
                    zip_file.writestr(
                        "packages/native-npm-release-manifest.json",
                        json.dumps({"tarballs": sorted(zip_file.namelist())}).encode(),
                    )
            with zipfile.ZipFile(tmp / "artifact.zip") as zip_file:
                self.assertEqual(
                    len(zip_file.namelist()), len(set(zip_file.namelist())) + 1,
                    "fixture must actually contain a duplicated member name",
                )
            with self.assertRaises(SystemExit) as caught:
                inspect_candidate_artifact.inspect(tmp / "artifact.zip", tmp / "tarball", INPUTS, EXPECTED)
            self.assertIn("Duplicate ZIP member name", str(caught.exception))

    def test_rejects_missing_native_manifest(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            archive = build_artifact(tmp, include_manifest=False)
            with self.assertRaises(SystemExit):
                inspect_candidate_artifact.inspect(archive, tmp / "tarball", INPUTS, EXPECTED)

    def test_rejects_standalone_js_member(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            archive = build_artifact(tmp, extra_zip_members=(("packages/ktav.inline.js", b"x"),))
            with self.assertRaises(SystemExit):
                inspect_candidate_artifact.inspect(archive, tmp / "tarball", INPUTS, EXPECTED)

    def test_rejects_no_matching_package(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            archive = build_artifact(tmp, version="0.8.1")
            with self.assertRaises(SystemExit):
                inspect_candidate_artifact.inspect(archive, tmp / "tarball", INPUTS, EXPECTED)

    def test_rejects_symlink_member(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            payload = main_tarball(extra_members=(_symlink_member(),))
            with zipfile.ZipFile(tmp / "artifact.zip", "w") as zip_file:
                for index in range(8):
                    zip_file.writestr(
                        f"packages/p-{index}.tgz",
                        main_tarball(name=f"@example/ktav-platform-{index}"),
                    )
                zip_file.writestr("packages/ktav-0.9.0.tgz", payload)
                zip_file.writestr(
                    "packages/native-npm-release-manifest.json",
                    json.dumps({"tarballs": sorted(zip_file.namelist())}).encode(),
                )
            with self.assertRaises(SystemExit):
                inspect_candidate_artifact.inspect(tmp / "artifact.zip", tmp / "tarball", INPUTS, EXPECTED)

    def test_rejects_unexpected_wasm_layout(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            # Platform tarballs carry distinct package identities (as in
            # build_artifact) so the duplicate-main-identity guard cannot
            # fire first; the main tarball keeps the expected web and bundler
            # entries plus one extra unexpected wasm member.
            inner = io.BytesIO()
            with tarfile.open(fileobj=inner, mode="w:gz") as tar:
                manifest = json.dumps({"name": "@ktav-lang/ktav", "version": "0.9.0"}).encode()
                info = tarfile.TarInfo("package/package.json")
                info.size = len(manifest)
                tar.addfile(info, io.BytesIO(manifest))
                info = tarfile.TarInfo("package/LICENSE-MIT")
                info.size = len(LICENSE)
                tar.addfile(info, io.BytesIO(LICENSE))
                info = tarfile.TarInfo("package/dist/wasm/web/ktav_bg.wasm")
                info.size = len(WEB_WASM)
                tar.addfile(info, io.BytesIO(WEB_WASM))
                info = tarfile.TarInfo("package/dist/wasm/bundler/ktav_bg.wasm")
                info.size = len(BUNDLER_WASM)
                tar.addfile(info, io.BytesIO(BUNDLER_WASM))
                extra = b"unexpected\n"
                info = tarfile.TarInfo("package/dist/wasm/other.wasm")
                info.size = len(extra)
                tar.addfile(info, io.BytesIO(extra))
            payload = inner.getvalue()
            with zipfile.ZipFile(tmp / "artifact.zip", "w") as zip_file:
                for index in range(8):
                    platform = main_tarball(name=f"@example/ktav-platform-{index}")
                    zip_file.writestr(f"packages/p-{index}.tgz", platform)
                zip_file.writestr("packages/ktav-0.9.0.tgz", payload)
                zip_file.writestr(
                    "packages/native-npm-release-manifest.json",
                    json.dumps({"tarballs": sorted(zip_file.namelist())}).encode(),
                )
            with self.assertRaises(SystemExit) as context:
                inspect_candidate_artifact.inspect(tmp / "artifact.zip", tmp / "tarball", INPUTS, EXPECTED)
            self.assertIn("unexpected .wasm members", str(context.exception.code))

    def test_rejects_nonempty_extract_dir(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            archive = build_artifact(tmp)
            extract = tmp / "extract"
            extract.mkdir()
            (extract / "stale.txt").write_text("x")
            with self.assertRaises(SystemExit):
                inspect_candidate_artifact.inspect(archive, extract, INPUTS, EXPECTED)

    def test_rejects_traversal_member(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            archive = build_artifact(tmp, extra_zip_members=(("../escape.txt", b"x"),))
            with self.assertRaises(SystemExit):
                inspect_candidate_artifact.inspect(archive, tmp / "tarball", INPUTS, EXPECTED)


if __name__ == "__main__":
    unittest.main()
