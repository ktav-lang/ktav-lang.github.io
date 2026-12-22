"""Write the root THIRD_PARTY_NOTICES.txt for the built site.

Lists only staged files and fails when one is missing or empty.

usage: site_notices.py STAGE_DIR INPUTS.json
"""

import json
import sys
from pathlib import Path

KTAV_JS = "{repo} js commit {full}"
GRAMMAR = "{repo} tree-sitter grammar commit {full}"

def _sections(sdk_materials):
    return [
        (
            "Ktav 0.9.0 WASM and its Cargo dependencies:",
            [
                "vendor/ktav/LICENSE-MIT",
                "vendor/ktav/LICENSE-APACHE",
                "vendor/ktav/THIRD_PARTY_NOTICES.txt",
            ],
        ),
        (
            "Ktav tree-sitter grammar 0.9.0 WASM:",
            [
                "vendor/tree-sitter/ktav-LICENSE-MIT",
                "vendor/tree-sitter/ktav-LICENSE-APACHE",
            ],
        ),
        (
            "web-tree-sitter 0.26.8 runtime, its Unicode ICU headers and its "
            "Emscripten 4.0.15 SDK inputs (musl, dlmalloc, compiler-rt):",
            [
                "vendor/tree-sitter/web-tree-sitter.LICENSE",
                "vendor/tree-sitter/icu/LICENSE",
                "vendor/tree-sitter/icu/utf8.h",
                "vendor/tree-sitter/icu/utf16.h",
                "vendor/tree-sitter/icu/umachine.h",
                "provenance/tree-sitter-icu.json",
                "provenance/tree-sitter-runtime-sdk.json",
                "provenance/runtime-provenance.txt",
                *sdk_materials,
            ],
        ),
        (
            "Rust 1.99.1 standard library (toolchain notices):",
            [
                "vendor/rust-std/COPYRIGHT-library.html",
                "vendor/rust-std/COPYRIGHT",
                "vendor/rust-std/LICENSE-MIT",
                "vendor/rust-std/LICENSE-APACHE",
            ],
        ),
        (
            "npm components in assets/bundle.js, js-yaml 4.1.0, Tailwind CSS 3.4.19 "
            "and smol-toml 1.3.1 (license in the file header):",
            [
                "vendor/npm/THIRD_PARTY_NOTICES.txt",
                "vendor/js-yaml.LICENSE",
                "vendor/tailwindcss.LICENSE",
                "vendor/smol-toml.mjs",
            ],
        ),
        (
            "Site:",
            [
                "LICENSE-MIT",
                "LICENSE-APACHE",
            ],
        ),
    ]


def main(argv):
    if len(argv) != 3:
        raise SystemExit("usage: site_notices.py STAGE_DIR INPUTS.json")
    stage = Path(argv[1])
    inputs = json.loads(Path(argv[2]).read_text(encoding="utf-8"))

    # The runtime-sdk originals must be enumerated from the staged profile
    # itself so the notice matches exactly what the profile references and
    # what was staged; any drift fails closed below.
    sdk_profile = "provenance/tree-sitter-runtime-sdk.json"
    sdk_materials = [
        item["path"]
        for item in json.loads((stage / sdk_profile).read_text(encoding="utf-8"))["materials"]
    ]
    sections = _sections(sdk_materials)

    lines = [
        "Third-party licenses and notices",
        "",
        "The site bundles or serves the following components. Paths are relative "
        "to the site root. The listed notices do not by themselves establish "
        "complete legal compliance; toolchain runtime and generated-code "
        "obligations require review.",
        "",
        f"Source commits: ktav-js {inputs['js']['full']} "
        f"({inputs['js']['repo']}), grammar {inputs['grammar']['full']} "
        f"({inputs['grammar']['repo']}), core {inputs['core']['full']}, "
        f"spec {inputs['spec']['full']}.",
        "",
    ]
    for heading, rels in sections:
        lines.append(heading)
        for rel in rels:
            target = stage / rel
            if not target.is_file():
                raise SystemExit(f"notice lists a file not staged: {rel}")
            if target.stat().st_size == 0:
                raise SystemExit(f"notice lists an empty file: {rel}")
            lines.append(f"  {rel}")
        lines.append("")

    out = stage / "THIRD_PARTY_NOTICES.txt"
    out.write_text("\n".join(lines), encoding="utf-8")
    if not out.read_text(encoding="utf-8").strip():
        raise SystemExit("root notice is empty")


if __name__ == "__main__":
    main(sys.argv)
