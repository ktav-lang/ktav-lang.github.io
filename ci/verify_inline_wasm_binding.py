"""Statically verify the inline converter's embedded wasm payload (data only).

Reads the staged/source-built `ktav.inline.js` as text, extracts every long
base64 string literal with a bounded regex, decodes each candidate as data,
and requires EXACTLY ONE candidate whose decoded bytes carry the WebAssembly
magic (`\0asm`) and are byte-identical to the source-built web
`ktav_bg.wasm`. No JavaScript is parsed beyond the base64 literal scan, no
embedded or downloaded code is ever executed or instantiated.

Fail-closed behavior:
  * missing/symlinked inputs -> failure;
  * zero wasm-magic base64 payloads (unsupported embedding format) -> failure
    (block the candidate pending review; no claim is made);
  * more than one wasm-magic payload (ambiguous embedding) -> failure;
  * payload bytes differing from the web wasm -> failure.

Output: a JSON record with identities only (sizes and SHA-256 digests, no
runner-local paths), written to OUT.json. Exits nonzero unless verified.
"""

import base64
import hashlib
import json
import sys
from pathlib import Path

# Bounded scan: only quote-delimited pure-base64 literals of at least 4 KiB
# (the wasm payload is hundreds of KiB; site JS literals never reach this).
MIN_BASE64_LENGTH = 4096
MAX_INLINE_BYTES = 64 << 20
BASE64_RE = r'"([A-Za-z0-9+/=]{%d,})"' % MIN_BASE64_LENGTH
WASM_MAGIC = b"\x00asm"


def compile_pattern():
    import re
    return re.compile(BASE64_RE)


def wasm_payload_candidates(inline_text):
    """Return every base64 literal that decodes (strictly) to bytes with the
    wasm magic. Decoding is data-only; failures are skipped."""
    candidates = []
    for match in compile_pattern().finditer(inline_text):
        try:
            raw = base64.b64decode(match.group(1), validate=True)
        except ValueError:
            continue
        if raw.startswith(WASM_MAGIC):
            candidates.append(raw)
    return candidates


def identity(raw):
    return {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def verify(inline_path, web_wasm_path):
    inline_path = Path(inline_path)
    web_wasm_path = Path(web_wasm_path)
    for label, path in (("inline JS", inline_path), ("web wasm", web_wasm_path)):
        if path.is_symlink() or not path.is_file():
            raise SystemExit(f"Inline wasm binding input is missing or symlinked: {label}")
    inline_raw = inline_path.read_bytes()
    if len(inline_raw) > MAX_INLINE_BYTES:
        raise SystemExit("Inline JS exceeds the static-scan size bound")
    try:
        inline_text = inline_raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise SystemExit(f"Inline JS is not valid UTF-8 for the static scan: {error}") from None

    candidates = wasm_payload_candidates(inline_text)
    if len(candidates) != 1:
        raise SystemExit(
            "Inline JS embedding format is not statically verifiable: expected exactly "
            f"one base64 wasm payload, found {len(candidates)}; blocking the candidate "
            "pending review (no identity claim is made)"
        )
    payload = candidates[0]
    web_wasm = web_wasm_path.read_bytes()
    record = {
        "verified": payload == web_wasm,
        "method": (
            "static base64-literal scan of the inline JS (data only, no code "
            "execution or wasm instantiation); the single wasm-magic payload "
            "must be byte-identical to the source-built web ktav_bg.wasm"
        ),
        "embedded_payload": identity(payload),
        "source_web_wasm": identity(web_wasm),
        "scan_bound_bytes": MAX_INLINE_BYTES,
    }
    if not record["verified"]:
        raise SystemExit(
            f"Inline JS embedded wasm payload {record['embedded_payload']['sha256']} "
            f"differs from the source-built web wasm {record['source_web_wasm']['sha256']}"
        )
    return record


def main(argv):
    if len(argv) != 4:
        raise SystemExit("usage: verify_inline_wasm_binding.py INLINE.js WEB_WASM OUT.json")
    record = verify(argv[1], argv[2])
    Path(argv[3]).write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv)
