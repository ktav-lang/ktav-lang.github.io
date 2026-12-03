"""Pure unit tests for candidate_provenance.py report-assembly validation.

No filesystem, network or Git access: exercises only the report-assembly
validation of carry_source_manifest and of the browser bundle binding helper
against the exact shapes emitted by inspect_candidate_artifact.py and
browser-smoke-candidate.mjs.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from candidate_provenance import (  # noqa: E402
    carry_source_manifest,
    verify_browser_bundle_binding,
)


def _browser_build_env(
    web_sha="a" * 64,
    served_payload=None,
    expected=None,
    record_expected=None,
    verified=True,
    served_bundle_sha256="b" * 64,
):
    if served_payload is None:
        served_payload = web_sha
    if expected is None:
        expected = web_sha
    if record_expected is None:
        record_expected = expected
    return {
        "source_built_wasm": {
            "web": {"bytes": 10, "sha256": web_sha},
            "bundler": {"bytes": 10, "sha256": "c" * 64},
        },
        "browser_bundle_identity": {
            "expected_source_web_wasm_sha256": expected,
            "binding_record": {
                "verified": verified,
                "served_bundle_sha256": served_bundle_sha256,
                "served_bundle_bytes": 100,
                "embedded_wasm_payload_sha256": served_payload,
                "embedded_wasm_payload_bytes": 10,
                "expected_source_web_wasm_sha256": record_expected,
                "bundle_responses_observed": 1,
            },
        },
    }


class VerifyBrowserBundleBindingTest(unittest.TestCase):
    def test_matching_evidence_is_returned_verbatim(self):
        build_env = _browser_build_env()
        record = verify_browser_bundle_binding(build_env)
        self.assertEqual(
            record, build_env["browser_bundle_identity"]["binding_record"]
        )

    def test_missing_browser_identity_fails_closed(self):
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding({})

    def test_missing_binding_record_fails_closed(self):
        build_env = _browser_build_env()
        del build_env["browser_bundle_identity"]["binding_record"]
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(build_env)

    def test_unverified_binding_record_fails_closed(self):
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(_browser_build_env(verified=False))

    def test_embedded_payload_mismatch_fails_closed(self):
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(
                _browser_build_env(served_payload="d" * 64)
            )

    def test_expected_digest_mismatch_with_source_build_fails_closed(self):
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(_browser_build_env(expected="e" * 64))

    def test_record_expected_digest_disagreement_fails_closed(self):
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(
                _browser_build_env(record_expected="f" * 64)
            )

    def test_missing_served_bundle_digest_fails_closed(self):
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(_browser_build_env(served_bundle_sha256=""))


class CarrySourceManifestTest(unittest.TestCase):
    def test_compared_manifest_is_carried_verbatim(self):
        manifest = {
            "identity": "ktav-lang/js@" + "a" * 40 + ":package.json",
            "compared": True,
            "name": "@ktav-lang/ktav",
            "version": "0.9.0",
            "license": "MIT",
        }
        self.assertEqual(carry_source_manifest({"source_manifest": manifest}), manifest)

    def test_compared_manifest_without_explicit_verified_flag_is_accepted(self):
        manifest = {
            "identity": "ktav-lang/js@" + "a" * 40 + ":package.json",
            "compared": True,
            "name": "@ktav-lang/ktav",
            "version": "0.9.0",
            "license": None,
        }
        self.assertEqual(carry_source_manifest({"source_manifest": manifest}), manifest)

    def test_uncompared_manifest_is_carried_verbatim(self):
        manifest = {
            "compared": False,
            "verified": False,
            "identity": "ktav-lang/js@" + "a" * 40 + ":package.json",
            "reason": "no source package manifest path provided; source manifest unverified",
        }
        self.assertEqual(carry_source_manifest({"source_manifest": manifest}), manifest)

    def test_missing_manifest_fails_closed(self):
        with self.assertRaises(SystemExit):
            carry_source_manifest({})

    def test_malformed_manifest_fails_closed(self):
        with self.assertRaises(SystemExit):
            carry_source_manifest({"source_manifest": "not-a-dict"})
        with self.assertRaises(SystemExit):
            carry_source_manifest({"source_manifest": {"compared": "yes"}})
        with self.assertRaises(SystemExit):
            carry_source_manifest({"source_manifest": {"compared": True, "identity": "x"}})
        with self.assertRaises(SystemExit):
            carry_source_manifest({
                "source_manifest": {
                    "compared": False,
                    "verified": False,
                    "identity": "ktav-lang/js@abc:package.json",
                }
            })
        with self.assertRaises(SystemExit):
            carry_source_manifest({
                "source_manifest": {
                    "compared": False,
                    "verified": True,
                    "identity": "ktav-lang/js@abc:package.json",
                    "reason": "r",
                }
            })
        with self.assertRaises(SystemExit):
            carry_source_manifest({
                "source_manifest": {
                    "identity": "/abs/path/package.json",
                    "compared": True,
                    "name": "n",
                    "version": "v",
                    "license": "MIT",
                }
            })
        with self.assertRaises(SystemExit):
            carry_source_manifest({
                "source_manifest": {
                    "identity": "ktav-lang/js@abc:package.json",
                    "compared": True,
                    "name": "n",
                    "version": "v",
                    "license": "MIT",
                    "extra": "field",
                }
            })


if __name__ == "__main__":
    unittest.main()
