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
    observed=None,
):
    if served_payload is None:
        served_payload = web_sha
    if expected is None:
        expected = web_sha
    if record_expected is None:
        record_expected = expected
    if observed is None:
        observed = {
            "sha256": expected,
            "bytes": 10,
            "method": "observed input wrapper evidence",
            "successful_instance": {
                "verified": True,
                "instance_id": 1,
                "module_sha256": expected,
                "origin": "WebAssembly.instantiate(buffer)",
                "exports": ["loads", "dumps"],
                "ktav_abi_exports_present": True,
                "exported_calls": [
                    {"instance_id": 1, "name": "loads"},
                    {"instance_id": 1, "name": "dumps"},
                ],
                "performed_conversion": True,
            },
        }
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
                "observed_converter_wasm_input": observed,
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

    # --- Successful-instantiation evidence regressions: the provenance must
    # fail closed unless the browser record ties a successful WebAssembly
    # instance that exported the Ktav ABI (loads/dumps) and performed the
    # conversion to the source-built web wasm bytes. ------------------------

    def test_missing_observed_converter_input_fails_closed(self):
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(
                _browser_build_env(observed={"sha256": "a" * 64})
            )

    def test_mismatched_observed_converter_input_digest_fails_closed(self):
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(
                _browser_build_env(observed={"sha256": "d" * 64})
            )

    def test_missing_successful_instance_evidence_fails_closed(self):
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(
                _browser_build_env(observed={"sha256": "a" * 64, "bytes": 10})
            )

    def test_instance_not_tied_to_expected_bytes_fails_closed(self):
        build_env = _browser_build_env()
        build_env["browser_bundle_identity"]["binding_record"][
            "observed_converter_wasm_input"
        ]["successful_instance"]["module_sha256"] = "f" * 64
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(build_env)

    def test_instance_missing_ktav_abi_exports_fails_closed(self):
        build_env = _browser_build_env()
        instance = build_env["browser_bundle_identity"]["binding_record"][
            "observed_converter_wasm_input"
        ]["successful_instance"]
        instance["exports"] = ["malloc", "free"]
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(build_env)
        instance["exports"] = []
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(build_env)

    def test_instance_without_performed_conversion_fails_closed(self):
        build_env = _browser_build_env()
        build_env["browser_bundle_identity"]["binding_record"][
            "observed_converter_wasm_input"
        ]["successful_instance"]["performed_conversion"] = False
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(build_env)

    def test_instance_without_exported_calls_fails_closed(self):
        build_env = _browser_build_env()
        build_env["browser_bundle_identity"]["binding_record"][
            "observed_converter_wasm_input"
        ]["successful_instance"]["exported_calls"] = []
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(build_env)

    def test_unverified_successful_instance_fails_closed(self):
        build_env = _browser_build_env()
        build_env["browser_bundle_identity"]["binding_record"][
            "observed_converter_wasm_input"
        ]["successful_instance"]["verified"] = False
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(build_env)

    # --- Instance-identity regressions (negative pure-helper tests): digest
    # alone cannot distinguish two instances built from identical wasm bytes,
    # so the record must carry a positive instance_id and every exported call
    # must be bound to that exact id. ------------------------------------

    def _instance(self, build_env):
        return build_env["browser_bundle_identity"]["binding_record"][
            "observed_converter_wasm_input"
        ]["successful_instance"]

    def test_instance_without_instance_id_fails_closed(self):
        build_env = _browser_build_env()
        del self._instance(build_env)["instance_id"]
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(build_env)

    def test_instance_with_invalid_instance_id_fails_closed(self):
        for bad in (0, -1, "1", None, True, 1.0):
            build_env = _browser_build_env()
            self._instance(build_env)["instance_id"] = bad
            with self.assertRaises(SystemExit):
                verify_browser_bundle_binding(build_env)

    def test_export_call_tied_to_another_instance_fails_closed(self):
        # A second successful instance built from identical wasm bytes gets its
        # own instance_id; calls recorded under that id (or with an absent id)
        # must not be accepted as converter-instance use.
        for bad_call in ({"instance_id": 2, "name": "loads"}, {"name": "loads"}, "loads"):
            build_env = _browser_build_env()
            self._instance(build_env)["exported_calls"] = [
                {"instance_id": 1, "name": "dumps"},
                bad_call,
            ]
            with self.assertRaises(SystemExit):
                verify_browser_bundle_binding(build_env)

    def test_export_call_with_empty_name_fails_closed(self):
        build_env = _browser_build_env()
        self._instance(build_env)["exported_calls"] = [{"instance_id": 1, "name": ""}]
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(build_env)

    def test_export_calls_without_ktav_abi_loads_and_dumps_fail_closed(self):
        # performed_conversion must be derived from BOTH Ktav ABI calls
        # loads and dumps on the exact successful instance; calls to any
        # other export function do not prove a conversion.
        for bad_calls in (
            [{"instance_id": 1, "name": "memory_grow"}],
            [{"instance_id": 1, "name": "loads"}],
            [{"instance_id": 1, "name": "dumps"}],
        ):
            build_env = _browser_build_env()
            self._instance(build_env)["exported_calls"] = bad_calls
            with self.assertRaises(SystemExit):
                verify_browser_bundle_binding(build_env)

    # --- Non-converter (runtime/grammar) identity regressions: the provenance
    # must fail closed unless the record carries exactly two distinct expected
    # runtime/grammar digests, each actually compiled, with no unknown input. --

    def _with_runtime_grammar(self, build_env, expected=None, observed="default", count=None):
        record = build_env["browser_bundle_identity"]["binding_record"]
        digest_a, digest_b = "e" * 64, "1" * 64
        record["expected_runtime_grammar_wasm_sha256s"] = (
            expected if expected is not None else [digest_a, digest_b]
        )
        if observed == "default":
            observed = [{"sha256": digest_a, "bytes": 1}, {"sha256": digest_b, "bytes": 2}]
        record["observed_runtime_grammar_wasm_inputs"] = observed
        record["observed_wasm_compilation_count"] = (
            count if count is not None else len(observed) + 1
        )
        return build_env

    def test_complete_record_with_runtime_and_grammar_passes(self):
        verify_browser_bundle_binding(
            _browser_build_env(observed=self._with_runtime_grammar(_browser_build_env()))
        )

    def test_missing_expected_runtime_grammar_fails_closed(self):
        build_env = self._with_runtime_grammar(_browser_build_env())
        del build_env["browser_bundle_identity"]["binding_record"][
            "expected_runtime_grammar_wasm_sha256s"
        ]
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(build_env)

    def test_missing_observed_runtime_grammar_fails_closed(self):
        build_env = self._with_runtime_grammar(_browser_build_env())
        del build_env["browser_bundle_identity"]["binding_record"][
            "observed_runtime_grammar_wasm_inputs"
        ]
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(build_env)

    def test_mismatched_observed_runtime_grammar_fails_closed(self):
        build_env = self._with_runtime_grammar(
            _browser_build_env(),
            observed=[{"sha256": "d" * 64, "bytes": 1}, {"sha256": "e" * 64, "bytes": 2}],
        )
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(build_env)

    def test_only_one_expected_runtime_grammar_digest_fails_closed(self):
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(
                _browser_build_env(
                    observed=self._with_runtime_grammar(_browser_build_env(), expected=["e" * 64])
                )
            )

    def test_duplicate_expected_runtime_grammar_digests_fail_closed(self):
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(
                _browser_build_env(
                    observed=self._with_runtime_grammar(
                        _browser_build_env(), expected=["e" * 64, "e" * 64]
                    )
                )
            )

    def test_unknown_wasm_compilation_input_fails_closed(self):
        build_env = self._with_runtime_grammar(_browser_build_env())
        build_env["browser_bundle_identity"]["binding_record"][
            "observed_wasm_compilation_count"
        ] = 5
        with self.assertRaises(SystemExit):
            verify_browser_bundle_binding(build_env)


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
