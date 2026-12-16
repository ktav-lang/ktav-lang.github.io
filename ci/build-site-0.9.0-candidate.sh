#!/usr/bin/env bash
set -euo pipefail

root="$GITHUB_WORKSPACE"
js="$root/_sources/ktav-js"
grammar="$root/_sources/tree-sitter-ktav"
run_id=49731997870
artifact_name=native-npm-release-packages

# --- Credentials are restricted to the two gh artifact-metadata calls below.
# The token is captured here and immediately unset from the environment so
# that every npm, Node, cargo, wasm-pack, project-build and browser process
# in this script runs without any GitHub credential (the browser process in
# particular never sees one). --------------------------------------------
candidate_token="${GH_TOKEN:-}"
unset GH_TOKEN GITHUB_TOKEN
gh_api() { GH_TOKEN="$candidate_token" gh api "$@"; }

# --- Accepted JS candidate run artifact: download into a fresh empty
# directory, verify and extract separately; the archive is used as
# comparison data only (parse/copy/hash) and nothing inside it is ever
# executed or imported. The candidate converter/WASM is built in CI from
# the pinned checked-out JS source and compared against the producer
# tarball bytes. ---------------------------------------------------------
inputs="$RUNNER_TEMP/candidate-inputs.json"
test -s "$inputs"
artifact_report="$RUNNER_TEMP/candidate-artifact.json"
artifact_dir="$(mktemp -d "$RUNNER_TEMP/candidate-artifact-download.XXXXXX")"
artifact_ext="$(mktemp -d "$RUNNER_TEMP/candidate-artifact-extract.XXXXXX")"
gh_api "repos/ktav-lang/js/actions/runs/$run_id/artifacts?per_page=100" --jq ".artifacts[] | select(.name == \"$artifact_name\") | .id" > "$RUNNER_TEMP/candidate-artifact-id.txt"
artifact_id="$(cat "$RUNNER_TEMP/candidate-artifact-id.txt")"
test "$artifact_id" = 16969066547
GH_TOKEN="$candidate_token" gh api "repos/ktav-lang/js/actions/artifacts/$artifact_id/zip" > "$artifact_dir/artifact.zip"
printf '%s  %s\n' 7be3b39a70dfc71b0a5886fd94da97362f5c3239aeed37747207eedbdbb7a229 "$artifact_dir/artifact.zip" | sha256sum -c -

core_full="$(python3 -I -c 'import json,sys;print(json.load(open(sys.argv[1]))["core"]["full"])' "$inputs")"
spec_full="$(python3 -I -c 'import json,sys;print(json.load(open(sys.argv[1]))["spec"]["full"])' "$inputs")"
spec_gitlink=e946fa0a2c4fbc0529c4f47c6f0ee516c0216a76
corpus_tree=a6dd5b4cb5cfcebcd117499f4f628e987ee9b77e
test "$spec_full" = "$spec_gitlink"
test "$(git -C "$js" rev-parse HEAD:spec)" = "$spec_gitlink"
test "$(git -C "$js/spec" rev-parse HEAD)" = "$spec_gitlink"
test "$(git -C "$js/spec" rev-parse HEAD:versions/0.9/tests)" = "$corpus_tree"
# --- Capture the committed candidate JS package-lock.json before any npm
# operation can mutate it; fail closed when it is missing or empty. ----------
js_package_lock="$RUNNER_TEMP/candidate-js-package-lock.json"
test -f "$js/package-lock.json" || { printf 'Pinned candidate JS checkout has no committed package-lock.json\n' >&2; exit 1; }
test -s "$js/package-lock.json" || { printf 'Pinned candidate JS package-lock.json is empty\n' >&2; exit 1; }
cp "$js/package-lock.json" "$js_package_lock"

# --- Capture the committed Cargo.lock BEFORE any source build (and before
# cargo fetch). The independent rebuild runs with --locked, but Cargo.lock
# may still be rewritten by tooling; both builds are followed by a fail-closed
# identity check and a git diff against the checkout. The PRE-BUILD bytes are
# the source lock used for provenance. ---------------------------------------
js_cargo_lock_prebuild="$RUNNER_TEMP/candidate-js-cargo-lock-prebuild.lock"
cp "$js/Cargo.lock" "$js_cargo_lock_prebuild"
test -s "$js_cargo_lock_prebuild"

# --- Parse the committed pre-build Cargo.lock (read-only, python -I): the
# Проверяем отдельно ревизию выпуска и пакет из реестра.
python3 -I - "$js/Cargo.toml" "$js_cargo_lock_prebuild" "$core_full" <<'PYEOF'
import sys, tomllib
from pathlib import Path
manifest, lock, rev = sys.argv[1:]
dep = tomllib.loads(Path(manifest).read_text())['workspace']['dependencies']['ktav']
if dep != {'version': '0.9.*'} or rev != '125daa50887cd38426ab504c6886588b5a9a1bc5':
    sys.exit('ktav release or dependency differs')
entries = [p for p in tomllib.loads(Path(lock).read_text())['package'] if p['name'] == 'ktav']
if len(entries) != 1 or entries[0].get('version') != '0.9.0' or entries[0].get('source') != 'registry+https://github.com/rust-lang/crates.io-index' or entries[0].get('checksum') != '5ed1219a040fa93ca1071085fd6660c94912fa911de7125ae01e2a1ca8f51257':
    sys.exit('locked ktav source or checksum differs')
PYEOF

# --- Build tools sanity (same pinned versions as the 0.8.1 pipeline). ------
(cd "$root" && node --test ci/check-tree-sitter-icu.test.mjs)
(cd "$root" && python3 -I -m unittest discover -s ci -p 'test_candidate*.py' -v)
(cd "$root" && python3 -I -m unittest discover -s ci -p 'test_inspect_candidate_artifact.py' -v)
(cd "$root" && python3 -I -m unittest discover -s ci -p 'test_verify_inline_wasm_binding.py' -v)

# --- Candidate licenses/dependency evidence from pinned sources. -----------
(cd "$root" && node --test ci/check-js-tool-licenses.test.mjs)
(cd "$root" && node ci/check-js-tool-licenses.mjs --offline "$js")
# Нативные заглушки релиза не входят в инструменты сборки WASM.
tools="$(mktemp -d "$RUNNER_TEMP/site-js-tools.XXXXXX")"
python3 -I - "$js" "$tools" <<'PYTOOLS'
import json, sys
from pathlib import Path
source, tools = map(Path, sys.argv[1:])
package = json.loads((source / 'package.json').read_bytes())
lock = json.loads((source / 'package-lock.json').read_bytes())
platforms = {'@ktav-lang/js-' + rid: '0.9.0' for rid in (
    'darwin-arm64', 'darwin-x64', 'linux-arm64-gnu', 'linux-x64-gnu',
    'linux-arm64-musl', 'linux-x64-musl', 'win32-arm64-msvc', 'win32-x64-msvc',
)}
for root in (package, lock['packages']['']):
    if root.pop('optionalDependencies') != platforms:
        sys.exit('Unexpected optional dependencies in JS release')
for name in platforms:
    if lock['packages'].pop('node_modules/' + name) != {'optional': True}:
        sys.exit('Expected only the reviewed platform placeholders')
for name, data in [('package.json', package), ('package-lock.json', lock)]:
    (tools / name).write_text(json.dumps(data), encoding='utf-8')
PYTOOLS
(cd "$tools" && npm ci --ignore-scripts)
test ! -e "$js/node_modules"
mv "$tools/node_modules" "$js/node_modules"
cmp "$js/package-lock.json" "$js_package_lock"
(cd "$js" && cargo fetch --locked)

# --- Cargo lock enforcement (finding: a plain `npm run build:wasm` cannot
# prove the Cargo invocations ran with --locked). A thin `cargo` wrapper is
# placed FIRST on PATH for the JS-checkout build only: it records every
# INTERCEPTED Cargo argv vector as evidence and applies an EXPLICIT allowlist:
#   * lockable mutating subcommands: `build` only â€” a global `--locked` is
#     inserted directly after the subcommand;
#   * read-only probes that must pass through UNCHANGED (they do not mutate
#     Cargo.lock and do not all accept `--locked`): `--version`/`-V`/`-h`/
#     `help`/`--list` and the `metadata`/`locate-project` probes invoked by
#     wasm-pack or repository tooling;
#   * every other subcommand (mutating or unknown) is REJECTED: fail closed
#     on any unsupported mutating operation.
# Note the recorded evidence establishes what was observed THROUGH this
# wrapper only; it does not claim that no other cargo invocation existed
# outside the wrapper. Nothing in the JS checkout itself is modified. ------
wrapper_dir="$(mktemp -d "$RUNNER_TEMP/cargo-lock-wrapper.XXXXXX")"
real_cargo="$(command -v cargo)"
test -n "$real_cargo"
test -x "$real_cargo"
cat > "$wrapper_dir/cargo" <<'CARGO_WRAPPER'
#!/usr/bin/env bash
set -euo pipefail
log="${CARGO_LOCK_WRAPPER_LOG:?}"
real="${CARGO_LOCK_WRAPPER_REAL_CARGO:?}"
enc() { printf '%s' "$1" | jq -Rs .; }
if test "$#" -eq 0; then
  printf '{"kind":"rejected","reason":"cargo invoked with no arguments"}\n' >> "$log"
  exit 64
fi
argv_json=""
for a in "$@"; do argv_json="$argv_json$(enc "$a"),"; done
argv_json="[${argv_json%,}]"
sub="$1"
case "$sub" in
  --version|-V|-h|help|--list|metadata|locate-project)
    printf '{"kind":"probe","argv":%s}\n' "$argv_json" >> "$log"
    exec "$real" "$@";;
  build)
    exec_json="[\"cargo\",$(enc "$sub"),\"--locked\""
    for a in "${@:2}"; do exec_json="$exec_json,$(enc "$a")"; done
    exec_json="$exec_json]"
    printf '{"kind":"locked","argv":%s,"executed_argv":%s}\n' "$argv_json" "$exec_json" >> "$log"
    exec "$real" "$sub" --locked "${@:2}";;
  *)
    printf '{"kind":"rejected","reason":"unsupported cargo subcommand: only build is an allowlisted lockable mutation","argv":%s}\n' "$argv_json" >> "$log"
    exit 64;;
esac
CARGO_WRAPPER
chmod 0755 "$wrapper_dir/cargo"

# Run `npm run build:wasm` in the JS checkout with each Cargo invocation
# routed through the wrapper (only intercepted invocations are covered; a
# bypass outside the wrapped PATH cannot be ruled out); then, immediately
# after THIS build (not only after both), prove the committed Cargo.lock is
# byte-identical to its pre-build capture and unchanged against git. Fails
# closed when no locked Cargo build actually ran.
run_locked_build_wasm() {
  local log="$1"
  rm -f "$log"
  (cd "$js" && CARGO_LOCK_WRAPPER_LOG="$log" \
    CARGO_LOCK_WRAPPER_REAL_CARGO="$real_cargo" PATH="$wrapper_dir:$PATH" \
    npm run build:wasm)
  test -s "$log" || { printf 'No Cargo invocation was recorded through the lock wrapper\n' >&2; exit 1; }
  if ! jq -es 'all(.[]; .kind == "locked" or .kind == "probe")' "$log" > /dev/null; then
    printf 'Cargo wrapper recorded a rejected (non-allowlisted) invocation:\n' >&2
    cat "$log" >&2
    exit 1
  fi
  if ! jq -es 'any(.[]; .kind == "locked" and .argv[0] == "build" and .executed_argv[2] == "--locked")' "$log" > /dev/null; then
    printf 'No locked cargo build invocation (with an inserted --locked) was recorded; wasm build cannot be proven locked\n' >&2
    cat "$log" >&2
    exit 1
  fi
  cmp "$js_cargo_lock_prebuild" "$js/Cargo.lock"
  git -C "$js" diff --exit-code -- Cargo.lock
}

# --- Build the actual converter/WASM from the pinned candidate JS source
# with the pinned toolchain; the downloaded artifact is NOT executed. -------
# Reproduce the producer's notice overlay before either independent build.
export KTAV_SOURCE_REF=5d88cf9bb3b40b1a045cfdbff7ebed31c5b09860
notice_dir="$RUNNER_TEMP/candidate-js-wasm-notices"
(cd "$js" && python3 scripts/prepare_js_notices.py "$notice_dir")
export KTAV_NATIVE_NOTICES="$notice_dir/NOTICE.json.gz"
# Python/zlib versions can emit different OS bytes for gzip.compress(mtime=0).
python3 -I - "$notice_dir" <<'PYGZIP'
import gzip, hashlib, sys
from pathlib import Path
root = Path(sys.argv[1])
raw = (root / 'NOTICE.json').read_bytes()
path = root / 'NOTICE.json.gz'
encoded = path.read_bytes()
if hashlib.sha256(raw).hexdigest() != 'aad1a71e84e6416362ff43a13bf4966b29a6afcfe5982c1946b49a1b2a230b02' or gzip.decompress(encoded) != raw:
    sys.exit('Generated notice content differs from the accepted producer notice')
canonical = encoded[:9] + bytes([255]) + encoded[10:]
if hashlib.sha256(canonical).hexdigest() != '198f9f728a302009e9058a7ae102e0dceac8999fed15b391e4dcf151c53febf8':
    sys.exit('Generated notice compression differs beyond the gzip OS byte')
path.write_bytes(canonical)
PYGZIP
python3 -I - "$js/scripts/build-wasm.mjs" <<'PYOVERLAY'
from pathlib import Path
import sys
script = Path(sys.argv[1])
newline = bytes([10])
first, body = script.read_bytes().split(newline, 1)
anchor = b"buildWebInline();"
if first != b"#!/usr/bin/env node" or body.count(anchor) != 1:
    sys.exit("unexpected producer build script")
hook = b'for (const subdir of ["web", "bundler"]) addNoticeFile(resolve(outRoot, subdir, "ktav_bg.wasm"), process.env.KTAV_NATIVE_NOTICES);'
notice_import = b'import { addNoticeFile } from "./wasm-notice-resource.mjs";'
script.write_bytes(newline.join((first, notice_import, body.replace(anchor, hook + newline * 2 + anchor))))
PYOVERLAY
wrapper_log_1="$RUNNER_TEMP/candidate-cargo-wrapper-build1.jsonl"
run_locked_build_wasm "$wrapper_log_1"
built_web_wasm="$js/dist/wasm/web/ktav_bg.wasm"
built_bundler_wasm="$js/dist/wasm/bundler/ktav_bg.wasm"
built_inline="$js/dist/wasm/web/ktav.inline.js"
test -s "$built_web_wasm"
test -s "$built_bundler_wasm"
test -s "$built_inline"
# Determinism check: a second build from the same pinned inputs must
# reproduce the web wasm, the bundler wasm AND the generated inline JS
# byte for byte (all three are compared; any drift fails closed).
# (The per-build Cargo.lock proof already ran inside run_locked_build_wasm;
# the checks below restate the final state explicitly.) ---------------------
cp "$built_web_wasm" "$RUNNER_TEMP/candidate-first-web.wasm"
cp "$built_bundler_wasm" "$RUNNER_TEMP/candidate-first-bundler.wasm"
cp "$built_inline" "$RUNNER_TEMP/candidate-first-inline.js"
wrapper_log_2="$RUNNER_TEMP/candidate-cargo-wrapper-build2.jsonl"
run_locked_build_wasm "$wrapper_log_2"
cmp "$RUNNER_TEMP/candidate-first-web.wasm" "$built_web_wasm"
cmp "$RUNNER_TEMP/candidate-first-bundler.wasm" "$built_bundler_wasm"
cmp "$RUNNER_TEMP/candidate-first-inline.js" "$built_inline"
# The lock graph must be byte-identical across both builds even though they
# run with --locked: fail closed on drift, then confirm via git that the
# checked-out Cargo.lock matches its committed state.
cmp "$js_cargo_lock_prebuild" "$js/Cargo.lock"
git -C "$js" diff --exit-code -- Cargo.lock

# --- Inspect the accepted nine-package artifact as data: hash every zip
# member, parse the native manifest, select the main package tarball by the
# identity of the pinned source build, and extract only that tarball's
# legal files, package manifest and wasm entries. The source package
# manifest comparison is retained here. -------------------------------------
python3 -I - "$js/package.json" "$RUNNER_TEMP/candidate-expected-package.json" <<'EOF'
import json, sys
source = json.load(open(sys.argv[1], encoding="utf-8"))
json.dump({"name": source["name"], "version": source["version"]}, open(sys.argv[2], "w", encoding="utf-8"))
EOF
python3 -I "$root/ci/inspect_candidate_artifact.py" "$artifact_dir/artifact.zip" \
  "$artifact_ext/tarball" "$inputs" "$artifact_report" \
  "$RUNNER_TEMP/candidate-expected-package.json" "$js/package.json"

# --- Byte comparison: the source-built converter WASM must exactly match
# the accepted main tarball's wasm entries (comparison data only). The
# inspector wrote exactly these two selected members verbatim into the
# tarball dir (write_tar_member_bytes, data only), and the recorded
# identities are the extracted bytes. The wasm is compared as data, never
# instantiated. -------------------------------------------------------------
web_member="$(python3 -I -c 'import json,sys;r=json.load(open(sys.argv[1]));print(r["tarball"]["wasm_members"]["web"])' "$artifact_report")"

# --- Sanitized lock-wrapper evidence (finding 3): summarize each build's
# recorded Cargo argv vectors with runner/workspace-local paths scrubbed, so
# the provenance artifact carries wrapped-command proof without private
# paths. Fails closed if any entry is missing, rejected, lacks a locked cargo
# build with an inserted --locked, or carries a probe outside the read-only
# allowlist. ------------------------------------------------------------
for build_number in 1 2; do
  log_var="wrapper_log_$build_number"
  python3 -I - "${!log_var}" "$RUNNER_TEMP/candidate-cargo-wrapper-build$build_number-count.json" \
    "$RUNNER_TEMP" "$root" "$js" "$grammar" <<'PYEOF'
import json, sys
log_path, out_path, runner_temp, root, js, grammar = sys.argv[1:]
entries = []
with open(log_path, encoding="utf-8") as handle:
    for line in handle:
        line = line.strip()
        if line:
            entries.append(json.loads(line))

def scrub(value):
    if isinstance(value, str):
        text = value
        for private, label in ((runner_temp, "<runner-temp>"), (root, "<workspace>"), (js, "<ktav-js-checkout>"), (grammar, "<grammar-checkout>")):
            if private and private != "/":
                text = text.replace(private, label)
        return text
    if isinstance(value, list):
        return [scrub(item) for item in value]
    return value

if not entries:
    sys.exit("cargo wrapper log is empty")
for entry in entries:
    if entry.get("kind") not in ("locked", "probe"):
        sys.exit("cargo wrapper recorded a rejected invocation: " + json.dumps(entry))
locked = [entry for entry in entries if entry.get("kind") == "locked"]
if not any(
    entry.get("argv", [None, ""])[0] == "build"
    and entry.get("executed_argv", [None, None, ""])[2] == "--locked"
    for entry in locked
):
    sys.exit("no locked cargo build invocation with an inserted --locked was recorded")
allowed_probes = {"--version", "-V", "-h", "help", "--list", "metadata", "locate-project"}
for entry in entries:
    if entry.get("kind") == "probe" and entry.get("argv", [None, ""])[0] not in allowed_probes:
        sys.exit("cargo wrapper recorded a probe outside the read-only allowlist: " + json.dumps(entry))
summary = {
    "invocations": len(entries),
    "locked_invocations": len(locked),
    "probe_invocations": len(entries) - len(locked),
    "executed_argv_vectors": [scrub(entry.get("executed_argv", entry.get("argv"))) for entry in entries],
    "locked_subcommands": sorted({entry.get("argv", [None, ""])[0] for entry in locked}),
}
json.dump(summary, open(out_path, "w", encoding="utf-8"), indent=2, sort_keys=True)
open(out_path, "a", encoding="utf-8").write("\n")
PYEOF
done
bundler_member="$(python3 -I -c 'import json,sys;r=json.load(open(sys.argv[1]));print(r["tarball"]["wasm_members"]["bundler"])' "$artifact_report")"
cmp "$built_web_wasm" "$artifact_ext/tarball/$web_member"
cmp "$built_bundler_wasm" "$artifact_ext/tarball/$bundler_member"

# --- Candidate grammar wasm built twice from the pinned grammar commit. ----
grammar_epoch="$(git -C "$grammar" log -1 --format=%ct HEAD)"
build_grammar() (
  cd "$grammar"
  SOURCE_DATE_EPOCH="$grammar_epoch" tree-sitter build --wasm -o "$RUNNER_TEMP/candidate-grammar.wasm"
)
build_grammar
mv "$RUNNER_TEMP/candidate-grammar.wasm" "$RUNNER_TEMP/candidate-grammar-first.wasm"
build_grammar
cmp "$RUNNER_TEMP/candidate-grammar-first.wasm" "$RUNNER_TEMP/candidate-grammar.wasm"
(cd "$root" && python3 -I -m unittest discover -s ci -p 'test_grammar_compiler_evidence*.py' -v)
evidence="$RUNNER_TEMP/grammar-compiler-evidence"
# Candidate-only evidence: binds to the resolved candidate grammar full SHA
# from the pinned inputs and to the sha256 of the actual candidate bytes.
SOURCE_DATE_EPOCH="$grammar_epoch" python3 -I "$root/ci/grammar-compiler-evidence-candidate.py" "$grammar" \
  "$RUNNER_TEMP/candidate-grammar.wasm" "$TREE_SITTER_WASI_SDK_PATH" "$evidence" "$inputs"

# --- Candidate dependency license notices (candidate Cargo graph). ---------
# The stable provenance/about.toml clarifies ktav-wasm against the stable JS
# commit; the candidate notices must identify the pinned candidate JS source,
# so generate a throwaway config replacing only the override commit.
stable_commit=562deb3fde092d63a78f359be095e5079929d0d1
js_full="$(python3 -I -c 'import json,sys;print(json.load(open(sys.argv[1]))["js"]["full"])' "$inputs")"
candidate_about="$(mktemp "$RUNNER_TEMP/candidate-about.XXXXXX.toml")"
sed "s/$stable_commit/$js_full/" "$root/provenance/about.toml" > "$candidate_about"
if grep -Fq "$stable_commit" "$candidate_about" || ! grep -Fq "override-git-commit = \"$js_full\"" "$candidate_about"; then
  printf '%s\n' 'Candidate about.toml override commit was not replaced' >&2
  exit 1
fi
ktav_notices="$(mktemp "$RUNNER_TEMP/candidate-ktav-notices.XXXXXX")"
(cd "$js" && cargo about generate --config "$candidate_about" --manifest-path crates/wasm/Cargo.toml --locked --target wasm32-unknown-unknown "$root/provenance/notices.hbs") > "$ktav_notices"
test -s "$ktav_notices"
if grep -Fq '<year> <copyright holders>' "$ktav_notices"; then
  printf '%s\n' 'Candidate notice contains an unresolved copyright placeholder' >&2
  exit 1
fi
# Rust toolchain/standard-library coverage: the wasm build's cargo-about
# graph must include the Rust std (LLVM-exception) licensing; record its
# presence as supplementary. Actual provenance is established below against
# the pinned rustc sysroot, not by this grep.
rust_std_present=no
if grep -qi 'LLVM-exception' "$ktav_notices"; then rust_std_present=yes; fi

# --- Rust standard-library legal provenance (fail-closed): capture the
# actual pinned rustc sysroot, require the std COPYRIGHT-library.html there,
# and compare its exact bytes to the vendored copy from this site repo
# (stable 0.8.1 toolchain source). This establishes standard-library legal
# coverage only; it is separate from the Cargo dependency graph and from the
# producer run's unverified lock usage. --------------------------------------
rustc_sysroot="$(rustc --print sysroot)"
test -n "$rustc_sysroot"
rust_std_sysroot_copy="$rustc_sysroot/share/doc/rust/COPYRIGHT-library.html"
test -f "$rust_std_sysroot_copy" || { printf 'rustc sysroot lacks share/doc/rust/COPYRIGHT-library.html\n' >&2; exit 1; }
cmp "$rust_std_sysroot_copy" "$notice_dir/COPYRIGHT-library.html"
rust_commit=58cf8f9c35b355199727627d07ae34a4e2846d67
rustc -vV | grep -Fx "commit-hash: $rust_commit" >/dev/null
rust_legal="$(mktemp -d "$RUNNER_TEMP/candidate-rust-legal.XXXXXX")"
cp "$rust_std_sysroot_copy" "$rust_legal/COPYRIGHT-library.html"
while read -r name blob; do
  download="$(mktemp -d "$RUNNER_TEMP/rust-original.XXXXXX")"
  curl -fsSL "https://raw.githubusercontent.com/rust-lang/rust/$rust_commit/$name" -o "$download/$name"
  test "$(git hash-object --no-filters "$download/$name")" = "$blob" || { printf 'Rust legal blob differs: %s
' "$name" >&2; exit 1; }
  cp "$download/$name" "$rust_legal/$name"
done <<'RUST_LEGAL'
COPYRIGHT 4dad74f234eaaaa3c311ca031216e16fc9c4e940
LICENSE-MIT a2070c4be7acd5316f8d0357ca3c12419a2f3c62
LICENSE-APACHE 1b5ec8b78e237b5c3b3d812a7c0a6589d0f7161d
RUST_LEGAL

# --- Candidate runtime provenance: the shipped browser bundle reuses the
# vendored stable web-tree-sitter bytes only if they exactly match the
# pinned 0.26.8 provenance (profile bytes, npm lock identity, runtime sha256).
# Any difference fails closed here; a different candidate runtime would need
# its own CI evidence generation, which this pipeline does not assume.
(cd "$root" && node ci/check-tree-sitter-icu.mjs "$root") > "$RUNNER_TEMP/candidate-runtime-identity.json"
python3 -I - <<'EOF'
import json, hashlib, os, sys
root = os.environ['GITHUB_WORKSPACE']
identity = json.load(open(os.environ['RUNNER_TEMP'] + '/candidate-runtime-identity.json'))
profile = json.load(open(root + '/provenance/tree-sitter-icu.json'))
if identity['runtime_sha256'] != profile['runtime_sha256'] or profile['runtime_version'] != '0.26.8':
    sys.exit('candidate runtime identity differs from pinned provenance; refusing to copy unverified bytes')
raw = open(root + '/vendor/tree-sitter/web-tree-sitter.wasm', 'rb').read()
if hashlib.sha256(raw).hexdigest() != profile['runtime_sha256']:
    sys.exit('shipped candidate runtime bytes differ from pinned provenance digest')
EOF

# --- Assemble the candidate stage in a scratch tree (public bytes untouched).
stage="$(mktemp -d "$RUNNER_TEMP/site-0.9.0-candidate.XXXXXX")"
build="$(mktemp -d "$RUNNER_TEMP/candidate-build.XXXXXX")"
mkdir -p "$build/assets" "$build/vendor/ktav" "$build/vendor/tree-sitter" \
  "$stage/assets" "$stage/vendor/ktav" "$stage/vendor/npm" "$stage/vendor/tree-sitter/icu" \
  "$stage/vendor/rust-std" "$stage/provenance"

cp "$root/assets/styles.css" "$root/assets/tailwind.css" "$root/assets/favicon.svg" \
  "$root/assets/app.js" "$root/assets/converter.js" "$root/assets/cm-editor.js" \
  "$root/assets/cm-ktav.js" "$build/assets/"
cp "$root/vendor/js-yaml.mjs" "$root/vendor/smol-toml.mjs" "$build/vendor/"
cp "$grammar/queries/highlights.scm" "$build/vendor/tree-sitter/highlights.scm"
cp "$root/vendor/tree-sitter/web-tree-sitter.wasm" "$build/vendor/tree-sitter/"
# Ship the SOURCE-BUILT inline converter (never anything extracted from the
# downloaded artifact).
cp "$built_inline" "$build/vendor/ktav/ktav.inline.js"
# --- Static inline-binding proof (data only): the staged inline JS must
# embed exactly the source-built web wasm payload. This also binds the
# shipped inline to the producer artifact's web wasm entry, because the
# source-built web wasm is byte-compared against that entry below. ---------
python3 -I "$root/ci/verify_inline_wasm_binding.py" "$build/vendor/ktav/ktav.inline.js" \
  "$built_web_wasm" "$RUNNER_TEMP/candidate-inline-wasm-binding.json"
test -s "$RUNNER_TEMP/candidate-inline-wasm-binding.json"
cp "$grammar/LICENSE-MIT" "$build/vendor/tree-sitter/ktav-LICENSE-MIT"
cp "$grammar/LICENSE-APACHE" "$build/vendor/tree-sitter/ktav-LICENSE-APACHE"
cp "$js/LICENSE-MIT" "$build/vendor/ktav/LICENSE-MIT"
cp "$js/LICENSE-APACHE" "$build/vendor/ktav/LICENSE-APACHE"
cp "$RUNNER_TEMP/candidate-grammar.wasm" "$build/vendor/tree-sitter/tree-sitter-ktav.wasm"
cp "$ktav_notices" "$build/vendor/ktav/THIRD_PARTY_NOTICES.txt"

# --- Bundle the site JS in the scratch tree with a LOCAL dependency
# layout. node_modules is copied (dereferencing symlinks) into the scratch
# tree instead of symlinked back into the checkout, so esbuild metafile
# paths stay under node_modules/ and the license inventory sees its
# expected layout; the copied package.json/package-lock.json keep the
# truthful site lock identity (byte-checked against the originals). -------
(cd "$root" && node --test ci/npm-notices.test.mjs)
(cd "$root" && npm ci)
cp "$root/package.json" "$root/package-lock.json" "$build/"
cmp "$root/package.json" "$build/package.json"
cmp "$root/package-lock.json" "$build/package-lock.json"
cp -rL "$root/node_modules" "$build/node_modules"
(cd "$build" && npx --no-install esbuild assets/app.js --bundle --format=iife --target=es2020 --external:module --external:fs --external:fs/promises --external:path --external:url --external:crypto --external:worker_threads --external:os --external:util --external:child_process --external:perf_hooks --metafile="$build/esbuild-meta.json" --outfile="$stage/assets/bundle.js")
(cd "$build" && node "$root/ci/npm-notices.mjs" "$build/esbuild-meta.json") > "$stage/vendor/npm/THIRD_PARTY_NOTICES.txt"
test -s "$stage/vendor/npm/THIRD_PARTY_NOTICES.txt"
cp "$build/assets/styles.css" "$build/assets/tailwind.css" "$build/assets/favicon.svg" "$stage/assets/"
cp "$build/vendor/ktav/ktav.inline.js" "$build/vendor/ktav/THIRD_PARTY_NOTICES.txt" "$build/vendor/ktav/LICENSE-MIT" "$build/vendor/ktav/LICENSE-APACHE" "$stage/vendor/ktav/"
cp "$build/vendor/tree-sitter/tree-sitter-ktav.wasm" "$build/vendor/tree-sitter/web-tree-sitter.wasm" "$build/vendor/tree-sitter/highlights.scm" "$build/vendor/tree-sitter/ktav-LICENSE-MIT" "$build/vendor/tree-sitter/ktav-LICENSE-APACHE" "$stage/vendor/tree-sitter/"
cp "$root/vendor/tree-sitter/web-tree-sitter.LICENSE" "$stage/vendor/tree-sitter/"
cp "$root/vendor/tree-sitter/icu/LICENSE" "$root/vendor/tree-sitter/icu/utf8.h" "$root/vendor/tree-sitter/icu/utf16.h" "$root/vendor/tree-sitter/icu/umachine.h" "$stage/vendor/tree-sitter/icu/"
cp "$root/provenance/tree-sitter-icu.json" "$root/provenance/tree-sitter-runtime-sdk.json" "$stage/provenance/"
printf '%s\n' 'runtime_provenance: the runtime binary shipped by the candidate is the stable, CI-verified web-tree-sitter 0.26.8 (check-tree-sitter-icu.mjs asserts its digest); the candidate code uses those bytes. No candidate runtime rebuild evidence was generated and no runtime rebuild is claimed.' > "$stage/provenance/candidate-runtime-provenance.txt"
# Stage the exact runtime-sdk originals the copied profile references, so the
# staged profile never points at absent paths (verified profile bytes, no
# symlinks, byte-for-byte identity re-checked per material).
python3 -I "$root/ci/stage-runtime-sdk-materials.py" "$root" "$stage"
cp "$root/vendor/tailwindcss.LICENSE" "$root/vendor/js-yaml.LICENSE" "$stage/vendor/"
# Stage the vendored smol-toml bytes verbatim (jsDelivr bundle of
# /npm/smol-toml@1.3.1/dist/index.js, including its license header): the
# candidate notice and provenance reference this exact staged file.
cp "$build/vendor/smol-toml.mjs" "$stage/vendor/smol-toml.mjs"
cmp "$root/vendor/smol-toml.mjs" "$stage/vendor/smol-toml.mjs"
cp "$root/LICENSE-MIT" "$root/LICENSE-APACHE" "$stage/"
# Stage the Rust standard-library legal files unchanged (byte-checked) from
# the vendored stable 0.8.1 toolchain source; provenance was verified above
# against the pinned rustc sysroot.
for rust_std_file in COPYRIGHT-library.html COPYRIGHT LICENSE-MIT LICENSE-APACHE; do
  cp "$rust_legal/$rust_std_file" "$stage/vendor/rust-std/"
  cmp "$rust_legal/$rust_std_file" "$stage/vendor/rust-std/$rust_std_file"
done
cp "$root/package-lock.json" "$stage/package-lock.json"
python3 -I "$root/ci/candidate_page.py" "$root/index.html" "$inputs" "$stage/index.html"

# --- Candidate root aggregate notice: the transformed page keeps the stable
# footer link to THIRD_PARTY_NOTICES.txt, but the stable root file describes
# the 0.8.1 site and references paths that are not staged for the candidate.
# Generate a candidate-specific notice in the stage only, failing closed if
# any listed path is missing or empty. ---------------------------------------
python3 -I "$root/ci/candidate_notices.py" "$stage" "$inputs"
# Validate the staged candidate: profile/runtime/lock identity plus every
# profile-listed runtime-sdk original must exist byte-for-byte in the stage,
# and the aggregate notice must reference the required runtime roles.
(cd "$root" && python3 -I -m unittest discover -s ci -p test_tree_sitter_runtime_notices.py -v)
python3 -I "$root/ci/check-tree-sitter-runtime-notices.py" "$stage"

# --- Candidate Node smoke, then browser smoke against the staged artifact.
# Both run with the token unset (see the top of this script); the browser
# process receives no credentials. ------------------------------------------
(cd "$root" && node ci/candidate-smoke.mjs "$stage")
(cd "$js" && npx --no-install playwright install --with-deps chromium)
# Browser CI identity binding: pass the pre-recorded source-built web wasm
# digest (this exact byte sequence was already cmp-proven equal to the
# accepted producer tarball's web entry above, as data) plus the staged
# tree-sitter runtime/grammar digests; the smoke script fetches the actual
# assets/bundle.js response Chromium loads, extracts its embedded WASM
# payload, binds the successful WebAssembly instance that exported the Ktav
# ABI (loads/dumps) to exactly those bytes and to the asserted conversion,
# verifies the observed runtime/grammar compilations against the supplied
# digests, and fails closed otherwise. It also writes the evidence record
# consumed by the provenance artifact below. -----
web_wasm_digest="$(python3 -I -c 'import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$built_web_wasm")"
# Validate the digest shape directly as exactly 64 lowercase hex characters:
# the command substitution strips print's trailing newline, so the value is
# 64 bytes; a byte-count check against 65 here would be wrong regardless.
test "${#web_wasm_digest}" -eq 64 || { printf 'web wasm digest is not 64 characters\n' >&2; exit 1; }
case "$web_wasm_digest" in *[!0-9a-f]*) printf 'web wasm digest is not lowercase hex\n' >&2; exit 1;; esac
# Expected tree-sitter runtime/grammar wasm digests, taken from the STAGED
# bytes: the smoke script verifies the non-converter WebAssembly compilations
# the page actually performs against these known identities instead of
# guessing by filename/URL.
digest_of() {
  python3 -I -c 'import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$1"
}
runtime_wasm_digest="$(digest_of "$stage/vendor/tree-sitter/web-tree-sitter.wasm")"
grammar_wasm_digest="$(digest_of "$stage/vendor/tree-sitter/tree-sitter-ktav.wasm")"
for expected_wasm_digest in "$runtime_wasm_digest" "$grammar_wasm_digest"; do
  test "${#expected_wasm_digest}" -eq 64 || { printf 'runtime/grammar wasm digest is not 64 characters\n' >&2; exit 1; }
  case "$expected_wasm_digest" in *[!0-9a-f]*) printf 'runtime/grammar wasm digest is not lowercase hex\n' >&2; exit 1;; esac
done
(cd "$root" && CANDIDATE_BUNDLE_BINDING_OUT="$RUNNER_TEMP/candidate-browser-bundle-wasm-binding.json" \
  node ci/browser-smoke-candidate.mjs "$stage" "$web_wasm_digest" "$runtime_wasm_digest,$grammar_wasm_digest")
test -s "$RUNNER_TEMP/candidate-browser-bundle-wasm-binding.json"

# --- Exact provenance evidence artifacts. ----------------------------------
provenance="$RUNNER_TEMP/candidate-provenance"
rm -rf "$provenance"
build_env="$RUNNER_TEMP/candidate-build-environment.json"
rustc_version="$(rustc --version)"
cargo_version="$(cargo --version)"
wasm_pack_version="$(wasm-pack --version)"
wasm_bindgen_version="$(wasm-bindgen --version)"
node_version="$(node --version)"
tree_sitter_version="$(tree-sitter --version)"
python3 -I - "$build_env" <<EOF
import hashlib, json, sys
def ident(path):
    raw = open(path, 'rb').read()
    return {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
env = {
    "toolchain": {
        "rustc": "${rustc_version}",
        "cargo": "${cargo_version}",
        "wasm-pack": "${wasm_pack_version}",
        "wasm-bindgen-cli": "${wasm_bindgen_version}",
        "node": "${node_version}",
        "tree-sitter-cli": "${tree_sitter_version}",
        "cargo-about": "0.9.3 (sha256-pinned download in the workflow)",
        "wasi-sdk": "29.0 (sha256-pinned download in the workflow)",
    },
    "recipe": [
        "npm ci --ignore-scripts (isolated JS tooling; eight native placeholders excluded)",
        "npm run build:wasm (ktav-js checkout; each intercepted Cargo invocation resolved through a lock-enforcing wrapper with an explicit allowlist: cargo build ran with an inserted --locked, read-only probes (metadata/locate-project/--version/-V/-h/help/--list) passed through unchanged, all other subcommands rejected; each intercepted argv vector logged; wrapper evidence accounts only for the invocations it intercepted and cannot rule out an unwrapped bypass; wasm-pack build --release crates/wasm, web + bundler targets)",
        "npm run build:wasm (second time, determinism: web ktav_bg.wasm, bundler ktav_bg.wasm and ktav.inline.js each compared byte-for-byte; same Cargo lock wrapper)",
        "cargo about generate --locked --target wasm32-unknown-unknown (candidate about.toml override commit)",
        "tree-sitter build --wasm (twice, compared byte-for-byte)",
        "npx esbuild assets/app.js --bundle (scratch tree with copied node_modules)",
    ],
    "browser_bundle_identity": {
        "expected_source_web_wasm_sha256": "${web_wasm_digest}",
        "binding_record": json.load(open("${RUNNER_TEMP}/candidate-browser-bundle-wasm-binding.json", encoding="utf-8")),
    },
    "source_built_wasm": {
        "web": ident("${built_web_wasm}"),
        "bundler": ident("${built_bundler_wasm}"),
    },
    "staged_inline_js_source": "source-built ktav-js dist/wasm/web/ktav.inline.js (wasm-pack + scripts/build-wasm.mjs inline step)",
    "staged_inline_js": ident("${build}/vendor/ktav/ktav.inline.js"),
    "wasm_comparison": True,
    "lockfile_discipline": {
        "cargo_lock": "captured as committed pre-build bytes from the pinned ktav-js checkout; byte-compared (cmp) against that capture AND git diff --exit-code -- Cargo.lock run immediately after EACH build, not only after both; any drift fails closed",
        "provenance_lock_bytes": "the recorded dependency_lockfile identity is the pre-build capture, not post-build bytes",
    },
    "cargo_lock_enforcement": {
        "method": (
            "npm run build:wasm cannot prove --locked by itself, so a thin cargo wrapper was placed first on PATH for the ktav-js build only: it logged every intercepted Cargo argv vector, inserted --locked into each intercepted cargo build invocation directly after the build subcommand (read-only probes ran unmodified, without --locked), and failed closed on any non-lockable invocation; inert version probes (cargo --version/-V) cannot mutate Cargo.lock and were logged and passed through unchanged; no file in the JS checkout was modified; the wrapper evidence accounts only for the Cargo invocations it intercepted and cannot rule out an unwrapped bypass, so no no-bypass claim is made"
        ),
        "enforced": True,
        "builds": [
            {
                "build": 1,
                "log": "candidate-cargo-wrapper-build1.jsonl",
                "invocations": json.load(open("${RUNNER_TEMP}/candidate-cargo-wrapper-build1-count.json", encoding="utf-8")),
            },
            {
                "build": 2,
                "log": "candidate-cargo-wrapper-build2.jsonl",
                "invocations": json.load(open("${RUNNER_TEMP}/candidate-cargo-wrapper-build2-count.json", encoding="utf-8")),
            },
        ],
    },
    "inline_wasm_binding": json.load(open("${RUNNER_TEMP}/candidate-inline-wasm-binding.json", encoding="utf-8")),
    "browser_bundle_wasm_binding": json.load(open("${RUNNER_TEMP}/candidate-browser-bundle-wasm-binding.json", encoding="utf-8")),
    "rust_std_present_in_cargo_about": "${rust_std_present}" == "yes",
    "rust_std_provenance": {
        "scope": (
            "standard-library legal coverage for the wasm build's Rust std; "
            "this is separate from the Cargo dependency graph covered by the "
            "candidate THIRD_PARTY_NOTICES.txt and separate from the producer "
            "run's unverified lock usage, which is explicitly not claimed"
        ),
        "rust_version": "${rustc_version}",
        "sysroot_probe": "rustc --print sysroot (captured in this CI run)",
        "sysroot_copy": "share/doc/rust/COPYRIGHT-library.html (required present in the pinned rustc sysroot)",
        "source_identity": "rust-lang/rust@${rust_commit} (COPYRIGHT, LICENSE-MIT, LICENSE-APACHE); COPYRIGHT-library.html from the installed compiler",
        "compared": True,
        "comparison": "Root files verified by Git blob identity; sysroot HTML compared with the source-generated notice evidence; all staged files byte-checked",
        "report_identity": ident("${stage}/vendor/rust-std/COPYRIGHT-library.html"),
        "staged_files": [
            "vendor/rust-std/COPYRIGHT-library.html",
            "vendor/rust-std/COPYRIGHT",
            "vendor/rust-std/LICENSE-MIT",
            "vendor/rust-std/LICENSE-APACHE",
        ],
        "staged_files_unchanged": True,
        "cargo_about_graph_presence": "LLVM-exception licensing present in the candidate cargo-about output: " + ("yes" if "${rust_std_present}" == "yes" else "no"),
    },
}
json.dump(env, open(sys.argv[1], "w", encoding="utf-8"), indent=2, sort_keys=True)
EOF
python3 -I "$root/ci/candidate_provenance.py" "$inputs" "$artifact_report" "$stage" "$js_cargo_lock_prebuild" "$provenance" "$artifact_ext/tarball" "$js_package_lock" "$build_env"

# --- The public 0.8.1 tree must remain byte-identical. ---------------------
(cd "$root" && git diff --exit-code -- index.html assets build vendor)

printf 'stage=%s\n' "$stage" >> "$GITHUB_OUTPUT"
