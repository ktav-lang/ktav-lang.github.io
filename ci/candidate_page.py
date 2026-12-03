"""Transform the public 0.8.1 page into the staged 0.9.0 candidate page.

The public page bytes are never modified: the transform runs on a copy that
only exists inside the CI staging directory, and the result is loudly
labelled as an unreleased candidate. The public page's unversioned install
snippets are kept as unchanged public 0.8.1-page content (they are not
necessarily pinned to 0.8.1 and do not install the staged candidate), and
source/CI-artifact-only commands for 0.9.0 are added — no fabricated
release or registry URLs.
"""

import html
import json
import sys
from pathlib import Path

TITLE = "<title>Ktav — a plain config format, with a converter</title>"
ROBOTS = '<meta name="robots" content="index, follow" />'
CANONICAL = '<link rel="canonical" href="https://ktav-lang.github.io/" />'
OG_URL = '<meta property="og:url" content="https://ktav-lang.github.io/" />'
OG_IMAGE = '<meta property="og:image" content="https://ktav-lang.github.io/assets/og.png" />'
OG_IMAGE_WIDTH = '<meta property="og:image:width" content="1200" />'
OG_IMAGE_HEIGHT = '<meta property="og:image:height" content="630" />'
TWITTER_IMAGE = '<meta name="twitter:image" content="https://ktav-lang.github.io/assets/og.png" />'
I18N_HREF = 'data-i18n-href="links.spec" '
SCHEMA_URL = '"url": "https://ktav-lang.github.io/",'
VERSION = '"softwareVersion": "0.8.0",'
SPEC_NAV = 'data-i18n="nav.spec">Spec 0.8</a>'
SPEC_HERO = 'data-i18n="hero.spec">Read the spec 0.8</a>'
SPEC_FOOTER = 'data-i18n="footer.spec">Specification 0.8</a>'
GRAIN = '<div class="bg-grain"></div>'
BODY_END = "</body>"

CANDIDATE_VERSION = "0.9.0"
RUN_ID = "47119177410"
RUN_URL = "https://github.com/ktav-lang/js/actions/runs/47119177410"
ARTIFACT = "native-npm-release-packages"

# Nothing on the candidate page may present a 0.9.0 release or registry
# package as live.
FORBIDDEN = (
    "releases/download/v0.9.0",
    "io.github.ktav-lang:ktav:0.9.0",
    "ktav@0.9.0",
    "ktav==0.9.0",
    "ktav-lang.github.io/0.9.0",
)

BANNER = (
    '<section id="candidate-banner" class="glass rounded-3xl px-5 py-4 max-w-6xl mx-auto mt-4" '
    'style="border:1px solid #f59e0b55">'
    '<strong>0.9.0 candidate — not released.</strong> '
    'This staged page runs the ktav <strong>0.9.0 candidate</strong> WASM converter and tree-sitter '
    'grammar, built in CI from pinned sources. No 0.9.0 packages have been published to registries, and '
    'no 0.9.0 editor plugins or releases have been published either; the staged 0.9.0 <strong>site</strong> '
    'candidate is this staged CI build. (The accepted related producer CI run produced a 0.9.0 npm package '
    'tarball artifact; it is retained strictly as comparison data and is neither published, downloaded nor '
    'staged here.) The install commands and editor plugin links on this page are unchanged public '
    '0.8.1-page content copied verbatim; they are not necessarily pinned to the 0.8.1 release and they do not '
    'install the staged 0.9.0 WASM/grammar candidate. The specification links on this page point to the '
    '<strong>stable 0.8</strong> specification only; the candidate implements the pinned candidate spec '
    'commit listed below (a 0.9 draft), which is not a published specification release.'
    '</section>'
)


def commit_anchor(ref, label):
    url = f"https://github.com/{ref['repo']}/commit/{ref['full']}"
    return f'<a href="{html.escape(url, quote=True)}"><code>{html.escape(ref["full"])}</code></a> ({html.escape(label)})'


def provenance_section(inputs):
    run = inputs["run"]
    lines = [
        '<section id="candidate-provenance" class="max-w-6xl mx-auto px-5 pb-12 text-xs" style="color:var(--ink-faint)">',
        '<h2 class="text-base font-bold" style="color:var(--ink-dim)">Candidate provenance (0.9.0 — not released)</h2>',
        "<ul>",
        f'<li>ktav-js candidate source: {commit_anchor(inputs["js"], "pinned commit")}</li>',
        f'<li>tree-sitter grammar candidate source: {commit_anchor(inputs["grammar"], "pinned commit")}</li>',
        f'<li>spec: {commit_anchor(inputs["spec"], "pinned candidate spec commit (0.9 draft; not a published release); same test corpus as the ktav-js submodule gitlink")} — '
        'the spec links on this page are stable-0.8-only</li>',
        f'<li>core: {commit_anchor(inputs["core"], "pinned commit; Cargo git dependency of ktav-js (Cargo.toml + committed pre-build Cargo.lock), not a submodule")}</li>',
        f'<li>Accepted JS candidate build: <a href="{RUN_URL}">{run["repo"]} run {RUN_ID}</a>, '
        f'artifact <code>{ARTIFACT}</code> (<strong>comparison-only</strong> source/CI artifact used to '
        'verify the independent rebuild; not a reproduction source or download)</li>',
        "</ul>",
        "<p>0.9.0 is <strong>not published</strong>: no 0.9.0 npm, crates.io, plugin or release downloads have "
        "been published to any registry; the staged 0.9.0 <strong>site</strong> candidate is the staged CI build above. "
        "The accepted producer CI run's artifact does contain 0.9.0 npm package tarballs, but it is used strictly "
        "as comparison data and is not a publication, reproduction source or download. The install commands and editor plugin links on this page are copied "
        "unchanged from the public 0.8.1 page; they are unchanged public "
        "0.8.1-page content, are not necessarily pinned to an exact "
        "published release version, and do not install the staged 0.9.0 "
        "candidate WASM/grammar. To reproduce the candidate, clone the "
        "pinned sources at the exact commits listed above (ktav-lang/js with "
        "its pinned spec submodule and its Cargo-pinned ktav core git "
        "dependency, ktav-lang/tree-sitter-ktav, and the spec commit) "
        "and run the exact CI build recipe recorded in the candidate "
        "provenance (<code>ci/build-site-0.9.0-candidate.sh</code> in the "
        "site repository: npm ci --ignore-scripts, wasm-pack build of "
        "crates/wasm for the web and bundler targets with the pinned "
        "toolchain, cargo about generate --locked, tree-sitter build --wasm, "
        "and the esbuild bundle step). The run/artifact link above is "
        "<strong>comparison-only</strong>: it is the accepted producer build "
        "used as comparison data to verify this independent rebuild — it is "
        "not a reproduction source and not a download for the candidate.</p>",
        "</section>",
    ]
    return "\n".join(lines)


def apply(source, inputs):
    page = source
    replacements = [
        (TITLE, f"<title>Ktav {CANDIDATE_VERSION} candidate (not released) — staged playground</title>"),
        (ROBOTS, '<meta name="robots" content="noindex, nofollow" />'),
        # No canonical URL, no public-root og:url/schema url, and no social
        # image metadata: this staged candidate must not claim to be the
        # live site at the public root via any Open Graph/Twitter metadata.
        (CANONICAL, ""),
        (OG_URL, ""),
        (OG_IMAGE, ""),
        (OG_IMAGE_WIDTH, ""),
        (OG_IMAGE_HEIGHT, ""),
        (TWITTER_IMAGE, ""),
        (SCHEMA_URL, ""),
        (VERSION, f'"softwareVersion": "{CANDIDATE_VERSION}-candidate",'),
        # Spec links must be explicitly marked as stable-0.8-only, and the
        # i18n text bindings must be dropped too: the RU/ZH translations for
        # nav.spec/hero.spec/footer.spec lack the '(stable)' marker, so any
        # surviving data-i18n attribute would let a locale switch relabel a
        # stable-0.8 link as unlabelled.
        (SPEC_NAV, '>Spec 0.8 (stable)</a>'),
        (SPEC_HERO, '>Read the spec 0.8 (stable)</a>'),
        (SPEC_FOOTER, '>Specification 0.8 (stable)</a>'),
        (GRAIN, GRAIN + "\n" + BANNER),
        (BODY_END, provenance_section(inputs) + "\n" + BODY_END),
    ]
    for old, new in replacements:
        if page.count(old) != 1:
            raise SystemExit(f"Candidate page anchor not found exactly once: {old[:60]!r}")
        page = page.replace(old, new)
    # Remove the dynamic i18n href and text bindings for the spec links:
    # without them, the links keep their stable-0.8 hrefs and their explicit
    # '(stable)' labels in every locale, and no locale switcher can rewrite
    # either into an unlabelled target.
    if page.count(I18N_HREF) != 3:
        raise SystemExit(f"Expected exactly three i18n spec href bindings, found {page.count(I18N_HREF)}")
    page = page.replace(I18N_HREF, "")
    for pattern in FORBIDDEN:
        if pattern in page:
            raise SystemExit(f"Candidate page presents a 0.9.0 release/package as live: {pattern}")
    for leftover in ('rel="canonical"', 'property="og:url"', 'property="og:image"',
                     'name="twitter:image"', 'content="https://ktav-lang.github.io/assets/og.png"',
                     '"url": "https://ktav-lang.github.io/"', 'data-i18n-href',
                     'data-i18n="nav.spec"', 'data-i18n="hero.spec"',
                     'data-i18n="footer.spec"'):
        if leftover in page:
            raise SystemExit(f"Candidate page still claims the public root URL or live-site social/i18n metadata: {leftover}")
    if page.count("(stable)") < 3 or "versions/0.8/spec.md" not in page:
        raise SystemExit("Candidate page does not mark the stable 0.8 spec links")
    return page


def main(argv):
    if len(argv) != 4:
        raise SystemExit("usage: candidate_page.py SOURCE_INDEX.html INPUTS.json OUT_INDEX.html")
    inputs = json.loads(Path(argv[2]).read_text(encoding="utf-8"))
    page = apply(Path(argv[1]).read_text(encoding="utf-8"), inputs)
    Path(argv[3]).write_text(page, encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv)
