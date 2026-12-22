import assert from 'node:assert/strict';
import { readFile, stat } from 'node:fs/promises';
import { resolve } from 'node:path';
import { Language, Parser, Query } from 'web-tree-sitter';
import { pathToFileURL } from 'node:url';

const stage = resolve(process.argv[2] || '.');
const { default: init, dumps, loads, loadsBytes } = await import(pathToFileURL(resolve(stage, 'vendor/ktav/ktav.inline.js')).href);
await init();
const document = loads('service: socks\ncount: 7\n');
assert.equal(document.service, 'socks');
assert.equal(document.count, 7);
assert.equal(loads(dumps(document)).service, 'socks');
assert.equal(loads('big: 9007199254740993\n').big, 9007199254740993n);
assert.throws(() => loadsBytes(new Uint8Array([0xff])), /InvalidUtf8/);

await Parser.init({ locateFile: () => resolve(stage, 'vendor/tree-sitter/web-tree-sitter.wasm') });
const language = await Language.load(resolve(stage, 'vendor/tree-sitter/tree-sitter-ktav.wasm'));
const parser = new Parser();
parser.setLanguage(language);
const tree = parser.parse('service: socks\ncount: 7\n');
assert.ok(tree);
assert.equal(tree.rootNode.hasError, false);
const query = new Query(language, await readFile(resolve(stage, 'vendor/tree-sitter/highlights.scm'), 'utf8'));
assert.ok(query.captures(tree.rootNode).some((capture) => capture.name === 'property'));
query.delete();
tree.delete();
parser.delete();

const html = await readFile(resolve(stage, 'index.html'), 'utf8');
const RELEASE = 'https://github.com/ktav-lang/editor/releases/download/v0.9.0/';
for (const file of ['ktav-0.9.0.vsix', 'ktav-intellij-0.9.0.zip']) assert.ok(html.includes(RELEASE + file), file);
assert.ok(html.includes('io.github.ktav-lang:ktav:0.9.0'));
assert.ok(html.includes('"softwareVersion": "0.9.0"'));
assert.ok(html.includes('<link rel="canonical" href="https://ktav-lang.github.io/" />'));
assert.ok(!/0\.8\.\d|spec 0\.8|candidate|noindex/i.test(html));
const notices = await readFile(resolve(stage, 'vendor/ktav/THIRD_PARTY_NOTICES.txt'), 'utf8');
assert.ok(notices.length > 0);

// Every path in the root notice must be served.
const rootNotices = await readFile(resolve(stage, 'THIRD_PARTY_NOTICES.txt'), 'utf8');
assert.ok(rootNotices.length > 0);
assert.ok(rootNotices.includes('Ktav 0.9.0 WASM'));
assert.ok(!/0\.8\.1|candidate/.test(rootNotices));
const listedPaths = [...rootNotices.matchAll(/^ {2}(\S+)$/gm)].map((m) => m[1]);
assert.ok(listedPaths.length >= 10, listedPaths.join(', '));
for (const rel of listedPaths) {
  const info = await stat(resolve(stage, rel)).catch(() => null);
  assert.ok(info && info.isFile() && info.size > 0, `notice path not staged or empty: ${rel}`);
}

// The notice intentionally enumerates the vendored tree-sitter
// runtime-sdk material; the loop above has already asserted every listed
// path exists, is staged and is nonempty. Affirm that the runtime-sdk
// paths really are among those verified entries.
assert.ok(
  listedPaths.some((rel) => rel.startsWith('vendor/tree-sitter/runtime-sdk/')),
  'root notice lists no vendor/tree-sitter/runtime-sdk/ paths',
);

// Rust standard-library legal files must be staged unchanged and listed in
// the root notice (provenance verified in the build script against
// the pinned rustc sysroot; here we assert staging + listing only).
for (const rel of [
  'vendor/rust-std/COPYRIGHT-library.html',
  'vendor/rust-std/COPYRIGHT',
  'vendor/rust-std/LICENSE-MIT',
  'vendor/rust-std/LICENSE-APACHE',
]) {
  assert.ok((await readFile(resolve(stage, rel))).length > 0, rel);
  assert.ok(rootNotices.includes(rel), `root notice does not list ${rel}`);
}

for (const rel of [
  'provenance/tree-sitter-icu.json',
  'provenance/tree-sitter-runtime-sdk.json',
  'vendor/ktav/LICENSE-MIT',
  'vendor/ktav/LICENSE-APACHE',
  'vendor/tree-sitter/ktav-LICENSE-MIT',
  'vendor/tree-sitter/ktav-LICENSE-APACHE',
  'vendor/npm/THIRD_PARTY_NOTICES.txt',
]) {
  assert.ok((await readFile(resolve(stage, rel))).length > 0, rel);
}
console.log('Site 0.9.0 WASM conversion, grammar highlighting, links and notices verified in Node');
