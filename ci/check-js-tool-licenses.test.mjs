import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';
import { checkLock, checkPlatform, checkPlatformOffline, parseArgs } from './check-js-tool-licenses.mjs';

const name = '@ktav-lang/js-linux-x64-gnu';
const root = { optionalDependencies: { [name]: '0.8.1' } };
const entry = `node_modules/${name}`;
const lock = (packages) => ({ lockfileVersion: 3, packages: { '': {}, ...packages } });

test('checks every lockfile entry and rejects unapproved compounds', () => {
  const result = checkLock(lock({
    'node_modules/a': { license: 'MIT AND GPL-3.0-only' },
    'node_modules/b': {},
    'node_modules/c': { license: 'MIT' },
  }), {});
  assert.equal(result.failures.length, 2);
  assert.equal(result.platforms.length, 0);
});

test('limits Python-2.0 exception to the reviewed development package', () => {
  const result = checkLock(lock({
    'node_modules/argparse': { version: '2.0.1', dev: true, license: 'Python-2.0' },
    'node_modules/a': { version: '2.0.1', dev: true, license: 'Python-2.0' },
  }), {});
  assert.equal(result.failures.length, 1);
  assert.match(result.failures[0], /node_modules\/a/);
  assert.equal(checkLock(lock({ 'node_modules/argparse': { version: '2.0.1', license: 'Python-2.0' } }), {}).failures.length, 1);
});

test('requires reviewed optional packages to match registry and local metadata', () => {
  const result = checkLock(lock({ [entry]: { optional: true } }), root);
  assert.deepEqual(result.failures, []);
  assert.equal(result.platforms.length, 1);
  const expected = result.platforms[0];
  const pkg = { name, version: '0.8.1', license: 'MIT OR Apache-2.0' };
  assert.deepEqual(checkPlatform(expected, pkg, pkg), []);
  assert.notEqual(checkPlatform(expected, pkg, { ...pkg, license: 'UNKNOWN' }).length, 0);
  assert.notEqual(checkPlatform(expected, pkg, { ...pkg, dependencies: { unreviewed: '1' } }).length, 0);
  assert.notEqual(checkPlatform(expected, pkg, { ...pkg, version: '0.8.2' }).length, 0);
  assert.notEqual(checkLock(lock({}), root).failures.length, 0);
  assert.notEqual(checkLock(lock({ [entry]: { optional: true } }), { optionalDependencies: { [name]: '^0.8.1' } }).failures.length, 0);
});

test('checks an independent npm project from a specified directory', () => {
  const dir = mkdtempSync(join(tmpdir(), 'ktav-license-test-'));
  writeFileSync(join(dir, 'package.json'), '{}');
  writeFileSync(join(dir, 'package-lock.json'), JSON.stringify(lock({ 'node_modules/x': { license: 'MIT' } })));
  const script = resolve('ci/check-js-tool-licenses.mjs');
  assert.equal(spawnSync(process.execPath, [script, dir]).status, 0);
  writeFileSync(join(dir, 'package-lock.json'), JSON.stringify(lock({ 'node_modules/x': { license: 'UNKNOWN' } })));
  assert.equal(spawnSync(process.execPath, [script, dir]).status, 1);
});

test('rejects malformed lockfiles', () => {
  assert.throws(() => checkLock({ lockfileVersion: 2, packages: {} }, {}));
  assert.throws(() => checkLock({ lockfileVersion: 3 }, {}));
});

test('offline mode accepts a valid local candidate platform package without registry data', () => {
  const expected = { name, version: '0.9.0', suffix: 'linux-x64-gnu' };
  const pkg = { name, version: '0.9.0', license: 'MIT OR Apache-2.0' };
  assert.deepEqual(checkPlatformOffline(expected, pkg), []);
  assert.notEqual(checkPlatformOffline(expected, { ...pkg, version: '0.9.1' }).length, 0);
  assert.notEqual(checkPlatformOffline(expected, { ...pkg, license: 'UNKNOWN' }).length, 0);
  assert.notEqual(checkPlatformOffline(expected, { ...pkg, dependencies: { unreviewed: '1' } }).length, 0);
  assert.notEqual(checkPlatformOffline(expected, null).length, 0);
  // Offline mode validates only the local copy: no registry entry is required
  // or consulted, and failures are attributed to the 'local' label.
  assert.match(checkPlatformOffline(expected, null)[0], /invalid local identity or license/);
  assert.match(checkPlatformOffline(expected, { ...pkg, version: '0.9.1' })[0], /local/);
  // Published mode still rejects when registry data is absent.
  assert.notEqual(checkPlatform(expected, pkg, null).length, 0);
});

test('CLI argument parsing keeps the default stable invocation and supports offline mode', () => {
  assert.deepEqual(parseArgs([]), { offline: false, base: '.' });
  assert.deepEqual(parseArgs(['staged']), { offline: false, base: 'staged' });
  assert.deepEqual(parseArgs(['--offline']), { offline: true, base: '.' });
  assert.deepEqual(parseArgs(['--offline', 'staged']), { offline: true, base: 'staged' });
  assert.deepEqual(parseArgs(['staged', '--offline']), { offline: true, base: 'staged' });
  assert.throws(() => parseArgs(['--offline', 'a', 'b']), /BASE_DIR/);
});
