"""CI-регрессии candidate grammar evidence binding (fail-closed inputs)."""

import importlib.util
from pathlib import Path
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location('grammar_evidence_candidate', Path(__file__).with_name('grammar-compiler-evidence-candidate.py'))
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

STABLE = MODULE.STABLE_MODULE


def inputs(full, repo='ktav-lang/tree-sitter-ktav'):
    return {'grammar': {'repo': repo, 'short': '7531133', 'full': full}}


class CandidateEvidenceBindingTests(unittest.TestCase):
    def test_resolved_candidate_source_is_accepted(self):
        full = '753113328b287e2293bb773ea947e71863329865'
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'inputs.json'
            path.write_text(__import__('json').dumps(inputs(full)), encoding='utf-8')
            self.assertEqual(MODULE.load_inputs(path), full)

    def test_stable_revision_missing_or_malformed_inputs_fail_closed(self):
        full = STABLE.SOURCE
        cases = [
            inputs(full),
            inputs('753113328b287e2293bb773ea947e71863329865', repo='ktav-lang/js'),
            {'js': {'repo': 'ktav-lang/js'}},
            {},
        ]
        for payload in cases:
            with tempfile.TemporaryDirectory() as temporary, self.subTest(payload=payload):
                path = Path(temporary) / 'inputs.json'
                path.write_text(__import__('json').dumps(payload), encoding='utf-8')
                with self.assertRaises(SystemExit):
                    MODULE.load_inputs(path)

    def test_short_or_nonhex_sha_fails_closed(self):
        for full in ['7531133', 'z' * 40, '9' * 41]:
            with tempfile.TemporaryDirectory() as temporary, self.subTest(full=full):
                path = Path(temporary) / 'inputs.json'
                path.write_text(__import__('json').dumps(inputs(full)), encoding='utf-8')
                with self.assertRaises(SystemExit):
                    MODULE.load_inputs(path)

    def test_stable_helper_defaults_are_untouched(self):
        self.assertEqual(STABLE.SOURCE, 'ca25876463583d54caf51d54bdd7bae27e599c5f')
        self.assertEqual(STABLE.BINARY, 'f7ba7e8aedd163a35ab1cfee681734ac1ce268dc65460640c75fd09113213b99')

    def test_stable_main_takes_optional_binding_without_changing_defaults(self):
        import inspect
        signature = inspect.signature(STABLE.main)
        self.assertEqual(signature.parameters['source'].default, STABLE.SOURCE)
        self.assertEqual(signature.parameters['binary'].default, STABLE.BINARY)

    def test_stable_read_requires_path_types(self):
        # The shared stable helper rejects raw strings (no is_symlink); the
        # candidate wrapper therefore must normalize CLI args to Path before
        # delegation. This pins the contract the normalization relies on.
        with self.assertRaises(AttributeError):
            STABLE.read('not-a-path', 16)

    def test_delegation_receives_normalized_path_types(self):
        # Static unit fixture for THIS module only: every side-effecting IO the
        # candidate main performs (inputs read, git rev-parse, nominal wasm
        # read, stable delegation) is stubbed so no real process runs and no
        # real file outside the fixture is touched. All stubs are restored.
        import json
        import pathlib
        import subprocess

        recorded = {}

        def fake_load_inputs(path):
            recorded['inputs'] = path
            return '753113328b287e2293bb773ea947e71863329865'

        def fake_check_output(argv, cwd, text):
            recorded['git_argv'] = list(argv)
            recorded['git_cwd'] = cwd
            recorded['git_text_kwarg'] = text
            return '753113328b287e2293bb773ea947e71863329865' + '\n'

        def fake_read(path, limit):
            recorded['read'] = (path, limit)
            return b'nominal-wasm-bytes'

        def fake_stable_main(grammar, nominal, sdk, evidence, source=None, binary=None):
            recorded['delegated'] = (grammar, nominal, sdk, evidence)
            recorded['delegated_kwargs'] = {'source': source, 'binary': binary}

        original_load = MODULE.load_inputs
        original_check_output = MODULE.subprocess.check_output
        original_read = MODULE.STABLE_MODULE.read
        original_main = MODULE.STABLE_MODULE.main
        with tempfile.TemporaryDirectory() as temporary:
            base = pathlib.Path(temporary)
            grammar = base / 'grammar'
            grammar.mkdir()
            sdk = base / 'sdk'
            sdk.mkdir()
            evidence = base / 'evidence'
            evidence.mkdir()
            nominal = base / 'nominal.wasm'
            nominal.write_bytes(b'nominal-wasm-bytes')
            inputs_json = base / 'inputs.json'
            inputs_json.write_text(json.dumps({'stub': True}), encoding='utf-8')

            MODULE.load_inputs = fake_load_inputs
            MODULE.subprocess.check_output = fake_check_output
            MODULE.STABLE_MODULE.read = fake_read
            MODULE.STABLE_MODULE.main = fake_stable_main
            try:
                # Deliberately pass strings: the candidate main must normalize
                # every CLI-style argument to pathlib.Path before delegation.
                MODULE.main(str(grammar), str(nominal), str(sdk), str(evidence), str(inputs_json))
            finally:
                MODULE.load_inputs = original_load
                MODULE.subprocess.check_output = original_check_output
                MODULE.STABLE_MODULE.read = original_read
                MODULE.STABLE_MODULE.main = original_main

        self.assertIs(MODULE.load_inputs, original_load)
        self.assertIs(MODULE.subprocess.check_output, original_check_output)
        self.assertIs(MODULE.STABLE_MODULE.read, original_read)
        self.assertIs(MODULE.STABLE_MODULE.main, original_main)
        self.assertIsInstance(recorded['inputs'], pathlib.Path)
        self.assertEqual(recorded['inputs'], inputs_json)
        # The real subprocess.run path was stubbed with the exact argv contract.
        self.assertEqual(recorded['git_argv'], ['git', 'rev-parse', 'HEAD'])
        self.assertEqual(recorded['git_cwd'], grammar)
        self.assertTrue(recorded['git_text_kwarg'])
        # The nominal read was stubbed, not executed against a missing file.
        self.assertEqual(recorded['read'][1], 16 * 1024 * 1024)
        self.assertIsInstance(recorded['read'][0], pathlib.Path)
        self.assertEqual(recorded['read'][0], nominal)
        # The stable helper receives pathlib.Path instances (isinstance, so
        # POSIX PosixPath / Windows WindowsPath both pass).
        self.assertEqual(recorded['delegated'], (grammar, nominal, sdk, evidence))
        for arg in recorded['delegated']:
            self.assertIsInstance(arg, pathlib.Path)
        self.assertEqual(
            recorded['delegated_kwargs'],
            {'source': '753113328b287e2293bb773ea947e71863329865', 'binary': __import__('hashlib').sha256(b'nominal-wasm-bytes').hexdigest()},
        )

    def test_non_string_non_path_argument_fails_closed(self):
        with self.assertRaises(SystemExit):
            MODULE.main(None, 'n', 's', 'e', 'i.json')


if __name__ == '__main__':
    unittest.main()
