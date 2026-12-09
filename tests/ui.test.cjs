/* Exercise the actual frontend and API together, without paid models or broker accounts. */
const { test, before, after } = require('node:test');
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { readFileSync, mkdtempSync, rmSync } = require('node:fs');
const { tmpdir } = require('node:os');
const path = require('node:path');
const { JSDOM } = require('jsdom');
const net = require('node:net');
const { randomBytes } = require('node:crypto');
const stopToken = randomBytes(24).toString('hex');
let base;
let server, temp;
const windows = [];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(predicate) {
  for (let i = 0; i < 200; i++) {
    if (await predicate()) return;
    await sleep(25);
  }
  throw Error('Timed out waiting for UI state');
}
before(async () => {
  temp = mkdtempSync(path.join(tmpdir(), 'folio-ui-'));
  const port = await new Promise((resolve, reject) => {
    const socket = net.createServer();
    socket.on('error', reject);
    socket.listen(0, '127.0.0.1', () => {
      const selected = socket.address().port;
      socket.close(() => resolve(selected));
    });
  });
  base = `http://127.0.0.1:${port}`;
  const python =
    process.env.TEST_PYTHON ||
    (process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python');
  server = spawn(
    python,
    ['-m', 'uvicorn', 'tests.serve_fixture:app', '--host', '127.0.0.1', '--port', String(port)],
    {
      env: {
        ...process.env,
        TEST_DATABASE: path.join(temp, 'test.db'),
        TEST_BASE_URL: base,
        TEST_STOP_TOKEN: stopToken,
      },
      stdio: 'pipe',
    },
  );
  // Drain structured stdout logs so the isolated server cannot block on a full pipe.
  server.stdout.resume();
  let serverLog = '';
  server.stderr.on('data', (chunk) => {
    serverLog += chunk.toString();
  });
  await until(async () => {
    if (server.exitCode !== null) throw new Error('Test server exited: ' + serverLog);
    try {
      return (await fetch(base + '/health', { signal: AbortSignal.timeout(1000) })).ok;
    } catch {
      return false;
    }
  });
});
after(async () => {
  await sleep(100);
  for (const w of windows) w.close();
  if (server) {
    const exited = new Promise((resolve) => {
      if (server.exitCode !== null || server.signalCode !== null) resolve();
      else server.once('exit', resolve);
    });
    try {
      await fetch(base + '/__test_shutdown', {
        method: 'POST',
        headers: { Authorization: 'Bearer ' + stopToken },
        signal: AbortSignal.timeout(2000),
      });
    } catch {
      server.kill();
    }
    await Promise.race([exited, sleep(3000)]);
    server.stdin.destroy();
    server.stdout.destroy();
    server.stderr.destroy();
    server.unref();
  }
  if (temp && path.resolve(temp).startsWith(path.resolve(tmpdir(), 'folio-ui-'))) {
    rmSync(temp, { recursive: true, force: true });
  }
});
async function ui(authConfig = null) {
  const html = readFileSync('folio/static/index.html', 'utf8');
  const dom = new JSDOM(html, { url: base, runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  windows.push(w);
  let cookie = '';
  w.TextDecoder = TextDecoder;
  w.AbortController = AbortController;
  w.WebSocket = class extends require('ws') {
    constructor(url) {
      super(String(url), { headers: { Cookie: cookie, Origin: base } });
    }
  };
  w.confirm = () => true;
  w.HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
  w.HTMLDialogElement.prototype.close = function () {
    this.open = false;
  };
  w.fetch = async (url, opts = {}) => {
    if (authConfig && url === '/api/auth/config')
      return new Response(JSON.stringify(authConfig), {
        headers: { 'Content-Type': 'application/json' },
      });
    const response = await fetch(new URL(url, base), {
      ...opts,
      headers: { ...opts.headers, Cookie: cookie, Origin: base },
    });
    const value = response.headers.get('set-cookie');
    if (value) cookie = value.split(';')[0];
    return response;
  };
  for (const asset of [
    'vendor/marked.umd.js',
    'vendor/purify.min.js',
    'icons.js',
    'markdown.js',
    'device-chat.js',
  ]) {
    w.eval(readFileSync('folio/static/' + asset, 'utf8'));
  }
  w.eval(
    readFileSync('folio/static/app.js', 'utf8') +
      '\nwindow.__testFormat = format; window.__chatTest = { addMessage, responseRenderer, scrollChat };',
  );
  await until(
    () =>
      !w.document.getElementById('auth-screen').hidden &&
      !w.document.getElementById('demo-button').disabled,
  );
  return { dom, w, $: (id) => w.document.getElementById(id) };
}
test('new workspace guides broker, CSV and sample setup and adapts chat to available data', async () => {
  const { w, $ } = await ui();
  $('auth-toggle').click();
  $('email').value = `onboarding-${randomBytes(5).toString('hex')}@example.com`;
  $('password').value = 'test-password-123';
  $('auth-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
  await until(() => !$('app-shell').hidden);
  assert.equal($('portfolio-onboarding').hidden, false);
  assert.equal($('portfolio-content').hidden, true);
  assert.ok($('onboarding-connect') && $('onboarding-import') && $('onboarding-sample'));
  w.location.hash = 'chat';
  await until(() => !$('page-chat').hidden);
  assert.equal($('chat-messages').textContent.includes('largest holding'), false);
  assert.match($('chat-messages').textContent, /Add holdings/);
  w.location.hash = 'overview';
  await until(() => !$('page-overview').hidden);
  $('onboarding-connect').click();
  await until(() => !$('page-connections').hidden);
  await until(() => $('connections-list').textContent.includes('No successful sync yet'));
  assert.match($('connections-list').textContent, /No successful sync yet/);
  w.location.hash = 'overview';
  await until(() => !$('page-overview').hidden);
  $('onboarding-import').click();
  assert.equal($('import-dialog').open, true);
  $('close-import').click();
  $('onboarding-sample').click();
  await until(() => $('portfolio-onboarding').hidden);
  assert.equal($('portfolio-content').hidden, false);
  assert.equal($('holdings-body').children.length, 6);
  assert.match($('chat-messages').textContent, /Research/);
  $('import-top').click();
  $('source-name').value = 'My real portfolio';
  const csv = 'Symbol,Quantity,Average Price,Last Price\nTCS,2,100,120';
  const file = new w.File([csv], 'holdings.csv', { type: 'text/csv' });
  file.text = async () => csv;
  Object.defineProperty($('csv-file'), 'files', { configurable: true, value: [file] });
  $('import-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
  await until(() => !$('import-dialog').open && $('holdings-body').children.length === 1);
  w.location.hash = 'connections';
  await until(() => $('sources-list').textContent.includes('My real portfolio'));
  assert.equal($('connections-list').textContent.includes('Load sample'), false);
  const portfolio = await (await w.fetch('/api/portfolio')).json();
  assert.equal(portfolio.sample, false);
  assert.equal(portfolio.holdings.length, 1);
  assert.match($('data-notice').textContent, /Latest snapshot/);
  const denied = await w.fetch('/api/portfolio/sample', {
    method: 'POST',
    headers: { 'X-Folio': '1' },
  });
  assert.equal(denied.status, 409);
});

test('sample onboarding renders actual calculated holdings and searchable rows', async () => {
  const { dom, $ } = await ui();
  $('demo-button').click();
  await until(() => $('holdings-body').children.length === 6);
  assert.equal($('app-shell').hidden, false);
  assert.match($('data-notice').textContent, /sample portfolio/);
  assert.match($('stats').textContent, /₹/);
  $('holdings-search').value = 'INFY';
  $('holdings-search').dispatchEvent(new dom.window.Event('input'));
  assert.equal($('holdings-body').children.length, 1);
  assert.match($('holdings-body').textContent, /INFY/);
  await sleep(50);
});
test('portfolio lens reflects snapshot weights and holdings sorting preserves filtering', async () => {
  const { w, $ } = await ui();
  $('demo-button').click();
  await until(() => $('holdings-body').children.length === 6);
  const portfolio = await (await w.fetch('/api/portfolio')).json();
  const ranked = [...portfolio.holdings].sort((a, b) => b.weight - a.weight);
  const topWeight = ranked.slice(0, 3).reduce((sum, h) => sum + h.weight, 0);
  assert.ok($('portfolio-lens').textContent.includes(`${topWeight.toFixed(1)}% in your top 3`));
  assert.equal($('portfolio-lens').querySelectorAll('.lens-position').length, 3);
  assert.equal(
    $('holdings-body').querySelector('.holding-link strong').textContent,
    ranked[0].symbol,
  );
  $('holdings-sort').value = 'symbol';
  $('holdings-sort').dispatchEvent(new w.Event('change'));
  const symbols = [...$('holdings-body').querySelectorAll('.holding-link strong')].map(
    (n) => n.textContent,
  );
  assert.deepEqual(symbols, [...symbols].sort());
  $('holdings-search').value = 'INFY';
  $('holdings-search').dispatchEvent(new w.Event('input'));
  assert.equal($('holdings-count').textContent, '1 of 6 holdings');
  $('portfolio-lens').querySelector('button').click();
  await until(() => !$('page-chat').hidden);
  await until(() => $('chat-input').value.includes('three largest holdings'));
  assert.match($('chat-input').value, /three largest holdings/);
});

test('chat streams a real API tool cycle, records activity, and reloads conversation', async () => {
  const { dom, w, $ } = await ui();
  $('demo-button').click();
  await until(() => $('holdings-body').children.length === 6);
  w.location.hash = 'chat';
  await until(() => !$('page-chat').hidden);
  $('chat-input').value = 'Explain my portfolio';
  $('chat-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
  await until(() => $('chat-messages').textContent.includes('calculated view'));
  await until(() => $('stop-button').hidden);
  assert.match($('chat-messages').textContent, /Reading your portfolio/);
  assert.equal(
    $('chat-messages').querySelector(
      '.tool-trace details, .tool-trace summary, .tool-trace .tool-chip',
    ),
    null,
  );
  await until(() => $('conversation-list').querySelector('button'));
  assert.ok($('conversation-list').querySelector('button'));
  $('conversation-list').querySelector('button').click();
  await until(() => $('chat-messages').textContent.includes('calculated view'));
  w.location.hash = 'activity';
  await until(() => $('activity-list').textContent.includes('completed'));
  assert.match($('activity-list').textContent, /Reading your portfolio/);
  await sleep(50);
});
test('Google login shows honest setup state and hides password forms in managed mode', async () => {
  const setup = await ui({ provider: 'supabase_google', google_ready: false });
  assert.equal(setup.$('google-signin').hidden, false);
  assert.equal(setup.$('google-signin').disabled, true);
  assert.equal(setup.$('auth-form').hidden, true);
  assert.equal(setup.$('auth-toggle').hidden, true);
  assert.match(setup.$('google-signin-note').textContent, /being set up/);
  assert.equal(setup.$('demo-button').disabled, false);
  const ready = await ui({ provider: 'supabase_google', google_ready: true });
  assert.equal(ready.$('google-signin').disabled, false);
  assert.match(ready.$('google-signin-note').textContent, /password stays with Google/);
});

test('response actions are icon-only and feedback persists, switches and clears', async () => {
  const { w, $ } = await ui();
  $('demo-button').click();
  await until(() => $('holdings-body').children.length === 6);
  w.location.hash = 'chat';
  await until(() => !$('page-chat').hidden);
  let copied;
  Object.defineProperty(w.navigator, 'clipboard', {
    configurable: true,
    value: {
      writeText: async (text) => {
        copied = text;
      },
    },
  });
  $('chat-input').value = 'Explain my portfolio';
  $('chat-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
  await until(() => $('chat-messages').querySelector('.message-actions'));
  const actions = () => $('chat-messages').querySelector('.assistant .message-actions');
  const up = () => actions().querySelector('[data-rating="up"]');
  const down = () => actions().querySelector('[data-rating="down"]');
  assert.equal(actions().querySelectorAll('button').length, 3);
  assert.equal(actions().textContent, '');
  assert.equal($('chat-messages').querySelector('.user .message-actions'), null);
  actions().querySelector('[aria-label="Copy response"]').click();
  await until(() => copied && copied.includes('calculated view'));
  up().click();
  await until(() => up().getAttribute('aria-pressed') === 'true' && !up().disabled);
  assert.equal(down().getAttribute('aria-pressed'), 'false');
  await until(() => $('conversation-list').querySelector('button'));
  const oldActions = actions();
  $('conversation-list').querySelector('button').click();
  await until(() => actions() && actions() !== oldActions);
  assert.equal(up().getAttribute('aria-pressed'), 'true');
  down().click();
  await until(() => down().getAttribute('aria-pressed') === 'true' && !down().disabled);
  assert.equal(up().getAttribute('aria-pressed'), 'false');
  down().click();
  await until(() => down().getAttribute('aria-pressed') === 'false' && !down().disabled);
});

test('alert form proposes and confirmation activates through actual API', async () => {
  const { dom, w, $ } = await ui();
  $('demo-button').click();
  await until(() => $('holdings-body').children.length === 6);
  w.location.hash = 'alerts';
  await until(() => !$('page-alerts').hidden);
  $('alert-symbol').value = 'INFY';
  $('alert-price').value = '1600';
  $('alert-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
  await until(() => $('alerts-list').textContent.includes('pending'));
  const confirm = [...$('alerts-list').querySelectorAll('button')].find(
    (b) => b.textContent === 'Confirm alert',
  );
  assert.ok(confirm);
  confirm.click();
  await until(() => $('alerts-list').textContent.includes('active'));
  assert.equal($('alerts-list').textContent.includes('Confirm alert'), false);
  await sleep(50);
});
test('connections render setup limits and model content cannot inject HTML', async () => {
  const { dom, w, $ } = await ui();
  $('demo-button').click();
  await until(() => $('holdings-body').children.length === 6);
  w.location.hash = 'connections';
  await until(() => $('connections-list').children.length === 6);
  assert.match($('connections-list').textContent, /One active broker/);
  assert.match($('connections-list').textContent, /No paid fallback/);
  const node = w.document.createElement('div');
  w.__testFormat('<script>alert(1)</script>\n\n**Safe** [source](https://example.com)', node);
  assert.equal(node.querySelector('script'), null);
  assert.equal(node.querySelector('strong').textContent, 'Safe');
  assert.equal(node.querySelector('a').rel, 'noopener noreferrer');
  await sleep(50);
});

test('reading older messages is preserved until Latest messages is clicked', async () => {
  const { w, $ } = await ui();
  const pane = $('chat-messages');
  Object.defineProperties(pane, {
    scrollHeight: { value: 2000, configurable: true },
    clientHeight: { value: 400, configurable: true },
  });
  pane.scrollTop = 240;
  pane.dispatchEvent(new w.Event('scroll'));
  w.__chatTest.scrollChat();
  assert.equal(pane.scrollTop, 240);
  assert.equal($('jump-latest').hidden, false);
  $('jump-latest').click();
  assert.equal(pane.scrollTop, 2000);
  assert.equal($('jump-latest').hidden, true);
});

test('streaming formats Markdown immediately and preserves existing paragraphs safely', async () => {
  const { w, $ } = await ui();
  const message = w.__chatTest.addMessage('assistant', '', true);
  const renderer = w.__chatTest.responseRenderer(message.body);
  renderer.append('Hello ');
  await until(() => message.body.textContent.trim() === 'Hello');
  const original = message.body.firstChild;
  renderer.append('**there** <script>bad()</script>');
  await until(() => message.body.textContent.includes('there'));
  assert.equal(message.body.firstChild, original);
  assert.equal(message.body.querySelector('strong').textContent, 'there');
  assert.equal(message.body.textContent.includes('**'), false);
  assert.equal(message.body.querySelector('script'), null);
  await renderer.finish();
  assert.equal(message.body.querySelector('strong').textContent, 'there');
  assert.equal(message.body.querySelector('script'), null);
  assert.equal(message.root.classList.contains('message-enter'), true);
  assert.equal(
    w.__chatTest.addMessage('user', 'hi').root.getAttribute('aria-label'),
    'Your message',
  );
});

test('split Markdown markers format before completion, including headings, lists and code', async () => {
  const { w } = await ui();
  const message = w.__chatTest.addMessage('assistant', '', true);
  const renderer = w.__chatTest.responseRenderer(message.body);
  renderer.append('##');
  await sleep(30);
  assert.equal(message.body.textContent.includes('##'), false);
  renderer.append(' Portfolio\n\n**Concen');
  await until(() => message.body.querySelector('strong'));
  assert.equal(message.body.querySelector('h2').textContent, 'Portfolio');
  assert.equal(message.body.querySelector('strong').textContent, 'Concen');
  const heading = message.body.querySelector('h2');
  renderer.append('tration**\n\n* First point\n* Second point\n\n```js\nconst x = "**literal**";');
  await until(() => message.body.querySelector('pre code'));
  assert.equal(message.body.querySelector('h2'), heading);
  assert.equal(message.body.querySelector('strong').textContent, 'Concentration');
  assert.equal(message.body.querySelectorAll('li').length, 2);
  assert.equal(message.body.querySelector('li').textContent, 'First point');
  assert.match(message.body.querySelector('code').textContent, /\*\*literal\*\*/);
  renderer.append('\n```');
  await renderer.finish();
  assert.equal(message.body.querySelectorAll('pre').length, 1);
});

test('assistant Markdown renders tables and lists while rejecting active HTML and unsafe links', async () => {
  const { w } = await ui();
  const node = w.document.createElement('div');
  w.__testFormat(
    '## Snapshot\n\n| Holding | Weight |\n| --- | --- |\n| INFY | 20% |\n\n- First point\n- Second point\n\n<img src="https://tracker.invalid/x" onerror="alert(1)">\n\n[bad](javascript:alert(1)) <iframe src="https://evil.invalid"></iframe>',
    node,
  );
  assert.ok(node.querySelector('h2'));
  assert.equal(node.querySelectorAll('tbody tr').length, 1);
  assert.equal(node.querySelectorAll('li').length, 2);
  assert.equal(node.querySelector('.rich-table').tabIndex, 0);
  assert.equal(node.querySelector('img,iframe,script'), null);
  assert.equal(node.querySelector('a[href^="javascript:"]'), null);
});

test('suggestions prepare messages and searchable history reopens chats on any screen', async () => {
  const { w, $ } = await ui();
  $('demo-button').click();
  await until(() => $('holdings-body').children.length === 6);
  w.location.hash = 'chat';
  await until(() => !$('page-chat').hidden);
  assert.equal(
    w.document.querySelector('nav a[data-page="chat"]').getAttribute('aria-current'),
    'page',
  );
  $('chat-messages').querySelector('.suggestion-button').click();
  await until(() => $('chat-input').value.includes('concentrations'));
  assert.equal($('send-button').disabled, false);
  $('chat-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
  await until(() => $('stop-button').hidden && $('conversation-list').querySelector('button'));
  assert.equal($('send-button').disabled, true);
  $('new-chat').click();
  await until(() => !!$('chat-messages').querySelector('.chat-welcome'));
  assert.equal($('history-dialog').open, false);
  $('open-history').click();
  await until(() => $('history-dialog').open);
  assert.equal(w.document.activeElement.id, 'history-search');
  $('history-search').value = 'unmatched history query';
  $('history-search').dispatchEvent(new w.Event('input'));
  assert.equal($('history-empty').hidden, false);
  assert.equal($('conversation-list').querySelector('button').hidden, true);
  $('history-search').value = '';
  $('history-search').dispatchEvent(new w.Event('input'));
  $('conversation-list').querySelector('button').click();
  await until(() => $('chat-messages').textContent.includes('calculated view'));
  await until(() => !$('history-dialog').open);
  assert.equal(
    $('conversation-list').querySelector('.active').getAttribute('aria-current'),
    'true',
  );
});

test('connecting, tool activity and writing stay inside the composer throughout a delayed stream', async () => {
  const { w, $ } = await ui();
  $('demo-button').click();
  await until(() => $('holdings-body').children.length === 6);
  w.location.hash = 'chat';
  await until(() => !$('page-chat').hidden);
  const originalFetch = w.fetch;
  let stream;
  w.fetch = (url, options) =>
    url === '/api/chat'
      ? Promise.resolve(
          new Response(
            new ReadableStream({
              start(controller) {
                stream = controller;
              },
            }),
            { headers: { 'Content-Type': 'text/event-stream' } },
          ),
        )
      : originalFetch(url, options);
  const emit = (event) =>
    stream.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(event)}\n\n`));
  $('chat-input').value = 'Explain my holdings';
  $('chat-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
  await until(() => stream && $('chat-status').textContent.includes('Connecting'));
  assert.equal($('chat-status').closest('form'), $('chat-form'));
  assert.equal($('chat-form').dataset.busy, 'true');
  assert.equal($('stop-button').hidden, false);
  emit({ type: 'tool_start', name: 'get_portfolio' });
  await until(() => $('chat-status').textContent.includes('Reading your portfolio'));
  const trace = $('chat-messages').querySelector('.tool-trace');
  assert.equal(trace.querySelector('.tool-shimmer').textContent, 'Reading your portfolio');
  assert.equal(trace.tagName, 'DIV');
  assert.equal(trace.getAttribute('role'), 'status');
  assert.equal(trace.querySelector('details, summary, button, a, [tabindex]'), null);
  const originalActivity = trace.innerHTML;
  trace.click();
  assert.equal(trace.innerHTML, originalActivity);
  emit({ type: 'tool_end', name: 'get_portfolio', status: 'ok', duration_ms: 120 });
  assert.ok(trace.querySelector('.tool-shimmer')); // Continue while the model processes tool results.
  assert.equal(trace.querySelector('.tool-activity-label').textContent, 'Reading your portfolio');
  assert.equal(trace.textContent.includes('step completed'), false);
  emit({ type: 'delta', text: 'I checked your holdings. ' });
  await until(() => !trace.querySelector('.tool-shimmer'));
  assert.equal(trace.querySelector('details, summary, .tool-chip'), null);
  assert.equal(trace.textContent.includes('done'), false);
  emit({ type: 'tool_start', name: 'search_web' });
  await until(() => trace.querySelector('.tool-shimmer'));
  assert.equal(trace.querySelector('.tool-shimmer').textContent, 'Searching the web');
  emit({ type: 'tool_end', name: 'search_web', status: 'error', duration_ms: 50 });
  await until(() =>
    trace.querySelector('.tool-activity-label').textContent.includes('unavailable'),
  );
  assert.match(
    trace.querySelector('.tool-activity-label').textContent,
    /Reading your portfolio.*unavailable/,
  );
  emit({ type: 'tool_start', name: 'search_web' });
  await until(
    () => trace.querySelector('.tool-activity-label').textContent === 'Searching the web',
  );
  emit({ type: 'tool_end', name: 'search_web', status: 'ok', duration_ms: 80 });
  await until(() =>
    trace.querySelector('.tool-activity-label').textContent.includes('Reading your portfolio'),
  );
  assert.equal((trace.textContent.match(/Searching the web/g) || []).length, 1);
  assert.equal(trace.textContent.includes('unavailable'), false);
  emit({ type: 'tool_start', name: 'search_web' });
  await until(
    () => trace.querySelector('.tool-activity-label').textContent === 'Searching the web',
  );
  emit({ type: 'tool_end', name: 'search_web', status: 'error', duration_ms: 50 });
  await until(() =>
    trace.querySelector('.tool-activity-label').textContent.includes('Reading your portfolio'),
  );
  assert.equal((trace.textContent.match(/Searching the web/g) || []).length, 1);
  assert.equal(trace.textContent.includes('unavailable'), false);
  emit({ type: 'tool_start', name: 'get_watchlist' });
  await until(() => trace.querySelector('.tool-shimmer'));
  emit({ type: 'delta', text: 'Here is your portfolio.' });
  await until(() => $('chat-status').textContent === 'Folio is writing…');
  assert.equal(
    $('chat-status').closest('.composer-context').parentElement.className,
    'composer-bottom',
  );
  emit({ type: 'done' });
  stream.close();
  await until(() => $('stop-button').hidden);
  assert.equal($('chat-status').textContent, '');
  assert.equal($('chat-form').dataset.busy, undefined);
  assert.equal(trace.querySelector('.tool-shimmer'), null);
  assert.match(
    trace.querySelector('.tool-activity-label').textContent,
    /Reading your watchlist · interrupted/,
  );
});

test('web citations link retrieved evidence and persist when reopening history', async () => {
  const { w, $ } = await ui();
  $('demo-button').click();
  await until(() => $('holdings-body').children.length === 6);
  w.location.hash = 'chat';
  await until(() => !$('page-chat').hidden);
  $('chat-input').value = 'Research citation fixture';
  $('chat-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
  await until(() => $('chat-messages').querySelector('a.citation') && $('stop-button').hidden);
  let citation = $('chat-messages').querySelector('a.citation');
  assert.equal(citation.textContent, '[1]');
  assert.equal(citation.href, 'https://example.com/report');
  assert.equal(citation.rel, 'noopener noreferrer');
  assert.match($('chat-messages').querySelector('.source-card').textContent, /Search snippet/);
  $('open-history').click();
  await until(() => $('history-dialog').open);
  $('conversation-list').querySelector('button').click();
  await until(() => !$('history-dialog').open);
  citation = $('chat-messages').querySelector('a.citation');
  assert.equal(citation.href, 'https://example.com/report');
  assert.ok($('chat-messages').querySelector('.message-sources'));
  const node = w.document.createElement('div');
  node._folioSources = [{ id: '1', title: 'Report', url: 'https://example.com/report' }];
  node._researchActive = true;
  w.__testFormat('Claim [1]. [Fake](https://unverified.invalid/x). `[1]`', node);
  assert.equal(node.querySelectorAll('a').length, 1);
  assert.equal(node.querySelector('code').textContent, '[1]');
});

test('unconfigured connections explain availability without exposing server setup instructions', async () => {
  const { w, $ } = await ui();
  $('demo-button').click();
  await until(() => $('holdings-body').children.length === 6);
  w.location.hash = 'connections';
  await until(() => $('connections-list').children.length === 6);
  const card = $('connections-list').children[1];
  assert.equal(card.querySelector('button').textContent, 'Connection details');
  card.querySelector('button').click();
  await until(() => $('setup-dialog').open);
  assert.equal($('setup-title').textContent, 'Zerodha connection unavailable');
  assert.match($('setup-description').textContent, /import a holdings CSV/);
  $('setup-dialog').close();
  for (const index of [1, 5]) {
    $('connections-list').children[index].querySelector('button').click();
    await until(() => $('setup-dialog').open);
    assert.doesNotMatch(
      $('setup-dialog').textContent,
      /\.env|API_KEY|API_SECRET|BASE_URL|SEARCH_PROVIDER|WHATSAPP_|restart the server/i,
    );
    $('setup-dialog').close();
  }
  assert.equal(
    $('connections-list').children[3].querySelector('button').textContent,
    'Connect Telegram',
  );
  assert.equal($('connections-list').children[3].querySelector('button').disabled, true);
  assert.equal($('toast').hidden, true);
});

test('OpenAlgo connection form verifies, clears secrets and preserves the dialog on failure', async () => {
  const { w, $ } = await ui();
  $('auth-toggle').click();
  $('email').value = `connection-${randomBytes(5).toString('hex')}@example.com`;
  $('password').value = 'test-password-123';
  $('auth-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
  await until(() => !$('app-shell').hidden);
  w.location.hash = 'connections';
  await until(() => $('connections-list').children.length === 6);
  const open = () => $('connections-list').children[2].querySelector('button').click();
  open();
  assert.equal($('openalgo-dialog').open, true);
  assert.equal($('openalgo-key').type, 'password');
  const originalFetch = w.fetch;
  let fail = true;
  let submitted;
  w.fetch = async (url, opts) => {
    if (url === '/api/connections/openalgo' && opts.method === 'POST') {
      submitted = JSON.parse(opts.body);
      return new Response(
        JSON.stringify(
          fail ? { detail: 'Broker session expired. Sign in to OpenAlgo again.' } : { holdings: 3 },
        ),
        { status: fail ? 422 : 200 },
      );
    }
    return originalFetch(url, opts);
  };
  const submit = () => {
    $('openalgo-url').value = 'https://broker.example.com';
    $('openalgo-key').value = 'private-fixture-key';
    $('openalgo-form').dispatchEvent(new w.Event('submit', { bubbles: true, cancelable: true }));
  };
  submit();
  await until(() => !$('openalgo-error').hidden);
  assert.match($('openalgo-error').textContent, /Broker session expired/);
  assert.equal($('openalgo-key').value, '');
  assert.equal($('openalgo-dialog').open, true);
  assert.deepEqual(submitted, {
    base_url: 'https://broker.example.com',
    api_key: 'private-fixture-key',
  });
  fail = false;
  submit();
  await until(() => !$('openalgo-dialog').open);
  await until(() => $('toast').textContent.includes('Imported 3 holdings'));
  assert.equal($('openalgo-key').value, '');
});

test('chat mode is opt-in, loads only on Enable, routes locally and unloads on Standard', async () => {
  const { w, $ } = await ui();
  let ready = null;
  let loads = 0;
  let localTurns = 0;
  let standardTurns = 0;
  const originalFetch = w.fetch;
  w.fetch = (url, options) => {
    if (url === '/api/chat') standardTurns++;
    return originalFetch(url, options);
  };
  w.FolioDevice = {
    readyModel: () => ready,
    terminate: () => {
      ready = null;
    },
    unload: async () => {
      ready = null;
    },
    clearCache: async () => {
      ready = null;
    },
    load: async (selected, progress) => {
      loads++;
      progress({ progress: 0.5 });
      ready = selected;
    },
    chat: async (body, event) => {
      localTurns++;
      event({ type: 'delta', text: 'A locally generated response.' });
      event({ type: 'done', status: 'completed' });
    },
  };
  $('auth-toggle').click();
  $('email').value = `device-${randomBytes(5).toString('hex')}@example.com`;
  $('password').value = 'test-password-123';
  $('auth-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
  await until(() => !$('app-shell').hidden);
  w.location.hash = 'chat';
  await until(() => !$('page-chat').hidden);
  assert.equal($('chat-mode').value, 'standard');
  assert.equal(loads, 0);
  $('chat-mode').value = 'device';
  $('chat-mode').dispatchEvent(new w.Event('change'));
  await until(() => $('device-model').options.length === 2);
  assert.equal(loads, 0);
  assert.match($('device-size').textContent, /GB download/);
  assert.match($('device-panel').textContent, /history and connected tools still use\s+Folio/);
  $('chat-input').value = 'Hi';
  $('chat-input').dispatchEvent(new w.Event('input'));
  assert.equal($('send-button').disabled, true);
  $('device-enable').click();
  await until(() => ready && !$('device-panel').open);
  assert.equal(loads, 1);
  assert.equal($('send-button').disabled, false);
  $('chat-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
  await until(
    () =>
      $('chat-messages').textContent.includes('A locally generated response.') &&
      $('stop-button').hidden,
  );
  assert.equal(localTurns, 1);
  assert.equal(standardTurns, 0);
  Object.defineProperty(w.document, 'hidden', { value: true, configurable: true });
  w.document.dispatchEvent(new w.Event('visibilitychange'));
  assert.equal(ready, null);
  Object.defineProperty(w.document, 'hidden', { value: false, configurable: true });
  $('chat-mode').value = 'standard';
  $('chat-mode').dispatchEvent(new w.Event('change'));
  await until(() => ready === null && $('device-panel').hidden);
  $('chat-input').value = 'Hi again';
  $('chat-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
  await until(() => standardTurns === 1 && $('stop-button').hidden);
});

test('unsupported WebGPU fails without fetching a model or switching to Standard', async () => {
  const { w, $ } = await ui();
  let workers = 0;
  w.Worker = class {
    constructor() {
      workers++;
    }
  };
  await assert.rejects(w.FolioDevice.load('any-model'), /WebGPU support/);
  assert.equal(workers, 0);
  assert.equal(w.FolioDevice.readyModel(), null);
  assert.equal($('chat-mode').value, 'standard');
});

test('browser protocol and WebSocket complete a real portfolio tool cycle and save its streamed answer', async () => {
  const { w, $ } = await ui();
  const { generate } = await import('../folio/browser/protocol.mjs');
  let workerCount = 0;
  let planning = 0;
  let result;
  let cloudCalls = 0;
  const originalFetch = w.fetch;
  w.fetch = (url, options) => {
    if (url === '/api/chat') cloudCalls++;
    return originalFetch(url, options);
  };
  Object.defineProperty(w, 'isSecureContext', { value: true });
  Object.defineProperty(w.navigator, 'gpu', {
    value: { requestAdapter: async () => ({ features: new Set(['shader-f16']) }) },
  });
  const engine = {
    tokenize: async () => new Int32Array(100),
    chat: {
      completions: {
        create: async (request) => {
          if (!request.stream) {
            planning++;
            const schema = JSON.parse(request.response_format.schema);
            const portfolio = schema.properties.tool_calls.items.anyOf.find(
              (entry) => entry.properties.name.const === 'get_portfolio',
            );
            assert.equal(portfolio.properties.arguments.additionalProperties, false);
            assert.ok(
              portfolio.properties.arguments.properties.limit.anyOf.some(
                (variant) => variant.type === 'integer',
              ),
            );
            return {
              choices: [
                {
                  finish_reason: 'stop',
                  message: {
                    content: JSON.stringify({
                      tool_calls:
                        planning === 1 ? [{ name: 'get_portfolio', arguments: { limit: 3 } }] : [],
                    }),
                  },
                },
              ],
            };
          }
          const record = request.messages.findLast((message) =>
            message.content.startsWith('[Tool result for get_portfolio:'),
          );
          result = JSON.parse(record.content.slice(record.content.indexOf('\n') + 1));
          assert.equal(result.returned, 3);
          assert.equal(result.count, 6);
          return (async function* () {
            yield {
              choices: [
                { delta: { content: `Your sample snapshot has ${result.count} holdings. ` } },
              ],
            };
            yield {
              choices: [
                {
                  delta: { content: `I retrieved ${result.returned} holdings.` },
                  finish_reason: 'stop',
                },
              ],
            };
          })();
        },
      },
    },
  };
  w.Worker = class {
    constructor() {
      workerCount++;
    }
    terminate() {}
    postMessage(packet) {
      const emit = (type, extra = {}) =>
        this.onmessage({ data: { id: packet.id, type, ...extra } });
      Promise.resolve()
        .then(async () => {
          if (packet.type === 'load') emit('loaded', { modelId: packet.modelId });
          else if (packet.type === 'generate') {
            await generate(
              engine,
              packet.request,
              (delta) => emit('delta', { delta }),
              () => false,
            );
            emit('complete');
          } else emit('unloaded');
        })
        .catch((error) => emit('error', { message: error.message }));
    }
  };
  $('auth-toggle').click();
  $('email').value = `device-flow-${randomBytes(5).toString('hex')}@example.com`;
  $('password').value = 'test-password-123';
  $('auth-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
  await until(() => !$('app-shell').hidden);
  assert.equal(
    (await w.fetch('/api/portfolio/sample', { method: 'POST', headers: { 'X-Folio': '1' } }))
      .status,
    200,
  );
  w.location.hash = 'chat';
  await until(() => !$('page-chat').hidden);
  $('chat-mode').value = 'device';
  $('chat-mode').dispatchEvent(new w.Event('change'));
  await until(() => $('device-model').options.length === 2);
  assert.equal(workerCount, 0);
  $('device-enable').click();
  await until(() => w.FolioDevice.readyModel());
  $('chat-input').value = 'Read three of my holdings';
  $('chat-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
  await until(() => result && $('stop-button').hidden);
  assert.equal(planning, 2);
  assert.equal(cloudCalls, 0);
  assert.match(
    $('chat-messages').textContent,
    /Your sample snapshot has 6 holdings\. I retrieved 3 holdings\./,
  );
  const activity = await (await w.fetch('/api/activity')).json();
  assert.equal(activity[0].status, 'completed');
  assert.equal(activity[0].events[0].status, 'ok');
  const history = await (await w.fetch('/api/conversations/' + activity[0].conversation_id)).json();
  assert.equal(
    history.at(-1).content,
    'Your sample snapshot has 6 holdings. I retrieved 3 holdings.',
  );
  w.FolioDevice.terminate();
});

test('Telegram opens its bot with a secure Start link, confirms the specific pairing automatically and handles expiry and cancellation', async () => {
  const { w, $ } = await ui();
  const originalFetch = w.fetch;
  let attempt = 0;
  let paired = false;
  let lateResult;
  const cancelled = [];
  w.fetch = async (url, opts = {}) => {
    if (url === '/api/connections') {
      const response = await originalFetch(url, opts);
      const data = await response.json();
      data.telegram = {
        ...data.telegram,
        configured: true,
        connected: true,
        account: '@old_account',
      };
      return new Response(JSON.stringify(data));
    }
    if (url === '/api/connections/telegram/pair') {
      attempt++;
      return new Response(
        JSON.stringify({
          pairing_id: `attempt-${attempt}`,
          expires_in: attempt === 1 ? 0.1 : 300,
          url: 'https://t.me/folio_test_bot?start=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx',
        }),
      );
    }
    if (url.startsWith('/api/connections/telegram/pairing/')) {
      if (opts.method === 'DELETE') {
        cancelled.push(url);
        return new Response('{}');
      }
      if (attempt === 3)
        return new Promise((resolve) => {
          lateResult = resolve;
        });
      return new Response(
        JSON.stringify(
          paired ? { status: 'connected', account: '@new_account' } : { status: 'pending' },
        ),
      );
    }
    return originalFetch(url, opts);
  };
  let copied;
  Object.defineProperty(w.navigator, 'clipboard', {
    value: {
      writeText: async (text) => {
        copied = text;
      },
    },
  });
  $('auth-toggle').click();
  $('email').value = `telegram-${randomBytes(5).toString('hex')}@example.com`;
  $('password').value = 'test-password-123';
  $('auth-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
  await until(() => !$('app-shell').hidden);
  w.location.hash = 'connections';
  await until(() => $('connections-list').children.length === 6);
  const start = () => $('connections-list').children[3].querySelector('button').click();
  start();
  await until(() => $('telegram-pair-status').textContent.includes('Waiting'));
  assert.equal($('telegram-dialog').open, true);
  assert.equal($('telegram-dialog').dataset.state, 'waiting');
  assert.equal(
    $('telegram-open').href,
    'https://t.me/folio_test_bot?start=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx',
  );
  assert.doesNotMatch(
    $('telegram-dialog').textContent,
    /Meta|API key|\.env|dashboard|Check connection/,
  );
  $('telegram-copy').click();
  await until(
    () =>
      copied === 'https://t.me/folio_test_bot?start=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx',
  );
  await sleep(120);
  w.document.dispatchEvent(new w.Event('visibilitychange'));
  await until(() => !$('telegram-retry').hidden);
  assert.equal($('telegram-open').hidden, true);
  assert.equal($('telegram-open').hasAttribute('href'), false);
  $('telegram-retry').click();
  await until(() => attempt === 2 && $('telegram-pair-status').textContent.includes('Waiting'));
  paired = true;
  w.document.dispatchEvent(new w.Event('visibilitychange'));
  await until(() => $('telegram-dialog').dataset.state === 'connected');
  assert.match($('telegram-pair-status').textContent, /new_account/);
  assert.equal($('telegram-open').textContent, 'Message Folio');
  assert.equal($('telegram-open').href, 'https://t.me/folio_test_bot');
  $('telegram-done').click();
  assert.equal($('telegram-dialog').open, false);
  assert.equal(
    cancelled.some((url) => url.endsWith('attempt-2')),
    false,
  );
  start();
  await until(() => lateResult);
  $('telegram-done').click();
  lateResult(new Response(JSON.stringify({ status: 'connected', account: '@late_account' })));
  await sleep(30);
  assert.equal($('telegram-dialog').open, false);
  assert.notEqual($('telegram-dialog').dataset.state, 'connected');
  assert.equal(
    cancelled.some((url) => url.endsWith('attempt-3')),
    true,
  );
});

test('a broken chat stream reports correlation metadata without sending private content', async () => {
  const { w, $ } = await ui();
  $('auth-toggle').click();
  $('email').value = `telemetry-${randomBytes(5).toString('hex')}@example.com`;
  $('password').value = 'test-password-123';
  $('auth-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
  await until(() => !$('app-shell').hidden);
  w.location.hash = 'chat';
  await until(() => !$('page-chat').hidden);
  const originalFetch = w.fetch;
  const reports = [];
  const requestId = 'a'.repeat(32);
  const runId = 'b'.repeat(32);
  w.fetch = async (url, opts = {}) => {
    if (url === '/api/chat') {
      let pulls = 0;
      return new Response(
        new ReadableStream({
          pull(controller) {
            if (pulls++ === 0) {
              controller.enqueue(
                new TextEncoder().encode(
                  'data: ' +
                    JSON.stringify({ type: 'start', run_id: runId, conversation_id: 'fixture' }) +
                    '\n\n',
                ),
              );
            } else controller.error(new TypeError('private diagnostic value'));
          },
        }),
        { headers: { 'Content-Type': 'text/event-stream', 'X-Request-ID': requestId } },
      );
    }
    if (url === '/api/telemetry/client') {
      reports.push(JSON.parse(opts.body));
      return new Response(JSON.stringify({ status: 'recorded' }));
    }
    return originalFetch(url, opts);
  };
  $('chat-input').value = 'private prompt must not enter a diagnostic report';
  $('chat-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
  await until(() => reports.length === 1 && $('stop-button').hidden);
  assert.equal(reports[0].event, 'chat.stream_incomplete');
  assert.equal(reports[0].request_id, requestId);
  assert.equal(reports[0].run_id, runId);
  assert.equal(reports[0].stage, 'stream');
  assert.equal(JSON.stringify(reports).includes('private'), false);
  w.fetch = originalFetch;
});
