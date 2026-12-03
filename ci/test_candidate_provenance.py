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


RUNTIME_DIGEST_A = "e" * 64
RUNTIME_DIGEST_B = "1" * 64


def _browser_build_env(
    web_sha="a" * 64,
    served_payload=None,
    expected=None,
    record_expected=None,
    verified=True,
    served_bundle_sha256="b" * 64,
    observed="default",
    runtime_expected=None,
    runtime_observed=None,
    compilation_count=None,
):
    """One complete, PASSING build environment: every mandatory runtime/
    grammar field and a consistent compilation count (converter + runtime +
    grammar) are present by default. Every negative test starts from this
    fixture and mutates exactly one fact."""
    if served_payload is None:
        served_payload = web_sha
    if expected is None:
        expected = web_sha
    if record_expected is None:
        record_expected = expected
    if observed == "default":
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
    if runtime_expected is None:
        runtime_expected = [RUNTIME_DIGEST_A, RUNTIME_DIGEST_B]
    if runtime_observed is None:
        runtime_observed = [
            {"sha256": RUNTIME_DIGEST_A, "bytes": 1},
            {"sha256": RUNTIME_DIGEST_B, "bytes": 2},
        ]
    if compilation_count is None:
        compilation_count = len(runtime_observed) + 1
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
                "expected_runtime_grammar_wasm_sha256s": runtime_expected,
                "observed_runtime_grammar_wasm_inputs": runtime_observed,
                "observed_wasm_compilation_count": compilation_count,
                "bundle_responses_observed": 1,
                "observed_converter_wasm_input": observed,
            },
        },
    }


def _record(build_env):
    return build_env["browser_bundle_identity"]["binding_record"]


def _instance(build_env):
    return _record(build_env)["observed_converter_wasm_input"]["successful_instance"]


class VerifyBrowserBundleBindingTest(unittest.TestCase):
    def _assert_fails(self, env, message_substring):
        with self.assertRaises(SystemExit) as caught:
            verify_browser_bundle_binding(env)
        self.assertIn(message_substring, str(caught.exception))

    def test_default_fixture_is_a_complete_passing_record(self):
        build_env = _browser_build_env()
        record = verify_browser_bundle_binding(build_env)
        self.assertEqual(record, _record(build_env))

    def test_missing_browser_identity_fails_closed(self):
        self._assert_fails(
            {}, "Build environment lacks a verified browser bundle wasm binding record"
        )

    def test_missing_binding_record_fails_closed(self):
        build_env = _browser_build_env()
        del build_env["browser_bundle_identity"]["binding_record"]
        self._assert_fails(
            build_env, "Build environment lacks a verified browser bundle wasm binding record"
        )

    def test_unverified_binding_record_fails_closed(self):
        self._assert_fails(
            _browser_build_env(verified=False),
            "Build environment lacks a verified browser bundle wasm binding record",
        )

    def test_embedded_payload_mismatch_fails_closed(self):
        self._assert_fails(
            _browser_build_env(served_payload="d" * 64),
            "Browser-loaded bundle embeds a WASM payload that differs from the "
            "source-built web wasm digest",
        )

    def test_expected_digest_mismatch_with_source_build_fails_closed(self):
        self._assert_fails(
            _browser_build_env(expected="e" * 64),
            "Browser binding expected digest does not match the source-built web wasm identity",
        )

    def test_record_expected_digest_disagreement_fails_closed(self):
        self._assert_fails(
            _browser_build_env(record_expected="f" * 64),
            "Browser binding record's expected digest disagrees with the build environment",
        )

    def test_missing_served_bundle_digest_fails_closed(self):
        self._assert_fails(
            _browser_build_env(served_bundle_sha256=""),
            "Browser binding record lacks the served bundle digest",
        )

    # --- Successful-instantiation evidence regressions: the provenance must
    # fail closed unless the browser record ties a successful WebAssembly
    # instance that exported the Ktav ABI (loads/dumps) and performed the
    # conversion to the source-built web wasm bytes. ------------------------

    def test_missing_observed_converter_input_fails_closed(self):
        build_env = _browser_build_env()
        del _record(build_env)["observed_converter_wasm_input"]
        self._assert_fails(
            build_env,
            "Browser binding record lacks observed converter wasm input evidence whose "
            "digest equals the source-built web wasm digest",
        )

    def test_mismatched_observed_converter_input_digest_fails_closed(self):
        build_env = _browser_build_env()
        _record(build_env)["observed_converter_wasm_input"]["sha256"] = "d" * 64
        self._assert_fails(
            build_env,
            "Browser binding record lacks observed converter wasm input evidence whose "
            "digest equals the source-built web wasm digest",
        )

    def test_missing_successful_instance_evidence_fails_closed(self):
        build_env = _browser_build_env()
        del _record(build_env)["observed_converter_wasm_input"]["successful_instance"]
        self._assert_fails(
            build_env,
            "Browser binding record lacks successful converter WebAssembly instance evidence",
        )

    def test_instance_not_tied_to_expected_bytes_fails_closed(self):
        build_env = _browser_build_env()
        _instance(build_env)["module_sha256"] = "f" * 64
        self._assert_fails(
            build_env,
            "The successful converter WebAssembly instance is not tied to the "
            "source-built web wasm bytes",
        )

    def test_instance_missing_ktav_abi_exports_fails_closed(self):
        build_env = _browser_build_env()
        _instance(build_env)["exports"] = ["malloc", "free"]
        self._assert_fails(
            build_env,
            "The successful converter WebAssembly instance does not export the Ktav "
            "ABI functions loads/dumps",
        )
        build_env = _browser_build_env()
        _instance(build_env)["exports"] = []
        self._assert_fails(
            build_env,
            "The successful converter WebAssembly instance does not export the Ktav "
            "ABI functions loads/dumps",
        )

    def test_instance_without_performed_conversion_fails_closed(self):
        build_env = _browser_build_env()
        _instance(build_env)["performed_conversion"] = False
        self._assert_fails(
            build_env,
            "The successful converter WebAssembly instance did not perform the "
            "asserted in-browser conversion",
        )

    def test_instance_without_exported_calls_fails_closed(self):
        build_env = _browser_build_env()
        _instance(build_env)["exported_calls"] = []
        self._assert_fails(
            build_env,
            "Browser binding record lacks observed use of the converter instance's "
            "exported Ktav ABI functions",
        )

    def test_unverified_successful_instance_fails_closed(self):
        build_env = _browser_build_env()
        _instance(build_env)["verified"] = False
        self._assert_fails(
            build_env,
            "Browser binding record lacks successful converter WebAssembly instance evidence",
        )

    # --- Instance-identity regressions (negative pure-helper tests): digest
    # alone cannot distinguish two instances built from identical wasm bytes,
    # so the record must carry a positive instance_id and every exported call
    # must be bound to that exact id. ------------------------------------

    def test_instance_without_instance_id_fails_closed(self):
        build_env = _browser_build_env()
        del _instance(build_env)["instance_id"]
        self._assert_fails(
            build_env,
            "Browser binding record's successful converter instance lacks a "
            "valid positive instance_id",
        )

    def test_instance_with_invalid_instance_id_fails_closed(self):
        for bad in (0, -1, "1", None, True, 1.0):
            build_env = _browser_build_env()
            _instance(build_env)["instance_id"] = bad
            self._assert_fails(
                build_env,
                "Browser binding record's successful converter instance lacks a "
                "valid positive instance_id",
            )

    def test_export_call_tied_to_another_instance_fails_closed(self):
        # A second successful instance built from identical wasm bytes gets its
        # own instance_id; calls recorded under that id (or with an absent id)
        # must not be accepted as converter-instance use.
        for bad_call in ({"instance_id": 2, "name": "loads"}, {"name": "loads"}, "loads"):
            build_env = _browser_build_env()
            _instance(build_env)["exported_calls"] = [
                {"instance_id": 1, "name": "dumps"},
                bad_call,
            ]
            self._assert_fails(
                build_env,
                "Browser binding record's exported-call evidence is not bound to "
                "the successful converter instance's instance_id",
            )

    def test_export_call_with_empty_name_fails_closed(self):
        build_env = _browser_build_env()
        _instance(build_env)["exported_calls"] = [{"instance_id": 1, "name": ""}]
        self._assert_fails(
            build_env,
            "Browser binding record's exported-call evidence is not bound to "
            "the successful converter instance's instance_id",
        )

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
            _instance(build_env)["exported_calls"] = bad_calls
            self._assert_fails(
                build_env,
                "Browser binding record's exported-call evidence does not show "
                "both Ktav ABI calls loads and dumps on the successful converter "
                "instance",
            )

    # --- Non-converter (runtime/grammar) identity regressions: the provenance
    # must fail closed unless the record carries exactly two distinct expected
    # runtime/grammar digests, each actually compiled, with no unknown input.
    # These fields are mandatory members of the default passing fixture. ------

    def test_complete_record_with_runtime_and_grammar_passes(self):
        verify_browser_bundle_binding(_browser_build_env())

    def test_missing_expected_runtime_grammar_fails_closed(self):
        build_env = _browser_build_env()
        del _record(build_env)["expected_runtime_grammar_wasm_sha256s"]
        self._assert_fails(
            build_env,
            "Browser binding record must carry exactly two distinct expected "
            "tree-sitter runtime/grammar wasm digests",
        )

    def test_missing_observed_runtime_grammar_fails_closed(self):
        build_env = _browser_build_env()
        del _record(build_env)["observed_runtime_grammar_wasm_inputs"]
        self._assert_fails(
            build_env,
            "Browser binding record lacks observed tree-sitter runtime/grammar "
            "wasm compilation inputs",
        )

    def test_mismatched_observed_runtime_grammar_fails_closed(self):
        build_env = _browser_build_env(
            runtime_observed=[
                {"sha256": "d" * 64, "bytes": 1},
                {"sha256": RUNTIME_DIGEST_A, "bytes": 2},
            ]
        )
        self._assert_fails(
            build_env,
            "Observed non-converter wasm compilation inputs",
        )

    def test_only_one_expected_runtime_grammar_digest_fails_closed(self):
        self._assert_fails(
            _browser_build_env(runtime_expected=[RUNTIME_DIGEST_A]),
            "Browser binding record must carry exactly two distinct expected "
            "tree-sitter runtime/grammar wasm digests",
        )

    def test_duplicate_expected_runtime_grammar_digests_fail_closed(self):
        self._assert_fails(
            _browser_build_env(runtime_expected=[RUNTIME_DIGEST_A, RUNTIME_DIGEST_A]),
            "Browser binding record must carry exactly two distinct expected "
            "tree-sitter runtime/grammar wasm digests",
        )

    def test_unknown_wasm_compilation_input_fails_closed(self):
        build_env = _browser_build_env(compilation_count=5)
        self._assert_fails(
            build_env,
            "Browser binding record observed 5 wasm compilations; expected "
            "exactly the converter plus the runtime and grammar (3)",
        )

    def test_inconsistent_default_compilation_count_fails_closed(self):
        build_env = _browser_build_env(compilation_count=2)
        self._assert_fails(
            build_env,
            "Browser binding record observed 2 wasm compilations; expected "
            "exactly the converter plus the runtime and grammar (3)",
        )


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
