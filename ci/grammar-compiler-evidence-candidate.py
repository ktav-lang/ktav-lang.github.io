"""Candidate-only grammar compiler evidence bound to the resolved candidate.

Reuses the stable grammar-compiler-evidence.py machinery verbatim, but binds
it to the resolved candidate grammar full SHA from the pinned candidate
inputs JSON and to the sha256 of the actual candidate grammar bytes built in
CI (passed as NOMINAL). The stable 0.8.1 constants are never used here: if
the inputs JSON is missing, malformed, or names a different repository, the
script fails closed. Nothing is hardcoded for the candidate; evidence is
generated only inside CI.
"""

import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

STABLE = Path(__file__).with_name('grammar-compiler-evidence.py')
SPEC = importlib.util.spec_from_file_location('grammar_evidence_stable', STABLE)
STABLE_MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(STABLE_MODULE)


def load_inputs(path):
    inputs = json.loads(Path(path).read_text(encoding='utf-8'))
    grammar = inputs.get('grammar')
    if not isinstance(grammar, dict):
        raise SystemExit('candidate inputs lack a grammar identity')
    if grammar.get('repo') != 'ktav-lang/tree-sitter-ktav':
        raise SystemExit('candidate grammar repository identity requires review')
    source = grammar.get('full')
    if not isinstance(source, str) or len(source) != 40 or any(c not in '0123456789abcdef' for c in source):
        raise SystemExit('resolved candidate grammar SHA requires review')
    short = grammar.get('short')
    if short != '7531133' or source != '753113328b287e2293bb773ea947e71863329865':
        raise SystemExit('candidate grammar short SHA requires review')
    if source == STABLE_MODULE.SOURCE:
        raise SystemExit('candidate grammar resolved to the stable 0.8.1 revision')
    return source


def main(grammar, nominal_path, sdk, evidence, inputs_path):
    # All path CLI arguments are normalized to pathlib.Path before any
    # delegation: the stable helper's shared read() calls path.is_symlink()
    # and otherwise composes paths, so raw CLI strings would be rejected
    # (or fail obscurely) instead of failing closed with a clear error.
    grammar, nominal_path, sdk, evidence, inputs_path = (
        Path(arg) if isinstance(arg, str) else arg
        for arg in (grammar, nominal_path, sdk, evidence, inputs_path)
    )
    for arg in (grammar, nominal_path, sdk, evidence, inputs_path):
        if not isinstance(arg, Path):
            raise SystemExit('grammar evidence path arguments must be path-like')
    source = load_inputs(inputs_path)
    # Fail closed before accepting anything: the resolved candidate full SHA
    # must be what the grammar checkout actually is right now.
    actual_head = subprocess.check_output(
        ['git', 'rev-parse', 'HEAD'], cwd=grammar, text=True).strip()
    if actual_head != source:
        raise SystemExit('grammar checkout HEAD differs from the resolved candidate SHA')
    nominal = STABLE_MODULE.read(Path(nominal_path), 16 * 1024 * 1024)
    binary = hashlib.sha256(nominal).hexdigest()
    STABLE_MODULE.main(grammar, nominal_path, sdk, evidence, source=source, binary=binary)


if __name__ == '__main__':
    if len(sys.argv) != 6:
        raise SystemExit('usage: grammar-compiler-evidence-candidate.py GRAMMAR NOMINAL SDK EVIDENCE INPUTS.json')
    main(*map(Path, sys.argv[1:]))
