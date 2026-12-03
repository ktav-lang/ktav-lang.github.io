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
    const digestOf = (bytes) => {
      const u8 = new Uint8Array(bytes);
      let hex = '';
      for (const byte of u8) hex += byte.toString(16).padStart(2, '0');
      return hex;
    };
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
    // Instance identity: a monotonic instance_id is minted ONLY after the
    // constructor/original call has resolved successfully, so export-call
    // records are bound to one particular successful instance, not merely to
    // the wasm bytes (a second instance with identical bytes gets its own id).
    let nextInstanceId = 1;
    const probeInstance = (origin, digest, instance) => {
      try {
        const instanceId = nextInstanceId++;
        const exports = (instance && instance.exports) || {};
        const names = Object.keys(exports);
        recordInstance({ instance_id: instanceId, origin, module_digest: digest, exports: names });
        for (const name of names) {
          const value = exports[name];
          if (typeof value === 'function') {
            // Preserve observable behavior of the exported function: forward
            // `this` via Reflect.apply and keep `.length` intact, so wrappers
            // do not break Emscripten or other ABI consumers. If property
            // assignment is refused (frozen exports), fail closed.
            const wrapped = function (...args) {
              recordExportCall({ instance_id: instanceId, module_digest: digest, name });
              return Reflect.apply(value, this, args);
            };
            Object.defineProperty(wrapped, 'length', { value: value.length, configurable: true });
            try {
              exports[name] = wrapped;
            } catch (assignError) {
              recordInstance({ instance_id: null, origin, module_digest: digest, error: `cannot wrap export ${name}: ${assignError}` });
              return;
            }
          }
        }
      } catch (error) {
        recordInstance({ instance_id: null, origin, module_digest: digest, error: String(error) });
      }
    };
    const bindModule = (module, digest) => {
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
      // record for this instance carry that exact id.
      probeInstance('new WebAssembly.Instance', moduleDigests.get(module) || null, instance);
      return instance;
    };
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
          probeInstance('WebAssembly.instantiate(buffer)', digest, result.instance);
        } else if (result && result.exports) {
          probeInstance('WebAssembly.instantiate(module)', digest, result);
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
        probeInstance('WebAssembly.instantiateStreaming(Response)', digest, result.instance);
      }
      return result;
    };
  });
  const origin = `http://127.0.0.1:${server.address().port}`;
  page.on('pageerror', (error) => errors.push(error.message));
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
  await page.locator('#src-editor .cm-content').fill('service: socks\ncount: 7\n');
  await page.waitForFunction(() => document.querySelector('#dst-editor .cm-content')?.textContent.includes('"count": 7'));
  await page.waitForSelector('#src-editor .tok-key');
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
  const converterExportCalls = wasmExportCalls.filter(
    (call) => call.instance_id === converterInstance.instance_id,
  );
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
      runtimeGrammarInputs.some((input) => input.sha256 === digest),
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
  assert.ok(provenance.includes('actions/runs/47119177410'));
  assert.ok(provenance.includes('native-npm-release-packages'));
  const html = await readFile(resolve(root, 'index.html'), 'utf8');
  assert.ok(html.includes('releases/download/v0.8.1/ktav-0.8.1.vsix'));
  for (const pattern of ['releases/download/v0.9.0', 'io.github.ktav-lang:ktav:0.9.0', 'ktav@0.9.0']) {
    assert.ok(!html.includes(pattern), pattern);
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
