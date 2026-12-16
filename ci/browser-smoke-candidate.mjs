import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { createServer } from 'node:http';
import { readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { extname, resolve, sep } from 'node:path';

const require = createRequire(resolve('_sources/ktav-js/package.json'));
const { chromium } = require('playwright');
const root = resolve(process.argv[2] || '.');
// Expected digest of the SOURCE-BUILT web wasm (pre-recorded by the staging
// script and byte-compared against the producer tarball entry as data). The
// HTTP response the Chromium page loads for assets/bundle.js must embed a
// WASM payload with exactly this digest, that exact byte sequence must be the
// input of the successful WebAssembly instance that exports the Ktav ABI
// (loads/dumps), and that instance must perform the asserted conversion; fail
// closed otherwise. Expected tree-sitter runtime/grammar wasm digests are
// supplied separately as a comma-separated list (argv[4]) and verified
// against the non-converter compilations the page actually performs.
const expectedBundleWasmDigest = process.argv[3] || '';
if (!/^[0-9a-f]{64}$/.test(expectedBundleWasmDigest)) {
  console.error('usage: browser-smoke-candidate.mjs STAGE EXPECTED_WEB_WASM_SHA256 EXPECTED_RUNTIME_GRAMMAR_SHA256_CSV');
  process.exit(64);
}
const expectedRuntimeGrammarDigests = (process.argv[4] || '')
  .split(',')
  .map((value) => value.trim())
  .filter((value) => value.length > 0);
if (
  expectedRuntimeGrammarDigests.length === 0 ||
  expectedRuntimeGrammarDigests.some((digest) => !/^[0-9a-f]{64}$/.test(digest))
) {
  console.error('usage: browser-smoke-candidate.mjs STAGE EXPECTED_WEB_WASM_SHA256 EXPECTED_RUNTIME_GRAMMAR_SHA256_CSV');
  process.exit(64);
}
const types = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.wasm': 'application/wasm', '.svg': 'image/svg+xml' };
const server = createServer(async (request, response) => {
  try {
    const pathname = decodeURIComponent(new URL(request.url, 'http://localhost').pathname);
    const file = resolve(root, `.${pathname === '/' ? '/index.html' : pathname}`);
    if (!file.startsWith(`${root}${sep}`)) throw new Error('Invalid path');
    const content = await readFile(file);
    response.writeHead(200, { 'Content-Type': types[extname(file)] || 'application/octet-stream' });
    response.end(content);
  } catch {
    response.writeHead(404).end();
  }
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const browser = await chromium.launch({ headless: true });
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const errors = [];
  const failedAssets = [];
  // No Node-side evidence arrays and no exposeFunction callbacks: all WASM
  // instrumentation lives synchronously in the page under window.__wasmEvidence
  // (initialized in the init script below), eliminating Playwright callback
  // races. Node snapshots the arrays once, after the conversion, and asserts
  // from that snapshot.
  // Observe the REAL converter WASM in Chromium: patch every WebAssembly
  // compile/instantiate entry point — including the `new WebAssembly.Module`
  // and `new WebAssembly.Instance` constructors and the static
  // WebAssembly.instantiate(Module) overload — so that (a) each input byte
  // vector is shipped to Node for hashing and (b) each SUCCESSFUL Module is
  // bound to its input digest in a WeakMap and each SUCCESSFUL Instance is
  // tied back to its module's digest, with exported functions wrapped to
  // record actual use. Converter identity comes from the instance that
  // exports the Ktav ABI and performs the conversion, never from filenames
  // or URLs. ------------------------------------------------------------
  await page.addInitScript(() => {
    // Synchronous in-page evidence: every instrumentation call pushes into
    // these arrays without crossing to Node (no callback round-trip, no
    // ordering races). Node snapshots them once after the conversion.
    window.__wasmEvidence = { inputs: [], instances: [], exportCalls: [] };
    const recordInput = (record) => window.__wasmEvidence.inputs.push(record);
    const recordInstance = (record) => window.__wasmEvidence.instances.push(record);
    const recordExportCall = (record) => window.__wasmEvidence.exportCalls.push(record);
    const moduleDigests = new WeakMap(); // Module -> input digest
    const isBytes = (value) => value instanceof ArrayBuffer || ArrayBuffer.isView(value);
    // REAL SHA-256 (FIPS 180-4), implemented synchronously in-page (no libs,
    // no CDN, no crypto.subtle — the digest must be available synchronously
    // before the native `new WebAssembly.Module` constructor runs). This is
    // a genuine cryptographic digest over a COPY of the input bytes, never a
    // raw hex encoding of them.
    const SHA256_K = new Uint32Array([
      0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
      0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
      0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
      0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
      0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
      0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
      0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
      0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
    ]);
    const sha256Hex = (source) => {
      // Genuine copy (double construction: an ArrayBuffer argument yields a
      // view, so wrap once more) — never alias or mutate caller bytes.
      const bytes = new Uint8Array(new Uint8Array(source));
      const messageBits = bytes.length * 8;
      const padded = new Uint8Array((((bytes.length + 8) >> 6) + 1) << 6);
      padded.set(bytes);
      padded[bytes.length] = 0x80;
      const view = new DataView(padded.buffer);
      view.setUint32(padded.length - 8, Math.floor(messageBits / 0x100000000));
      view.setUint32(padded.length - 4, messageBits >>> 0);
      const H = new Uint32Array([
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
        0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
      ]);
      const w = new Uint32Array(64);
      const rotr = (x, n) => ((x >>> n) | (x << (32 - n))) >>> 0;
      for (let offset = 0; offset < padded.length; offset += 64) {
        for (let i = 0; i < 16; i++) w[i] = view.getUint32(offset + i * 4);
        for (let i = 16; i < 64; i++) {
          const s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >>> 3);
          const s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >>> 10);
          w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
        }
        let a = H[0], b = H[1], c = H[2], d = H[3], e = H[4], f = H[5], g = H[6], h = H[7];
        for (let i = 0; i < 64; i++) {
          const S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
          const ch = (e & f) ^ (~e & g);
          const t1 = (h + S1 + ch + SHA256_K[i] + w[i]) >>> 0;
          const S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
          const maj = (a & b) ^ (a & c) ^ (b & c);
          const t2 = (S0 + maj) >>> 0;
          h = g; g = f; f = e; e = (d + t1) >>> 0;
          d = c; c = b; b = a; a = (t1 + t2) >>> 0;
        }
        H[0] = (H[0] + a) >>> 0; H[1] = (H[1] + b) >>> 0;
        H[2] = (H[2] + c) >>> 0; H[3] = (H[3] + d) >>> 0;
        H[4] = (H[4] + e) >>> 0; H[5] = (H[5] + f) >>> 0;
        H[6] = (H[6] + g) >>> 0; H[7] = (H[7] + h) >>> 0;
      }
      let hex = '';
      for (const word of H) hex += word.toString(16).padStart(8, '0');
      return hex;
    };
    const digestOf = (bytes) => sha256Hex(bytes);
    const sendInput = (kind, source, bytes) => {
      try {
        // Only the digest is recorded (no base64 round-trip); identity and
        // binding are proven by that digest alone.
        const digest = digestOf(new Uint8Array(bytes));
        recordInput({ kind, source, bytes: new Uint8Array(bytes).length, digest });
        return digest;
      } catch (error) {
        recordInput({ kind, source, error: String(error) });
        return null;
      }
    };
    // Instrument a SUCCESSFUL instance without mutating anything native:
    // the genuine instance's `exports` object is never written to (its
    // properties may be read-only), so export calls are attributed via
    // read-only Proxies. The returned value is a Proxy AROUND the genuine
    // instance, so `instanceof WebAssembly.Instance` still holds (the
    // prototype comes from the untouched target) and the WeakMap/identity
    // chain is preserved: one instance_id is minted ONLY after the original
    // constructor/static call has resolved successfully, and every
    // export-call record for this instance carries that exact id plus the
    // module's input digest.
    let nextInstanceId = 1;
    const instrumentInstance = (origin, digest, instance) => {
      try {
        const instanceId = nextInstanceId++;
        const rawExports = (instance && instance.exports) || {};
        const names = Object.keys(rawExports);
        recordInstance({ instance_id: instanceId, origin, module_digest: digest, exports: names });
        // Tree-sitter links native WASM functions into its table; preserve their identity.
        if (!names.includes('loads') || !names.includes('dumps')) return instance;
        const recordExport = (name) =>
          recordExportCall({ instance_id: instanceId, module_digest: digest, name });
        const exportsProxy = Object.create(null);
        for (const name of names) {
          const value = rawExports[name];
          exportsProxy[name] = typeof value !== 'function' ? value : (...args) => {
            const result = value(...args);
            recordExport(name);
            return result;
          };
        }
        return new Proxy(instance, {
          get(target, prop, receiver) {
            if (prop === 'exports') return exportsProxy;
            return Reflect.get(target, prop, receiver);
          },
        });
      } catch (error) {
        recordInstance({ instance_id: null, origin, module_digest: digest, error: String(error) });
        return instance;
      }
    };
    window.__wasmEvidence.compiled = [];
    const bindModule = (module, digest) => {
      if (module && digest) window.__wasmEvidence.compiled.push(digest);
      if (module && digest) moduleDigests.set(module, digest);
    };
    const wrapSyncCompile = (name) => {
      const original = WebAssembly[name].bind(WebAssembly);
      WebAssembly[name] = (bufferSource, ...rest) => {
        const digest = isBytes(bufferSource)
          ? sendInput(name, `WebAssembly.${name}(buffer)`, bufferSource)
          : null;
        return Promise.resolve(original(bufferSource, ...rest)).then((module) => {
          bindModule(module, digest);
          return module;
        });
      };
    };
    wrapSyncCompile('compile');
    // `new WebAssembly.Module(buffer)`: record bytes, bind the Module.
    // Constructor wrappers must preserve constructor semantics: invoked via
    // `new` they delegate to the original constructor (the returned object is
    // a genuine WebAssembly.Module/Instance and `instanceof` holds through
    // the shared prototype); invoked WITHOUT `new` the real constructors
    // throw a TypeError, and the wrapper must fail closed the same way.
    // `new.target` cannot be forwarded onto the original constructor (that
    // would substitute the wrapper's own prototype), so constructor-style
    // delegation plus this explicit `new` requirement is the faithful
    // static-API approximation.
    const OriginalModule = WebAssembly.Module;
    const ModuleWrapper = function (bufferSource, ...rest) {
      if (new.target === undefined) {
        throw new TypeError("constructor WebAssembly.Module requires 'new'");
      }
      // Hash BEFORE calling the original: a successful synchronous call can
      // consume/detach the input buffer, so the digest must be captured first.
      const digest = isBytes(bufferSource)
        ? sendInput('Module(new)', 'new WebAssembly.Module(buffer)', bufferSource)
        : null;
      const module = new OriginalModule(bufferSource, ...rest);
      bindModule(module, digest);
      return module;
    };
    // Static properties must survive: chaining only the function prototype
    // would drop static methods such as WebAssembly.Module.exports/imports,
    // so the wrapper's static prototype chain is set to the original
    // constructor. `instanceof` still holds (instances carry the original
    // prototype) and the require-new guard above is preserved.
    // Wrapper constructors share the ORIGINAL prototype object (never the
    // reverse: assigning OriginalModule.prototype onto the wrapper would be
    // a no-op, and mutating the native shared prototype is forbidden). Since
    // the wrappers always return the genuine Module/Instance object under
    // `new`, instances keep the native prototype regardless; the shared
    // prototype only guarantees correct behavior if a wrapper ever returns
    // its own `this`.
    ModuleWrapper.prototype = OriginalModule.prototype;
    Object.setPrototypeOf(ModuleWrapper, OriginalModule);
    WebAssembly.Module = ModuleWrapper;
    // `new WebAssembly.Instance(module, imports)`: tie the Instance back to
    // its Module's recorded input digest via the WeakMap.
    const OriginalInstance = WebAssembly.Instance;
    const InstanceWrapper = function (module, ...rest) {
      if (new.target === undefined) {
        throw new TypeError("constructor WebAssembly.Instance requires 'new'");
      }
      const instance = new OriginalInstance(module, ...rest);
      // The instance_id is minted only here, after the original constructor
      // resolved successfully; the instance record and every export-call
      // record for this instance carry that exact id. The returned value is
      // a read-only Proxy around the genuine instance (see instrumentInstance).
      return instrumentInstance('new WebAssembly.Instance', moduleDigests.get(module) || null, instance);
    };
    InstanceWrapper.prototype = OriginalInstance.prototype;
    // Same static-property preservation for the Instance wrapper.
    Object.setPrototypeOf(InstanceWrapper, OriginalInstance);
    WebAssembly.Instance = InstanceWrapper;
    // Static instantiate: both the (bytes) and (Module, imports) overloads.
    const originalInstantiate = WebAssembly.instantiate.bind(WebAssembly);
    WebAssembly.instantiate = (bufferSourceOrModule, ...rest) => {
      const digest = bufferSourceOrModule instanceof WebAssembly.Module
        ? (moduleDigests.get(bufferSourceOrModule) || null)
        : (isBytes(bufferSourceOrModule)
          ? sendInput('instantiate', 'WebAssembly.instantiate(buffer)', bufferSourceOrModule)
          : null);
      return Promise.resolve(originalInstantiate(bufferSourceOrModule, ...rest)).then((result) => {
        if (result && result.instance) {
          bindModule(result.module, digest);
          result.instance = instrumentInstance('WebAssembly.instantiate(buffer)', digest, result.instance);
        } else if (result && result.exports) {
          return instrumentInstance('WebAssembly.instantiate(module)', digest, result);
        }
        return result;
      });
    };
    // `WebAssembly.compileStreaming(response)`: resolves to a Module; bind it.
    const originalCompileStreaming = WebAssembly.compileStreaming.bind(WebAssembly);
    WebAssembly.compileStreaming = async (responseOrPromise, ...rest) => {
      const response = await responseOrPromise;
      let digest = null;
      try {
        const clone = response.clone();
        digest = sendInput('compileStreaming', `WebAssembly.compileStreaming(${response.url})`, await clone.arrayBuffer());
      } catch (error) {
        recordInput({ kind: 'compileStreaming', source: response.url, error: String(error) });
      }
      const module = await originalCompileStreaming(Promise.resolve(response), ...rest);
      bindModule(module, digest);
      return module;
    };
    // `WebAssembly.instantiateStreaming(response, imports)`: resolves to
    // `{module, instance}`; record the successful instance.
    const originalInstantiateStreaming = WebAssembly.instantiateStreaming.bind(WebAssembly);
    WebAssembly.instantiateStreaming = async (responseOrPromise, ...rest) => {
      const response = await responseOrPromise;
      let digest = null;
      try {
        const clone = response.clone();
        digest = sendInput('instantiateStreaming', `WebAssembly.instantiateStreaming(${response.url})`, await clone.arrayBuffer());
      } catch (error) {
        recordInput({ kind: 'instantiateStreaming', source: response.url, error: String(error) });
      }
      const result = await originalInstantiateStreaming(Promise.resolve(response), ...rest);
      if (result && result.instance) {
        bindModule(result.module, digest);
        result.instance = instrumentInstance('WebAssembly.instantiateStreaming(Response)', digest, result.instance);
      }
      return result;
    };
  });
  const origin = `http://127.0.0.1:${server.address().port}`;
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', message => {
    if (['warning', 'error'].includes(message.type())) console.error(`Chromium ${message.type()}: ${message.text()}`);
  });
  const bundleResponses = [];
  page.on('response', (response) => {
    const url = response.url();
    if (url.startsWith(`${origin}/`) && new URL(url).pathname === '/assets/bundle.js') {
      bundleResponses.push({ status: response.status(), response });
    }
  });
  page.on('response', (response) => {
    if (response.url().startsWith(`${origin}/`) && response.status() >= 400) {
      failedAssets.push(`${response.status()} ${new URL(response.url()).pathname}`);
    }
  });
  await page.goto(`${origin}/`, { waitUntil: 'networkidle' });
  // --- Bundle identity binding (browser CI only): the bytes actually served
  // and executed by the page for assets/bundle.js must carry a WASM payload
  // whose SHA-256 equals the pre-recorded source-built web wasm digest.
  // Fail closed with both digests as evidence; no producer download is read
  // here — the expected digest is a pre-recorded CI value. -------------------
  assert.ok(bundleResponses.length > 0, 'the page never fetched assets/bundle.js');
  const bundleServed = bundleResponses[0];
  assert.equal(bundleServed.status, 200, 'assets/bundle.js response status');
  const servedBytes = Buffer.from(await bundleServed.response.body());
  const stagedBundleBytes = await readFile(resolve(root, 'assets/bundle.js'));
  assert.ok(
    servedBytes.equals(stagedBundleBytes),
    'the bundle response served to Chromium differs from the staged assets/bundle.js bytes',
  );
  const servedText = servedBytes.toString('utf8');
  const payloadMatches = [...servedText.matchAll(/"([A-Za-z0-9+/=]{4096,})"/g)]
    .map((match) => Buffer.from(match[1], 'base64'))
    .filter((raw) => raw.subarray(0, 4).toString('latin1') === '\0asm');
  assert.equal(
    payloadMatches.length, 1,
    `expected exactly one embedded WASM payload in the served bundle, found ${payloadMatches.length}`,
  );
  const servedWasmDigest = createHash('sha256').update(payloadMatches[0]).digest('hex');
  assert.equal(
    servedWasmDigest, expectedBundleWasmDigest,
    `the bundle the browser actually loaded embeds WASM ${servedWasmDigest}, ` +
    `which differs from the source-built web wasm ${expectedBundleWasmDigest}`,
  );
  // --- Actual converter WASM observed AND used in Chromium: hash the REAL
  // bytes passed to WebAssembly compile/instantiate (including
  // `new WebAssembly.Module`/`Instance`), then bind the evidence to the
  // SUCCESSFUL WebAssembly instance that exported the Ktav ABI functions
  // `loads`/`dumps` and actually performed the asserted conversion below.
  // A matching-but-unused compilation or literal proves nothing, so the
  // record fails closed unless the converter instance tied to the expected
  // bytes converted. The tree-sitter runtime/grammar wasm compilations, if
  // any, are hashed and verified separately against the supplied expected
  // digests; anything else fails closed (no filename/URL classification). --
  const banner = await page.locator('#candidate-banner').textContent();
  assert.ok(banner.includes('0.9.0 candidate'));
  assert.ok(banner.includes('not released'));
  await page.selectOption('#src-format', 'ktav');
  await page.selectOption('#dst-format', 'json');
  const callCount = () => page.evaluate(() => window.__wasmEvidence.exportCalls.length);
  const loadsStart = await callCount();
  await page.locator('#src-editor .cm-content').fill('service: socks\ncount: 7\n');
  await page.waitForFunction(() => document.querySelector('#dst-editor .cm-content')?.textContent.includes('"count": 7'));
  const loadsEnd = await callCount();
  await page.waitForSelector('#src-editor .tok-key');
  await page.selectOption('#src-format', 'json');
  await page.selectOption('#dst-format', 'ktav');
  const dumpsStart = await callCount();
  await page.locator('#src-editor .cm-content').fill('{"fresh_value":314159}');
  await page.waitForFunction(() => /fresh_value:\s*314159/.test(document.querySelector('#dst-editor .cm-content')?.textContent ?? ''));
  const dumpsEnd = await callCount();
  // Snapshot the synchronous in-page evidence exactly once, after the editor
  // conversion has settled; all Node-side assertions read this snapshot.
  const wasmEvidence = await page.evaluate(() => window.__wasmEvidence);
  const wasmInputs = wasmEvidence.inputs; // actual bytes passed to WebAssembly compilation/instantiation
  const wasmInstances = wasmEvidence.instances; // every successfully created WebAssembly.Instance
  const wasmExportCalls = wasmEvidence.exportCalls; // calls into wrapped instance export functions
  for (const record of wasmInputs) {
    assert.ok(!record.error, `observing the WASM compile input failed for ${record.source || record.kind}: ${record.error}`);
  }
  for (const record of wasmInstances) {
    assert.ok(!record.error, `observing a successful WebAssembly instance failed (${record.origin}): ${record.error}`);
  }
  assert.ok(wasmInputs.length > 0, 'the page never passed any bytes to WebAssembly compilation');
  const hashedInputs = wasmInputs.map((record) => {
    // Digests are computed in-page; Node validates their shape (the bytes
    // themselves are bound via the served-bundle payload hash above).
    assert.match(
      record.digest, /^[0-9a-f]{64}$/,
      `in-page WASM input digest is malformed for ${record.source || record.kind}`,
    );
    return { kind: record.kind, source: record.source, bytes: record.bytes, sha256: record.digest };
  });
  const converterInputs = hashedInputs.filter((input) => input.sha256 === expectedBundleWasmDigest);
  assert.equal(
    converterInputs.length, 1,
    `expected exactly one WebAssembly compilation of the converter wasm bytes (${expectedBundleWasmDigest}) ` +
    `in the page, found ${converterInputs.length} among ${JSON.stringify(hashedInputs)}`,
  );
  const converterInstances = wasmInstances.filter(
    (instance) =>
      instance.module_digest === expectedBundleWasmDigest &&
      ['loads', 'dumps'].every((name) => instance.exports.includes(name)),
  );
  assert.equal(
    converterInstances.length, 1,
    `converter wasm bytes were observed (${expectedBundleWasmDigest}) but the page did not produce exactly ` +
    `one successful WebAssembly instance exporting the Ktav ABI functions loads/dumps from them: ` +
    `${JSON.stringify(wasmInstances)}`,
  );
  const converterInstance = converterInstances[0];
  // Instance-identity gating: the successful converter instance must be
  // uniquely identified by a positive instance_id (no other instance record
  // may carry that id), and export-call evidence must be filtered by that
  // exact id — not by digest alone, which cannot distinguish two instances
  // built from identical wasm bytes. Calls recorded under any other
  // instance_id (or with a missing/invalid id) prove nothing here.
  assert.equal(
    typeof converterInstance.instance_id, 'number',
    `the successful converter instance lacks an instance_id: ${JSON.stringify(converterInstance)}`,
  );
  assert.ok(
    Number.isInteger(converterInstance.instance_id) && converterInstance.instance_id > 0,
    `the successful converter instance has a non-positive instance_id: ${JSON.stringify(converterInstance)}`,
  );
  assert.equal(
    wasmInstances.filter((instance) => instance.instance_id === converterInstance.instance_id).length, 1,
    `instance_id ${converterInstance.instance_id} is not unique across observed instances: ` +
    `${JSON.stringify(wasmInstances)}`,
  );
  const editCalls = (start, end, name) => wasmExportCalls.slice(start, end).filter(
    call => call.instance_id === converterInstance.instance_id && call.name === name);
  const converterExportCalls = [...editCalls(loadsStart, loadsEnd, 'loads'), ...editCalls(dumpsStart, dumpsEnd, 'dumps')];
  assert.ok(
    converterExportCalls.length > 0,
    'the converter wasm instance tied to the expected bytes never performed a conversion: ' +
    `no exported Ktav ABI function was called on instance_id ${converterInstance.instance_id} ` +
    `(${JSON.stringify(wasmExportCalls)})`,
  );
  // Every call attributed to the converter instance must also have been
  // recorded with the expected converter digest; a call record that names the
  // converter's instance_id but a different digest is a wrapper inconsistency
  // and fails closed.
  for (const call of converterExportCalls) {
    assert.equal(
      call.module_digest, expectedBundleWasmDigest,
      `export call on converter instance_id ${converterInstance.instance_id} was recorded with ` +
      `digest ${call.module_digest}, not the expected converter digest ${expectedBundleWasmDigest}`,
    );
  }
  // performed_conversion is derived from the observed instance-scoped calls,
  // not asserted a priori: BOTH Ktav ABI functions loads AND dumps must have
  // been called on this exact successful instance.
  const converterCalledNames = new Set(converterExportCalls.map((call) => call.name));
  const performedConversion = ['loads', 'dumps'].every((name) => converterCalledNames.has(name));
  assert.ok(
    performedConversion,
    'the successful converter instance did not perform the asserted in-browser conversion: ' +
    `both Ktav ABI calls loads and dumps are required on instance_id ${converterInstance.instance_id}, ` +
    `observed calls: ${JSON.stringify(converterExportCalls)}`,
  );
  const expectedRuntimeSet = new Set(expectedRuntimeGrammarDigests);
  const runtimeGrammarInputs = hashedInputs.filter((input) => expectedRuntimeSet.has(input.sha256));
  for (const digest of expectedRuntimeGrammarDigests) {
    assert.ok(
      wasmEvidence.compiled.includes(digest) && runtimeGrammarInputs.some((input) => input.sha256 === digest),
      `expected tree-sitter runtime/grammar wasm ${digest} was never compiled by the page; ` +
      `observed: ${JSON.stringify(hashedInputs)}`,
    );
  }
  const unidentifiedInputs = hashedInputs.filter(
    (input) =>
      input.sha256 !== expectedBundleWasmDigest && !expectedRuntimeSet.has(input.sha256),
  );
  assert.deepEqual(
    unidentifiedInputs, [],
    `unidentified non-converter WASM compilation inputs (neither the converter nor any supplied ` +
    `runtime/grammar digest): ${JSON.stringify(unidentifiedInputs)}`,
  );
  const converterInput = converterInputs[0];
  const bundleBindingRecord = {
    verified: true,
    method: 'sha256 of the embedded WASM payload in the actual HTTP response body for assets/bundle.js loaded by Chromium, compared to the pre-recorded source-built web wasm digest (which is byte-compared against the producer tarball entry as data elsewhere in CI), plus successful-instantiation binding: the exact WebAssembly instance that exported the Ktav ABI functions loads/dumps must have been created from the expected bytes and must have performed the asserted in-browser conversion',
    served_bundle_sha256: createHash('sha256').update(servedBytes).digest('hex'),
    served_bundle_bytes: servedBytes.length,
    embedded_wasm_payload_sha256: servedWasmDigest,
    embedded_wasm_payload_bytes: payloadMatches[0].length,
    expected_source_web_wasm_sha256: expectedBundleWasmDigest,
    observed_converter_wasm_input: {
      ...converterInput,
      method: 'sha256 of the actual bytes passed to a WebAssembly compile/instantiate entry point in the Chromium page (including new WebAssembly.Module/Instance), observed via an init-script wrapper; the input digest is tied to the successful WebAssembly instance that exported the Ktav ABI functions loads/dumps and performed the asserted conversion, so a matching-but-unused compilation cannot pass',
      sha256: converterInput.sha256,
      successful_instance: {
        verified: true,
        instance_id: converterInstance.instance_id,
        module_sha256: converterInstance.module_digest,
        origin: converterInstance.origin,
        exports: converterInstance.exports,
        ktav_abi_exports_present: true,
        exported_calls: converterExportCalls.map((call) => ({ instance_id: call.instance_id, name: call.name })),
        performed_conversion: performedConversion,
      },
    },
    observed_runtime_grammar_wasm_inputs: runtimeGrammarInputs,
    expected_runtime_grammar_wasm_sha256s: expectedRuntimeGrammarDigests,
    observed_wasm_compilation_count: hashedInputs.length,
    bundle_responses_observed: bundleResponses.length,
  };
  await writeFile(process.env.CANDIDATE_BUNDLE_BINDING_OUT, JSON.stringify(bundleBindingRecord, null, 2) + '\n');
  const provenance = await page.locator('#candidate-provenance').innerHTML();
  assert.ok(provenance.includes('/commit/'));
  const commitHref = await page.locator('#candidate-provenance a[href*="/commit/"]').first().getAttribute('href');
  assert.match(commitHref, /\/commit\/[0-9a-f]{40}$/);
  assert.ok(provenance.includes('actions/runs/49731997870'));
  assert.ok(provenance.includes('native-npm-release-packages'));
  const html = await readFile(resolve(root, 'index.html'), 'utf8');
  assert.ok(html.includes('releases/download/v0.8.1/ktav-0.8.1.vsix'));
  assert.ok(!html.includes('releases/download/v0.9.0'));
  for (const command of ['cargo add ktav@0.9.0', 'npm i @ktav-lang/ktav@0.9.0', 'pip install ktav==0.9.0', 'go get github.com/ktav-lang/golang@v0.9.0', 'composer require ktav-lang/ktav:0.9.0', 'io.github.ktav-lang:ktav:0.9.0', 'dotnet add package Ktav --version 0.9.0']) {
    assert.equal(html.split(command).length, 3, command);
  }
  // Staged candidate must not claim the public root; spec links stay
  // stable-0.8-only.
  assert.ok(!html.includes('rel="canonical"'));
  assert.ok(!html.includes('property="og:url"'));
  assert.ok(!html.includes('"url": "https://ktav-lang.github.io/"'));
  assert.ok(html.includes('Spec 0.8 (stable)'));
  // The i18n text bindings for the spec labels must be gone: the RU/ZH
  // translations for these keys lack the '(stable)' marker.
  for (const key of ['nav.spec', 'hero.spec', 'footer.spec']) {
    assert.ok(!html.includes(`data-i18n="${key}"`), key);
  }
  // After RU and ZH locale switches, every spec anchor must still show its
  // explicit stable-0.8 label and point at the stable 0.8 URL.
  const SPEC_URL = 'https://github.com/ktav-lang/spec/blob/main/versions/0.8/spec.md';
  const assertStableSpecLinks = async () => {
    const links = await page.$$eval(`a[href="${SPEC_URL}"]`, (els) => els.map((el) => ({ text: el.textContent.trim(), href: el.getAttribute('href') })));
    assert.equal(links.length, 3);
    for (const link of links) {
      assert.ok(link.text.includes('0.8 (stable)'), link.text);
      assert.equal(link.href, SPEC_URL);
    }
  };
  await assertStableSpecLinks();
  for (const locale of ['ru', 'zh']) {
    await page.click(`.lang-btn[data-lang="${locale}"]`);
    await assertStableSpecLinks();
  }
  await page.click('.lang-btn[data-lang="en"]');
  // The candidate footer link must resolve on the staged artifact: request
  // the root aggregate notice over the same server the page is served from.
  const footerHref = await page.locator('a[href="THIRD_PARTY_NOTICES.txt"]').first().getAttribute('href');
  assert.equal(footerHref, 'THIRD_PARTY_NOTICES.txt');
  const noticeResponse = await page.request.get(`${origin}/THIRD_PARTY_NOTICES.txt`);
  assert.equal(noticeResponse.status(), 200);
  const noticeBody = await noticeResponse.text();
  assert.ok(noticeBody.length > 0);
  assert.ok(noticeBody.includes('0.9.0 candidate'));
  assert.ok(!noticeBody.includes('0.8.1 WASM'));
  // Also fetch it in-page like the footer click would, through the browser.
  const inPage = await page.evaluate(async (url) => (await fetch(url)).text(), `${origin}/THIRD_PARTY_NOTICES.txt`);
  assert.ok(inPage.includes('0.9.0 candidate'));
  assert.deepEqual(errors, []);
  assert.deepEqual(failedAssets, []);
  console.log('Candidate 0.9.0 browser conversion, grammar highlighting, labelling and provenance verified against staged artifact');
} finally {
  await browser.close();
  await new Promise((done, reject) => server.close((error) => error ? reject(error) : done()));
}
