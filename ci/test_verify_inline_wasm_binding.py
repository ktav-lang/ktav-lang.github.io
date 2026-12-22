"""CI regressions for the static inline wasm embedding verifier.

Pure data-only fixtures: a fake inline JS embedding a base64 wasm payload;
no code execution, no filesystem outside temp dirs.
"""

import base64
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import verify_inline_wasm_binding

WASM = b"\x00asm\x01\x00\x00\x00" + b"p" * 4096 + b"payload-bytes\n"
OTHER_WASM = b"\x00asm\x01\x00\x00\x00" + b"q" * 4096 + b"different-bytes\n"


def inline_js(*payloads):
    literals = ", ".join(
        '"' + base64.b64encode(payload).decode() + '"' for payload in payloads
    )
    # Fixture text only: the verifier scans base64 string literals as data;
    # nothing here is ever executed.
    return "// data literal (never executed here)\nconst wasmChunks = [%s];\n" % literals


class VerifyInlineWasmBindingTest(unittest.TestCase):
    def verify(self, inline_text, wasm=WASM):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            inline = tmp / "ktav.inline.js"
            web = tmp / "ktav_bg.wasm"
            inline.write_text(inline_text, encoding="utf-8")
            web.write_bytes(wasm)
            return verify_inline_wasm_binding.verify(inline, web)

    def test_single_matching_payload_is_verified(self):
        record = self.verify(inline_js(WASM))
        self.assertTrue(record["verified"])
        self.assertEqual(
            record["embedded_payload"]["sha256"], hashlib.sha256(WASM).hexdigest()
        )
        self.assertEqual(record["embedded_payload"], record["source_web_wasm"])
        self.assertNotIn("/", str(record))
        self.assertNotIn("\\", str(record))

    def test_mismatched_payload_fails_closed(self):
        with self.assertRaises(SystemExit):
            self.verify(inline_js(OTHER_WASM))

    def test_missing_payload_fails_closed(self):
        with self.assertRaises(SystemExit):
            self.verify("const x = 'no base64 wasm here';\n")

    def test_ambiguous_payloads_fail_closed(self):
        with self.assertRaises(SystemExit):
            self.verify(inline_js(WASM, WASM))

    def test_short_non_wasm_literals_are_ignored(self):
        record = self.verify(
            'const small = "' + base64.b64encode(b"tiny").decode() + '";\n'
            + inline_js(WASM)
        )
        self.assertTrue(record["verified"])

    def test_non_base64_literal_is_skipped(self):
        record = self.verify(
            'const prose = "' + "A" * 8192 + '";\n' + inline_js(WASM)
        )
        self.assertTrue(record["verified"])

    def test_missing_or_symlinked_inputs_fail_closed(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            web = tmp / "ktav_bg.wasm"
            web.write_bytes(WASM)
            missing = tmp / "absent.js"
            with self.assertRaises(SystemExit):
                verify_inline_wasm_binding.verify(missing, web)
            link = tmp / "link.js"
            try:
                link.symlink_to(web)
                with self.assertRaises(SystemExit):
                    verify_inline_wasm_binding.verify(link, web)
            except OSError:
                self.skipTest("symlinks unavailable on this filesystem")


if __name__ == "__main__":
    unittest.main()
