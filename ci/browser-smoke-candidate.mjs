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
// WASM payload with exactly this digest; fail closed otherwise.
const expectedBundleWasmDigest = process.argv[3] || '';
if (!/^[0-9a-f]{64}$/.test(expectedBundleWasmDigest)) {
  console.error('usage: browser-smoke-candidate.mjs STAGE EXPECTED_WEB_WASM_SHA256');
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
  const wasmInputs = []; // actual bytes passed to WebAssembly compilation/instantiation
  await page.exposeFunction('__recordWasmInput', (record) => wasmInputs.push(record));
  // Observe the REAL converter WASM input: patch every WebAssembly compile /
  // instantiate entry point in the page and ship each byte vector (base64)
  // back to Node for hashing, separately from any tree-sitter runtime or
  // grammar wasm the page may also compile. ---------------------------------
  await page.addInitScript(() => {
    const send = (kind, source, bytes) => {
      try {
        const u8 = new Uint8Array(bytes);
        let binary = '';
        for (let i = 0; i < u8.length; i += 0x8000) {
          binary += String.fromCharCode.apply(null, u8.subarray(i, i + 0x8000));
        }
        window.__recordWasmInput({ kind, source, bytes: u8.length, base64: btoa(binary) });
      } catch (error) {
        window.__recordWasmInput({ kind, source, error: String(error) });
      }
    };
    const wrapSync = (name) => {
      const original = WebAssembly[name].bind(WebAssembly);
      WebAssembly[name] = (bufferSource, ...rest) => {
        if (bufferSource instanceof ArrayBuffer || ArrayBuffer.isView(bufferSource)) {
          send(name, `WebAssembly.${name}(buffer)`, bufferSource);
        }
        return original(bufferSource, ...rest);
      };
    };
    wrapSync('compile');
    wrapSync('instantiate');
    const wrapStreaming = (name) => {
      const original = WebAssembly[name].bind(WebAssembly);
      WebAssembly[name] = async (responseOrPromise, ...rest) => {
        const response = await responseOrPromise;
        try {
          const clone = response.clone();
          send(name, `WebAssembly.${name}(${response.url})`, await clone.arrayBuffer());
        } catch (error) {
          window.__recordWasmInput({ kind: name, source: response.url, error: String(error) });
        }
        return original(Promise.resolve(response), ...rest);
      };
    };
    wrapStreaming('compileStreaming');
    wrapStreaming('instantiateStreaming');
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
  // --- Actual converter WASM input observed in Chromium: hash the REAL bytes
  // passed to WebAssembly compile/instantiate (not just the served literal).
  // A bundle could contain a matching unused literal while converting with
  // other bytes, so the observed compilation inputs are the authoritative
  // check. The tree-sitter runtime/grammar wasm compilations, if any, are
  // recorded and hashed separately and must NOT match the converter digest. --
  for (const record of wasmInputs) {
    assert.ok(!record.error, `observing the WASM compile input failed for ${record.source || record.kind}: ${record.error}`);
  }
  assert.ok(wasmInputs.length > 0, 'the page never passed any bytes to WebAssembly compilation');
  const hashedInputs = wasmInputs.map((record) => ({
    kind: record.kind,
    source: record.source,
    bytes: record.bytes,
    sha256: createHash('sha256').update(Buffer.from(record.base64, 'base64')).digest('hex'),
  }));
  const converterInputs = hashedInputs.filter((input) => input.sha256 === expectedBundleWasmDigest);
  assert.equal(
    converterInputs.length, 1,
    `expected exactly one WebAssembly compilation of the converter wasm bytes (${expectedBundleWasmDigest}) ` +
    `in the page, found ${converterInputs.length} among ${JSON.stringify(hashedInputs)}`,
  );
  const treeSitterInputs = hashedInputs.filter((input) => input.sha256 !== expectedBundleWasmDigest);
  for (const input of treeSitterInputs) {
    assert.match(
      input.source || '', /tree-sitter|\.wasm$/,
      `unidentified non-converter WASM compilation input: ${JSON.stringify(input)}`,
    );
  }
  const converterInput = converterInputs[0];
  const bundleBindingRecord = {
    verified: true,
    method: 'sha256 of the embedded WASM payload in the actual HTTP response body for assets/bundle.js loaded by Chromium, compared to the pre-recorded source-built web wasm digest (which is byte-compared against the producer tarball entry as data elsewhere in CI)',
    served_bundle_sha256: createHash('sha256').update(servedBytes).digest('hex'),
    served_bundle_bytes: servedBytes.length,
    embedded_wasm_payload_sha256: servedWasmDigest,
    embedded_wasm_payload_bytes: payloadMatches[0].length,
    expected_source_web_wasm_sha256: expectedBundleWasmDigest,
    observed_converter_wasm_input: {
      ...converterInput,
      method: 'sha256 of the actual bytes passed to a WebAssembly compile/instantiate entry point in the Chromium page, observed via an init-script wrapper; proves the converter ran on the expected bytes, not merely that a matching literal was present',
    },
    observed_non_converter_wasm_inputs: treeSitterInputs,
    observed_wasm_compilation_count: hashedInputs.length,
    bundle_responses_observed: bundleResponses.length,
  };
  await writeFile(process.env.CANDIDATE_BUNDLE_BINDING_OUT, JSON.stringify(bundleBindingRecord, null, 2) + '\n');
  const banner = await page.locator('#candidate-banner').textContent();
  assert.ok(banner.includes('0.9.0 candidate'));
  assert.ok(banner.includes('not released'));
  await page.selectOption('#src-format', 'ktav');
  await page.selectOption('#dst-format', 'json');
  await page.locator('#src-editor .cm-content').fill('service: socks\ncount: 7\n');
  await page.waitForFunction(() => document.querySelector('#dst-editor .cm-content')?.textContent.includes('"count": 7'));
  await page.waitForSelector('#src-editor .tok-key');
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
