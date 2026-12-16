import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import candidate_page

INPUTS = {
    "js": {"repo": "ktav-lang/js", "short": "5d88cf9", "full": "a" * 40},
    "spec": {"repo": "ktav-lang/spec", "short": "e946fa0", "full": "e946fa0a2c4fbc0529c4f47c6f0ee516c0216a76"},
    "grammar": {"repo": "ktav-lang/tree-sitter-ktav", "short": "c312521", "full": "c" * 40},
    "core": {"repo": "ktav-lang/rust", "short": "125daa5", "full": "125daa50887cd38426ab504c6886588b5a9a1bc5"},
    "run": {"repo": "ktav-lang/js", "id": "49731997870", "artifact": "native-npm-release-packages"},
}


SOURCE = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta name="robots" content="index, follow" />
    <link rel="canonical" href="https://ktav-lang.github.io/" />
    <title>Ktav — a plain config format, with a converter</title>
    <meta property="og:url" content="https://ktav-lang.github.io/" />
    <meta property="og:image" content="https://ktav-lang.github.io/assets/og.png" />
    <meta property="og:image:width" content="1200" />
    <meta property="og:image:height" content="630" />
    <meta name="twitter:image" content="https://ktav-lang.github.io/assets/og.png" />
    <script type="application/ld+json">
    { "softwareVersion": "0.8.0",
      "url": "https://ktav-lang.github.io/",
      "softwareHelp": "https://github.com/ktav-lang/spec/blob/main/versions/0.8/spec.md" }
    </script>
</head>
<body>
    <a href="https://github.com/ktav-lang/spec/blob/main/versions/0.8/spec.md" data-i18n-href="links.spec" data-i18n="nav.spec">Spec 0.8</a>
    <a href="https://github.com/ktav-lang/spec/blob/main/versions/0.8/spec.md" data-i18n-href="links.spec" data-i18n="hero.spec">Read the spec 0.8</a>
    <a href="https://github.com/ktav-lang/spec/blob/main/versions/0.8/spec.md" data-i18n-href="links.spec" data-i18n="footer.spec">Specification 0.8</a>
    <a class="btn btn-ghost" href="https://github.com/ktav-lang/editor/releases/download/v0.8.1/ktav-0.8.1.vsix">Editor plugin</a>
    <code data-cmd="cargo add ktav">cargo add ktav</code>
    <code data-cmd="npm i @ktav-lang/ktav">npm i @ktav-lang/ktav</code>
    <code data-cmd="pip install ktav">pip install ktav</code>
    <code data-cmd="go get github.com/ktav-lang/golang">go get github.com/ktav-lang/golang</code>
    <code data-cmd="composer require ktav-lang/ktav">composer require ktav-lang/ktav</code>
    <code data-cmd="io.github.ktav-lang:ktav:0.8.1">io.github.ktav-lang:ktav:0.8.1</code>
    <code data-cmd="dotnet add package Ktav">dotnet add package Ktav</code>
    <div class="bg-mesh"></div>
    <div class="bg-grain"></div>
</body>
</html>
"""


class CandidatePageTest(unittest.TestCase):
    def setUp(self):
        self.page = candidate_page.apply(SOURCE, INPUTS)

    def test_labels_candidate_and_blocks_indexing(self):
        self.assertIn('content="noindex, nofollow"', self.page)
        self.assertIn("0.9.0 candidate (not released)", self.page)
        self.assertIn("This staged page runs the ktav", self.page)
        self.assertIn('"softwareVersion": "0.9.0-candidate"', self.page)
        self.assertNotIn('"softwareVersion": "0.8.0"', self.page)

    def test_core_and_spec_identities_are_distinct_and_correctly_attributed(self):
        # Finding: the core is a crates.io dependency of ktav-js, NOT a
        # submodule; the two spec revisions share a test corpus. The
        # staged page must never call the spec link the core or claim the
        # core is a submodule.
        self.assertNotIn("core (submodule of ktav-js)", self.page)
        self.assertIn("crates.io dependency of ktav-js", self.page)
        self.assertIn("not a submodule", self.page)
        self.assertIn("the ktav-js submodule gitlink", self.page)

    def test_pins_provenance_commits_and_accepted_run(self):
        for ref in ("js", "spec", "grammar", "core"):
            self.assertIn(f"https://github.com/{INPUTS[ref]['repo']}/commit/{INPUTS[ref]['full']}", self.page)
        self.assertIn("actions/runs/49731997870", self.page)
        self.assertIn("native-npm-release-packages", self.page)
        # The producer artifact is labelled comparison-only and is never
        # offered as a reproduction path.
        self.assertIn("comparison-only", self.page)
        self.assertNotIn("gh run download", self.page)

    def test_core_provenance_anchor_is_the_exact_full_sha_url(self):
        # The generated provenance anchor for the core commit must be exactly
        # the full-SHA URL, not merely a string that contains the short prefix
        # or a suffix match: assert the complete href verbatim and that it
        # occurs exactly once.
        core = INPUTS["core"]
        expected_href = f'href="https://github.com/{core["repo"]}/commit/{core["full"]}"'
        self.assertIn(expected_href, self.page)
        self.assertEqual(self.page.count(expected_href), 1)
        # Guard against a short/partial SHA anchor that merely contains the
        # short form (e.g. .../commit/125daa5) instead of the full SHA.
        self.assertNotIn(f"/commit/{core['short']}\"", self.page)

    def test_no_live_090_release_or_package_claims(self):
        for pattern in candidate_page.FORBIDDEN:
            self.assertNotIn(pattern, self.page)

    def test_published_install_commands(self):
        for command in candidate_page.INSTALL.values():
            self.assertEqual(self.page.count(command), 2, command)
        self.assertNotIn("No 0.9.0 packages", self.page)
        with self.assertRaises(SystemExit):
            candidate_page.apply(SOURCE.replace("pip install ktav", "", 1), INPUTS)

    def test_standalone_lsp_and_ide_downloads_have_distinct_versions(self):
        self.assertIn('href="https://crates.io/crates/ktav-lsp/0.9.0">ktav-lsp 0.9.0</a>', self.page)
        self.assertIn('The IDE downloads remain at 0.8.1.', self.page)
        self.assertIn("releases/download/v0.8.1/ktav-0.8.1.vsix", self.page)

    def test_rejects_missing_anchor(self):
        with self.assertRaises(SystemExit):
            candidate_page.apply(SOURCE.replace(candidate_page.BODY_END, ""), INPUTS)

    def test_canonical_social_urls_and_i18n_binding_removed(self):
        self.assertNotIn('rel="canonical"', self.page)
        self.assertNotIn('property="og:url"', self.page)
        self.assertNotIn('property="og:image"', self.page)
        self.assertNotIn('og:image:width', self.page)
        self.assertNotIn('og:image:height', self.page)
        self.assertNotIn('name="twitter:image"', self.page)
        self.assertNotIn("assets/og.png", self.page)
        self.assertNotIn('"url": "https://ktav-lang.github.io/"', self.page)
        # The dynamic i18n spec-href binding is removed so no locale switcher
        # can rewrite the stable-0.8 spec links in the staged copy.
        self.assertNotIn("data-i18n-href", self.page)
        # The stable 0.8 spec hrefs themselves must remain as link targets.
        self.assertEqual(self.page.count('href="https://github.com/ktav-lang/spec/blob/main/versions/0.8/spec.md"'), 3)

    def test_spec_links_marked_stable_only(self):
        self.assertEqual(self.page.count("(stable)"), 3)
        self.assertIn('>Spec 0.8 (stable)</a>', self.page)
        self.assertIn('>Read the spec 0.8 (stable)</a>', self.page)
        self.assertIn('>Specification 0.8 (stable)</a>', self.page)
        # The i18n text bindings must be removed as well: the RU/ZH
        # translations for these keys lack the '(stable)' marker, so a locale
        # switch would otherwise relabel the stable-0.8 spec links.
        for key in ("nav.spec", "hero.spec", "footer.spec"):
            self.assertNotIn(f'data-i18n="{key}"', self.page)
        # The stable 0.8 spec URL must remain the link target.
        self.assertIn("versions/0.8/spec.md", self.page)
        # The candidate spec commit must be surfaced as the 0.9 draft target.
        self.assertIn(f"commit/{INPUTS['spec']['full']}", self.page)
        self.assertIn("0.9 draft", self.page)

    def test_rejects_leftover_public_root_claim(self):
        # The transform removes the single canonical tag; a duplicated one
        # (e.g. a relocated leftover) breaks the exactly-one anchor contract
        # and/or survives as a leftover public-root claim, so it must fail.
        with self.assertRaises(SystemExit):
            candidate_page.apply(
                SOURCE.replace(
                    "</head>",
                    '    <link rel="canonical" href="https://ktav-lang.github.io/" />\n</head>',
                ),
                INPUTS,
            )


if __name__ == "__main__":
    unittest.main()
