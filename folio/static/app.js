'use strict';
const $ = (id) => document.getElementById(id);
const icon = (name, size) => window.FolioIcons.create(name, size);
const state = {
  user: null,
  portfolio: null,
  connections: null,
  conversation: null,
  busy: false,
  controller: null,
  chatMode: 'standard',
  deviceModels: [],
  deviceLoading: false,
  deviceEpoch: 0,
};
const money = (n) =>
  n == null
    ? '—'
    : new Intl.NumberFormat('en-IN', {
        style: 'currency',
        currency: 'INR',
        maximumFractionDigits: 0,
      }).format(n);
const date = (s) =>
  new Date(s).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' });
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}
function button(text, handler, cls = 'button') {
  const b = el('button', cls, text);
  b.type = 'button';
  b.addEventListener('click', () => guard(handler, b));
  return b;
}
let toastTimer;
function toast(text) {
  $('toast').textContent = text;
  $('toast').hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($('toast').hidden = true), 6000);
}
async function guard(fn, element) {
  const wasDisabled = element?.disabled;
  if (element) {
    element.disabled = true;
    element.setAttribute('aria-busy', 'true');
  }
  try {
    return await fn();
  } catch (error) {
    toast(error.message);
  } finally {
    if (element) {
      element.disabled = wasDisabled;
      element.removeAttribute('aria-busy');
    }
  }
}
async function api(path, method = 'GET', body) {
  const r = await fetch(path, {
    method,
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', 'X-Folio': '1' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!r.ok) {
    let message;
    try {
      const d = await r.json();
      message = typeof d.detail === 'string' ? d.detail : 'Please check the entered values.';
    } catch {
      message = 'The request could not be completed.';
    }
    if (r.status === 401 && state.user) {
      showAuth();
    }
    throw new Error(message);
  }
  return r.json();
}
function showAuth() {
  state.deviceEpoch++;
  state.deviceLoading = false;
  window.FolioDevice?.terminate();
  closeTelegramPairing();
  state.user = null;
  $('auth-screen').hidden = false;
  $('app-shell').hidden = true;
  delete document.body.dataset.view;
}
async function enter(user) {
  state.user = user;
  $('app-shell').hidden = true;
  $('account-name').textContent = user.email.startsWith('demo-') ? 'Sample' : user.email;
  $('account-name').title = user.email.startsWith('demo-') ? 'Sample account' : user.email;
  $('account-detail').textContent = user.email.startsWith('demo-')
    ? 'Demo workspace'
    : 'Personal workspace';
  $('avatar').textContent = user.email.startsWith('demo-') ? 'S' : user.email[0].toUpperCase();
  state.conversation = null;
  await refresh();
  welcome();
  await route();
  $('auth-screen').hidden = true;
  $('app-shell').hidden = false;
}
async function refresh() {
  [state.portfolio, state.connections] = await Promise.all([
    api('/api/portfolio'),
    api('/api/connections'),
  ]);
  renderOverview();
  $('model-label').textContent = state.portfolio.sample
    ? 'Sample portfolio'
    : state.portfolio.count
      ? 'Your portfolio'
      : 'No holdings yet';
  $('model-label').className = 'context-badge';
  $('model-label').title = 'Answers use your saved portfolio snapshots.';
  $('chat-idle').textContent = state.portfolio.sample
    ? 'Using illustrative sample holdings'
    : state.portfolio.count
      ? 'Grounded in your saved holdings'
      : 'Add holdings for personal portfolio insights';
  if ($('chat-messages').querySelector('.chat-welcome')) welcome();
}
function renderOnboarding() {
  const node = $('portfolio-onboarding');
  const introduction = el('div', 'onboarding-intro');
  introduction.append(
    el('span', 'eyebrow', 'YOUR FIRST STEP'),
    el('h2', '', 'Bring your portfolio into focus.'),
    el(
      'p',
      '',
      'Connect your broker, upload your holdings, or explore an example. You choose where to start.',
    ),
  );
  const choices = el('div', 'onboarding-choices');
  for (const [id, symbol, title, detail, action, handler] of [
    [
      'connect',
      'connections',
      'Connect a broker',
      'Bring in holdings through Zerodha or your own OpenAlgo connection.',
      'View connections',
      () => {
        location.hash = 'connections';
      },
    ],
    [
      'import',
      'upload',
      'Import your holdings',
      'Upload a CSV from your broker. A template helps you match the columns.',
      'Import CSV',
      openImport,
    ],
    [
      'sample',
      'overview',
      'Take a look around',
      'Explore six illustrative holdings before adding your own portfolio.',
      'Try sample portfolio',
      async () => {
        await api('/api/portfolio/sample', 'POST');
        await refresh();
        welcome();
        toast('Sample portfolio loaded. These holdings and prices are illustrative.');
      },
    ],
  ]) {
    const card = el('section', 'onboarding-choice');
    const mark = el('span', 'onboarding-choice-icon');
    mark.append(icon(symbol, 23));
    const control = button(action, handler, 'button' + (id === 'import' ? ' dark' : ''));
    control.id = 'onboarding-' + id;
    card.append(mark, el('h3', '', title), el('p', '', detail), control);
    choices.append(card);
  }
  const note = el('div', 'onboarding-note');
  note.append(
    icon('shield', 17),
    el('span', '', 'Your holdings stay in your workspace. Folio cannot place trades.'),
  );
  node.replaceChildren(introduction, choices, note);
}
function empty(parent, text, title = '') {
  const block = el('div', 'empty');
  const mark = el('span', 'empty-symbol');
  mark.append(icon('overview', 22));
  block.append(mark);
  if (title) block.append(el('h3', '', title));
  block.append(el('p', '', text));
  parent.replaceChildren(block);
}
function renderOverview() {
  const d = state.portfolio;
  const needsSetup = !d.sources.length;
  $('portfolio-onboarding').hidden = !needsSetup;
  $('portfolio-content').hidden = needsSetup;
  document.querySelector('#page-overview > .page-heading button').hidden = needsSetup;
  document.querySelector('#page-overview > .page-heading h1').textContent = needsSetup
    ? 'Welcome to your workspace.'
    : 'Your portfolio, at a glance.';
  document.querySelector('#page-overview > .page-heading p').textContent = needsSetup
    ? 'A useful conversation starts with a little context.'
    : 'Your holdings, allocation, and the context behind them.';
  if (needsSetup) renderOnboarding();
  const noticeCopy = el('div', 'notice-copy');
  noticeCopy.append(
    el(
      'strong',
      '',
      d.sample
        ? 'You’re exploring a sample portfolio'
        : d.count
          ? 'Your saved portfolio snapshot'
          : 'Your portfolio starts here',
    ),
  );
  const latestSnapshot = [...d.sources].sort((a, b) => b.created.localeCompare(a.created))[0];
  if (latestSnapshot)
    noticeCopy.append(
      el(
        'small',
        'snapshot-updated',
        `${d.sample ? 'Sample loaded' : 'Latest snapshot'} · ${date(latestSnapshot.created)}`,
      ),
    );
  noticeCopy.append(
    el(
      'span',
      '',
      d.sample
        ? 'Illustrative holdings and prices. Import your own data whenever you’re ready.'
        : d.count
          ? d.complete_valuation
            ? 'Values reflect your latest import or broker refresh, not a live market feed.'
            : 'Some prices or purchase costs are missing. Available totals are partial.'
          : 'Import a holdings CSV or connect a broker to see your portfolio here.',
    ),
  );
  $('data-notice').replaceChildren(
    icon('shield', 20),
    noticeCopy,
    button(
      d.sample || !d.count ? 'Import holdings' : 'View sources',
      () => (d.sample || !d.count ? openImport() : location.assign('#connections')),
      'button compact',
    ),
  );
  const knownCosts = d.holdings.filter((holding) => holding.average_price != null).length;
  const stats = [
    [
      'Portfolio value',
      d.priced_holdings ? money(d.value) : '—',
      d.complete_valuation ? 'Across your holdings' : 'Known snapshot values only',
    ],
    [
      'Invested amount',
      knownCosts ? money(d.invested) : '—',
      knownCosts === d.count && d.count
        ? 'Based on purchase costs'
        : knownCosts
          ? `${knownCosts} of ${d.count} costs available`
          : 'Purchase costs unavailable',
    ],
    [
      'Total return',
      money(d.pnl),
      d.pnl_percent == null
        ? 'Needs complete prices and costs'
        : `${d.pnl_percent >= 0 ? '+' : ''}${d.pnl_percent}% on invested amount`,
    ],
    [
      'Largest position',
      d.largest_weight == null ? '—' : d.largest_weight.toFixed(1) + '%',
      d.count
        ? `${d.count} holdings · ${d.sources.length} source${d.sources.length === 1 ? '' : 's'}`
        : 'Connect your first source',
    ],
  ];
  $('stats').replaceChildren(
    ...stats.map(([label, value, meta], i) => {
      const c = el('div', 'stat');
      c.append(
        el('span', 'stat-label', label),
        el(
          'strong',
          'stat-value' + (i === 2 && d.pnl != null ? (d.pnl >= 0 ? ' positive' : ' negative') : ''),
          value,
        ),
        el('span', 'stat-meta', meta),
      );
      return c;
    }),
  );
  $('holdings-subtitle').textContent = d.sources.length
    ? `${d.sources.length} portfolio source${d.sources.length === 1 ? '' : 's'} · Values as imported or synced`
    : 'One view across your sources.';
  renderHoldings();
  renderAllocation();
  renderPortfolioLens();
}
function renderPortfolioLens() {
  const d = state.portfolio;
  const ranked = [...d.holdings]
    .filter((h) => h.weight != null)
    .sort((a, b) => b.weight - a.weight);
  const top = ranked.slice(0, 3);
  const weight = top.reduce((sum, h) => sum + h.weight, 0);
  const copy = el('div', 'lens-copy');
  copy.append(
    el('div', 'eyebrow', 'YOUR PORTFOLIO LENS'),
    el(
      'h2',
      '',
      top.length
        ? `${weight.toFixed(1)}% in your top ${top.length} holding${top.length === 1 ? '' : 's'}.`
        : 'A clearer view starts with your holdings.',
    ),
    el(
      'p',
      '',
      top.length
        ? 'A useful starting point for understanding what moves your portfolio. Based on available snapshot values.'
        : 'Bring in a portfolio to explore allocation, concentration, and the questions behind your numbers.',
    ),
  );
  copy.append(
    button(
      top.length ? 'Explore the concentration' : 'Import your portfolio',
      () =>
        top.length
          ? promptChat(
              'Explain how my three largest holdings affect my portfolio concentration. Use my data and explain limitations.',
            )
          : openImport(),
      'lens-action',
    ),
  );
  const visual = el('div', 'lens-breakdown');
  if (top.length) {
    const bar = el('div', 'exposure-bar');
    for (const [i, h] of top.entries()) {
      const segment = el('span', `palette-${i}`);
      segment.style.width = `${Math.max(0, Math.min(100, h.weight))}%`;
      segment.title = `${h.symbol}: ${h.weight.toFixed(1)}%`;
      bar.append(segment);
    }
    visual.append(el('span', 'lens-caption', 'LARGEST POSITIONS'), bar);
    for (const [i, h] of top.entries()) {
      const row = el('div', 'lens-position');
      row.append(
        el('span', `legend-dot palette-${i}`),
        el('strong', '', h.symbol),
        el('span', '', `${h.weight.toFixed(1)}%`),
      );
      visual.append(row);
    }
    visual.append(el('small', '', `Other holdings · ${Math.max(0, 100 - weight).toFixed(1)}%`));
  } else {
    visual.append(icon('overview', 48), el('span', '', 'Your data. Your perspective.'));
  }
  $('portfolio-lens').replaceChildren(copy, visual);
}
function renderHoldings() {
  const q = $('holdings-search').value.trim().toLowerCase();
  const rows = state.portfolio.holdings.filter((r) =>
    (r.symbol + ' ' + r.source + ' ' + r.sector).toLowerCase().includes(q),
  );
  const sort = $('holdings-sort').value;
  const returnPercent = (h) => (h.pnl != null && h.invested > 0 ? h.pnl / h.invested : -Infinity);
  rows.sort((a, b) =>
    sort === 'symbol'
      ? a.symbol.localeCompare(b.symbol)
      : sort === 'return'
        ? returnPercent(b) - returnPercent(a) || a.symbol.localeCompare(b.symbol)
        : (b.value ?? -Infinity) - (a.value ?? -Infinity) || a.symbol.localeCompare(b.symbol),
  );
  $('holdings-count').textContent = `${rows.length} of ${state.portfolio.count} holdings`;
  $('holdings-body').replaceChildren();
  for (const row of rows) {
    const tr = el('tr');
    const td = el('td');
    const link = button(
      '',
      () =>
        promptChat(
          `Explain my ${row.exchange}:${row.symbol} holding, its portfolio weight, and any data limitations.`,
        ),
      'holding-link',
    );
    const detail = el('span');
    const source = el('small', '', `${row.exchange} · ${row.source}`);
    source.title = `${row.exchange} · ${row.source}`;
    detail.append(el('strong', '', row.symbol), source);
    link.append(el('span', 'stock-icon', row.symbol.slice(0, 2)), detail);
    td.append(link);
    tr.append(
      td,
      el('td', '', row.quantity.toLocaleString('en-IN')),
      el('td', '', money(row.value)),
    );
    const ret = el(
      'td',
      'return' + (row.pnl == null ? '' : row.pnl >= 0 ? ' positive' : ' negative'),
      money(row.pnl),
    );
    if (row.pnl != null && row.invested)
      ret.append(el('small', '', `${((row.pnl / row.invested) * 100).toFixed(1)}%`));
    const weightCell = el('td', 'holding-weight');
    weightCell.append(el('span', '', row.weight == null ? '—' : row.weight.toFixed(1) + '%'));
    if (row.weight != null) {
      const track = el('span', 'weight-track');
      const fill = el('span');
      fill.style.width = `${Math.max(0, Math.min(100, row.weight))}%`;
      track.append(fill);
      weightCell.append(track);
    }
    tr.append(ret, weightCell);
    $('holdings-body').append(tr);
  }
  if (!rows.length) {
    const tr = el('tr');
    const td = el(
      'td',
      'empty',
      q ? 'No matching holdings.' : 'No holdings yet. Import a portfolio to begin.',
    );
    td.colSpan = 5;
    tr.append(td);
    $('holdings-body').append(tr);
  }
}
function renderAllocation() {
  const d = state.portfolio;
  const sectors = d.sectors;
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 160 160');
  svg.setAttribute('aria-hidden', 'true');
  let offset = 0;
  for (let i = 0; i < sectors.length; i++) {
    const c = document.createElementNS(ns, 'circle');
    c.setAttribute('cx', '80');
    c.setAttribute('cy', '80');
    c.setAttribute('r', '62');
    c.setAttribute('fill', 'none');
    c.setAttribute('stroke-width', '16');
    c.setAttribute('class', `palette-${i % 6}`);
    c.setAttribute(
      'stroke',
      ['#286b56', '#72a485', '#b5cda3', '#c6d9cd', '#8baab0', '#e0e8dd'][i % 6],
    );
    const length = (sectors[i].weight / 100) * 389.56;
    c.setAttribute(
      'stroke-dasharray',
      `${Math.max(0, length - 3)} ${389.56 - Math.max(0, length - 3)}`,
    );
    c.setAttribute('stroke-dashoffset', String(-offset));
    offset += length;
    svg.append(c);
  }
  const label = el('div', 'donut-label');
  label.append(el('strong', '', String(d.count)), el('small', '', 'holdings'));
  $('allocation-chart').replaceChildren(svg, label);
  $('allocation-legend').replaceChildren(
    ...sectors.map((s, i) => {
      const r = el('div', 'legend-row');
      r.append(
        el('span', `legend-dot palette-${i % 6}`),
        el('span', 'legend-name', s.name),
        el('strong', '', s.weight.toFixed(1) + '%'),
      );
      return r;
    }),
  );
  if (!sectors.length)
    $('allocation-legend').append(
      el('p', 'muted small', 'Import snapshot prices to see allocation.'),
    );
}
const pageNames = {
  overview: 'Overview',
  chat: 'Ask Folio',
  alerts: 'Alerts',
  activity: 'Activity',
  connections: 'Connections',
};
async function route() {
  if (!state.user) return;
  const name = location.hash.slice(1) in pageNames ? location.hash.slice(1) : 'overview';
  if (name !== 'chat' && state.chatMode === 'device') {
    state.controller?.abort();
    window.FolioDevice?.terminate(
      'Model unloaded while you are away from chat. Enable it again when needed.',
    );
  }
  if (name !== 'connections') closeTelegramPairing();
  document.body.dataset.view = name;
  document.querySelectorAll('main>.page').forEach((p) => (p.hidden = p.id !== `page-${name}`));
  document.querySelectorAll('nav a').forEach((a) => {
    const active = a.dataset.page === name;
    a.classList.toggle('active', active);
    if (active) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  });
  $('page-name').textContent = pageNames[name];
  if (name === 'chat') await renderConversations();
  if (name === 'alerts') await renderAlerts();
  if (name === 'activity') await renderActivity();
  if (name === 'connections') await renderConnections();
}
window.addEventListener('hashchange', () => guard(route));
function welcome() {
  const hasHoldings = Boolean(state.portfolio?.count);
  const largest = [...(state.portfolio?.holdings || [])]
    .filter((h) => h.weight != null)
    .sort((a, b) => b.weight - a.weight)[0];
  const w = el('div', 'chat-welcome');
  w.append(
    el('span', 'welcome-emblem'),
    el('div', 'eyebrow', 'A CLEARER PICTURE STARTS HERE'),
    el('h1', '', 'What’s on your mind?'),
    el(
      'p',
      '',
      hasHoldings
        ? 'Your holdings, a what-if, or something you want to understand.\nLet’s work through it together.'
        : 'Research a company or ask a question. Add holdings whenever you’re ready for personal portfolio insights.',
    ),
  );
  w.querySelector('.welcome-emblem').replaceChildren(icon('folio', 42));
  const suggestions = el('div', 'welcome-suggestions');
  const prompts = hasHoldings
    ? [
        ['Understand my portfolio', 'Explain my portfolio allocation and main concentrations.'],
        ['Explore a what-if', 'Show me what a 10% drop in my largest holding would mean.'],
        [
          largest ? `Research ${largest.symbol}` : 'Research a holding',
          largest
            ? `Research recent developments about ${largest.symbol} on ${largest.exchange}. Include sources and distinguish verified dates from search snippets.`
            : 'Help me choose a holding to research from my portfolio.',
        ],
      ]
    : [
        ['Add my holdings', 'How can I import my holdings into Folio?'],
        [
          'Understand allocation',
          'Explain portfolio allocation and concentration in plain language.',
        ],
        [
          'Research a company',
          'Help me choose a company and a topic to research. Ask me which company first.',
        ],
      ];
  for (const [title, prompt] of prompts)
    suggestions.append(button(title, () => promptChat(prompt), 'suggestion-button'));
  w.append(suggestions);
  $('chat-messages').replaceChildren(w);
}
// Rich answers use a local Markdown parser and an explicit sanitization allowlist.
function format(text, node) {
  window.FolioMarkdown.render(text, node);
}
function addMessage(role, text = '', animate = false, sources = [], metadata = {}) {
  const root = el('article', 'message ' + role);
  if (metadata.id) root.dataset.messageId = metadata.id;
  if (metadata.feedback) root.dataset.feedback = metadata.feedback;
  root.classList.toggle('message-enter', animate);
  root.setAttribute(
    'aria-label',
    role === 'user' ? 'Your message' : role === 'error' ? 'Response error' : 'Folio response',
  );
  const speaker = el('div', 'speaker');
  if (role === 'assistant') {
    const mark = el('span', 'speaker-mark');
    mark.append(icon('folio', 20));
    mark.setAttribute('aria-hidden', 'true');
    speaker.append(mark, document.createTextNode('Folio'));
  } else speaker.textContent = role === 'user' ? 'You' : 'Something needs attention';
  root.append(speaker);
  const body = el('div', 'message-body');
  body._folioSources = sources;
  if (role === 'user') body.textContent = text;
  else format(text, body);
  root.append(body);
  $('chat-messages').append(root);
  if (role === 'assistant' && sources.length) setMessageSources({ root, body }, sources);
  if (role === 'assistant' && text) responseActions({ root, body }, text);
  return { root, body };
}
function setMessageSources(message, sources) {
  message.body._researchActive = true;
  const safe = (Array.isArray(sources) ? sources : [])
    .filter((source) => {
      try {
        const url = new URL(source.url);
        return (
          /^\d+$/.test(source.id) &&
          ['http:', 'https:'].includes(url.protocol) &&
          !url.username &&
          !url.password
        );
      } catch {
        return false;
      }
    })
    .slice(0, 12);
  message.body._folioSources = safe;
  message.root.querySelector('.message-sources')?.remove();
  if (!safe.length) return;
  const panel = el('details', 'message-sources');
  panel.append(el('summary', '', `${safe.length} retrieved source${safe.length === 1 ? '' : 's'}`));
  const list = el('div', 'source-list');
  for (const source of safe) {
    const link = el('a', 'source-card');
    link.href = source.url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.append(
      el('strong', '', `[${source.id}] ${source.title}`),
      el(
        'small',
        '',
        `${new URL(source.url).hostname} · ${source.evidence === 'page_excerpt' ? 'Page excerpt read' : 'Search snippet'}${source.published ? ' · ' + source.published : ''}`,
      ),
    );
    list.append(link);
  }
  panel.append(list);
  message.root.append(panel);
}
function responseActions(message, text) {
  message.root.querySelector('.message-actions')?.remove();
  const actions = el('div', 'message-actions');
  const copy = button(
    '',
    async () => {
      if (!navigator.clipboard?.writeText)
        throw new Error(
          'Copy is unavailable in this browser. You can select the response text instead.',
        );
      await navigator.clipboard.writeText(text);
      toast('Response copied.');
    },
    'response-action',
  );
  copy.setAttribute('aria-label', 'Copy response');
  copy.title = 'Copy response';
  copy.prepend(icon('copy', 15));
  actions.append(copy);
  let savingFeedback = false;
  const feedbackButtons = [];
  for (const [rating, label] of [
    ['up', 'Helpful response'],
    ['down', 'Unhelpful response'],
  ]) {
    const control = button(
      '',
      async () => {
        if (savingFeedback) return;
        savingFeedback = true;
        feedbackButtons.forEach((b) => {
          b.disabled = true;
        });
        try {
          const next = message.root.dataset.feedback === rating ? null : rating;
          const result = await api(
            '/api/messages/' + message.root.dataset.messageId + '/feedback',
            'POST',
            { rating: next },
          );
          message.root.dataset.feedback = result.rating || '';
          for (const b of feedbackButtons)
            b.setAttribute('aria-pressed', String(b.dataset.rating === result.rating));
        } finally {
          savingFeedback = false;
          feedbackButtons.forEach((b) => {
            b.disabled = false;
          });
        }
      },
      'response-action',
    );
    control.dataset.rating = rating;
    control.setAttribute('aria-label', label);
    control.title = label;
    control.setAttribute('aria-pressed', String(message.root.dataset.feedback === rating));
    control.disabled = !message.root.dataset.messageId;
    control.append(icon('thumb-' + rating, 16));
    feedbackButtons.push(control);
    actions.append(control);
  }
  message.root.append(actions);
}
let followTail = true;
function scrollChat(force = false) {
  const node = $('chat-messages');
  if (force) followTail = true;
  if (followTail) node.scrollTop = node.scrollHeight;
  $('jump-latest').hidden = followTail;
}
$('chat-messages').addEventListener(
  'scroll',
  () => {
    const node = $('chat-messages');
    followTail = node.scrollHeight - node.scrollTop - node.clientHeight < 80;
    $('jump-latest').hidden = followTail;
  },
  { passive: true },
);
$('jump-latest').addEventListener('click', () => scrollChat(true));

// Format every animation frame and preserve matching DOM nodes to avoid flickering.
function responseRenderer(body) {
  let complete = '',
    dirty = false,
    frame = null;
  function flush() {
    frame = null;
    if (!dirty) return;
    window.FolioMarkdown.render(complete, body, true);
    dirty = false;
    scrollChat();
  }
  return {
    replace(text) {
      complete = text;
      dirty = true;
      if (frame === null) frame = window.requestAnimationFrame(flush);
    },
    append(text) {
      complete += text;
      dirty = true;
      if (frame === null) frame = window.requestAnimationFrame(flush);
    },
    async finish() {
      if (frame !== null) window.cancelAnimationFrame(frame);
      flush();
      if (body.isConnected) format(complete, body);
      scrollChat();
    },
  };
}
async function renderConversations() {
  const list = await api('/api/conversations');
  $('conversation-list').replaceChildren(
    ...list.map((c) =>
      button(
        c.title,
        async () => {
          if (state.busy) return toast('Wait for the current reply or stop it first.');
          state.conversation = c.id;
          const messages = await api('/api/conversations/' + c.id);
          $('chat-messages').replaceChildren();
          for (const m of messages) addMessage(m.role, m.content, false, m.sources || [], m);
          await renderConversations();
          $('history-dialog').close();
          $('chat-input').focus();
          scrollChat(true);
        },
        c.id === state.conversation ? 'active' : '',
      ),
    ),
  );
  for (const item of $('conversation-list').querySelectorAll('button')) {
    item.title = item.textContent;
    if (item.classList.contains('active')) item.setAttribute('aria-current', 'true');
    item.prepend(icon('message', 17));
  }
  filterHistory();
}
async function promptChat(prompt) {
  location.hash = 'chat';
  await route();
  $('chat-input').value = prompt;
  updateComposer();
  $('chat-input').focus();
}
document
  .querySelectorAll('[data-prompt]')
  .forEach((b) => b.addEventListener('click', () => guard(() => promptChat(b.dataset.prompt))));
$('new-chat').addEventListener('click', () => {
  if (state.busy) return toast('Stop the current reply before starting another conversation.');
  state.conversation = null;
  $('chat-input').value = '';
  updateComposer();
  welcome();
  $('chat-input').focus();
  guard(renderConversations);
});
const toolLabels = {
  read_tool_result: 'Reading more details',
  get_portfolio: 'Reading your portfolio',
  analyze_concentration: 'Calculating concentration',
  simulate_price_change: 'Exploring the scenario',
  search_web: 'Searching the web',
  read_web_pages: 'Reading sources',
  get_watchlist: 'Reading your watchlist',
  search_conversation: 'Finding earlier conversation details',
  update_watchlist: 'Preparing a watchlist change',
  list_alerts: 'Checking your alerts',
  propose_alert: 'Preparing an alert for review',
  cancel_alert: 'Preparing an alert cancellation',
  refresh_portfolio: 'Refreshing broker holdings',
};
async function sendMessage(text) {
  if (state.busy || !text.trim()) return;
  if (state.chatMode === 'device' && !window.FolioDevice?.readyModel()) {
    $('device-panel').open = true;
    toast('Enable an on-device model before sending a message. Standard mode was not used.');
    return;
  }
  state.busy = true;
  updateDeviceControls();
  $('chat-form').dataset.busy = 'true';
  state.controller = new AbortController();
  $('send-button').hidden = true;
  $('stop-button').hidden = false;
  $('chat-input').value = '';
  if ($('chat-messages').querySelector('.chat-welcome')) $('chat-messages').replaceChildren();
  addMessage('user', text, true);
  const answer = addMessage('assistant', '', true);
  answer.root.classList.add('is-streaming');
  answer.root.setAttribute('aria-busy', 'true');
  const indicator = el('div', 'response-indicator');
  indicator.setAttribute('aria-label', 'Folio is responding');
  for (let i = 0; i < 3; i++) indicator.append(el('span'));
  answer.root.insertBefore(indicator, answer.body);
  const renderer = responseRenderer(answer.body);
  let content = '',
    buffer = '',
    finished = false;
  let requestId = null,
    runId = null,
    transportStage = state.chatMode === 'device' ? 'device' : 'connect';
  const toolActivity = [];
  const trace = el('div', 'tool-trace');
  trace.setAttribute('aria-label', 'Tool activity');
  trace.setAttribute('role', 'status');
  trace.setAttribute('aria-live', 'polite');
  trace.setAttribute('aria-atomic', 'true');
  let processingToolResults = false;
  function renderToolActivity() {
    const running = toolActivity.filter((item) => item.status === 'running');
    const displayed = running.length ? running : toolActivity;
    const groups = new Map();
    for (const item of displayed) {
      if (!groups.has(item.name)) groups.set(item.name, []);
      groups.get(item.name).push(item);
    }
    const labels = [...groups.values()].map((items) => {
      const hasResult = items.some((item) => item.status === 'ok');
      const failed = items.every((item) => item.status === 'error');
      const interrupted = !hasResult && items.some((item) => item.status === 'interrupted');
      return items[0].label + (failed ? ' · unavailable' : interrupted ? ' · interrupted' : '');
    });
    const label = el(
      'span',
      'tool-activity-label' + (running.length || processingToolResults ? ' tool-shimmer' : ''),
      labels.join(' · '),
    );
    trace.replaceChildren(label);
  }
  $('chat-status').textContent = 'Connecting to the model…';
  scrollChat(true);
  function event(e) {
    if (e.type === 'sources') {
      setMessageSources(answer, e.sources);
      renderer.replace(content);
    }
    if (e.type === 'answer_final') {
      content = e.text;
      setMessageSources(answer, e.sources);
      renderer.replace(content);
    }
    if (e.type === 'context_status') $('chat-status').textContent = e.message;
    if (e.type === 'start') {
      runId = e.run_id || null;
      state.conversation = e.conversation_id;
      guard(renderConversations);
    }
    if (e.type === 'delta') {
      content += e.text;
      indicator.hidden = true;
      renderer.append(e.text);
      if (processingToolResults) {
        processingToolResults = false;
        renderToolActivity();
      }
      $('chat-status').textContent = 'Folio is writing…';
    }
    if (e.type === 'tool_start') {
      processingToolResults = true;
      indicator.hidden = true;
      const label = toolLabels[e.name] || 'Using a portfolio tool';
      if (!trace.isConnected) answer.root.insertBefore(trace, answer.body);
      toolActivity.push({ name: e.name, label, status: 'running' });
      renderToolActivity();
      $('chat-status').textContent = label + '…';
    }
    if (e.type === 'tool_end') {
      const item = toolActivity.findLast(
        (item) => item.name === e.name && item.status === 'running',
      );
      if (item) {
        item.status = e.status === 'ok' ? 'ok' : 'error';
      }
      renderToolActivity();
      if (e.proposal) {
        const b = button(
          'Review proposed change',
          async () => {
            location.hash = 'alerts';
            await route();
          },
          'button compact',
        );
        answer.root.append(b);
      }
    }
    if (e.type === 'error') addMessage('error', e.message);
    if (e.type === 'done') {
      finished = true;
      if (e.message_id) answer.root.dataset.messageId = e.message_id;
    }
    scrollChat();
  }
  try {
    if (state.chatMode === 'device') {
      await window.FolioDevice.chat(
        { message: text, conversation_id: state.conversation },
        event,
        state.controller.signal,
      );
    } else {
      const response = await fetch('/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Folio': '1' },
        body: JSON.stringify({ message: text, conversation_id: state.conversation }),
        signal: state.controller.signal,
      });
      requestId = response.headers.get('X-Request-ID');
      if (!response.ok) {
        const d = await response.json();
        throw new Error(typeof d.detail === 'string' ? d.detail : 'Unable to send the message.');
      }
      transportStage = 'stream';
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let boundary;
        while ((boundary = buffer.indexOf('\n\n')) !== -1) {
          const frame = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          for (const line of frame.split('\n'))
            if (line.startsWith('data: ')) event(JSON.parse(line.slice(6)));
        }
      }
    }
    if (!finished)
      throw new Error(
        'The connection ended before the response completed. You can retry your question.',
      );
  } catch (error) {
    if (error.name !== 'AbortError') {
      fetch('/api/telemetry/client', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Folio': '1' },
        keepalive: true,
        body: JSON.stringify({
          event: transportStage === 'connect' ? 'chat.connection_failed' : 'chat.stream_incomplete',
          error_type: ['TypeError', 'NetworkError', 'Error'].includes(error.name)
            ? error.name
            : 'Other',
          stage: transportStage,
          request_id: requestId,
          run_id: runId,
        }),
      }).catch(() => {});
    }
    addMessage(
      'error',
      error.name === 'AbortError'
        ? 'Response stopped. Any completed actions remain recorded in Activity.'
        : error.message,
    );
  } finally {
    processingToolResults = false;
    for (const item of toolActivity) {
      if (item.status === 'running') {
        item.status = 'interrupted';
      }
    }
    if (toolActivity.length) renderToolActivity();
    await renderer.finish();
    indicator.remove();
    answer.root.classList.remove('is-streaming');
    answer.root.setAttribute('aria-busy', 'false');
    if (content) responseActions(answer, content);
    state.busy = false;
    updateDeviceControls();
    delete $('chat-form').dataset.busy;
    $('send-button').hidden = false;
    $('stop-button').hidden = true;
    $('chat-status').textContent = '';
    state.controller = null;
    if (!content) answer.body.textContent = '';
    updateComposer();
    await guard(refresh);
    await guard(renderConversations);
    scrollChat();
  }
}
$('chat-form').addEventListener('submit', (e) => {
  e.preventDefault();
  sendMessage($('chat-input').value.trim());
});
$('chat-input').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    sendMessage(e.target.value.trim());
  }
});
function updateComposer() {
  const input = $('chat-input');
  input.style.height = 'auto';
  input.style.height = Math.min(input.scrollHeight || 44, 160) + 'px';
  $('send-button').disabled =
    state.busy ||
    !input.value.trim() ||
    (state.chatMode === 'device' && !window.FolioDevice?.readyModel());
}
$('chat-input').addEventListener('input', updateComposer);
function updateDeviceControls() {
  $('chat-mode').disabled = state.busy;
  $('device-model').disabled = state.busy || state.deviceLoading;
  $('device-enable').disabled = state.busy || state.deviceLoading || !state.deviceModels.length;
  $('device-enable').textContent = window.FolioDevice?.readyModel()
    ? 'Reload model'
    : 'Enable on this device';
  $('device-clear').disabled = state.busy || state.deviceLoading || !state.deviceModels.length;
  $('device-unload').disabled = state.busy;
  $('device-unload').hidden = !state.deviceLoading && !window.FolioDevice?.readyModel();
  $('device-unload').textContent = state.deviceLoading ? 'Cancel loading' : 'Unload';
  updateComposer();
}
function updateDeviceSize() {
  const model = state.deviceModels.find((item) => item.id === $('device-model').value);
  $('device-size').textContent = model
    ? `Approx. ${(model.download_mb / 1000).toFixed(1)} GB download, plus runtime files. GPU memory: ${(model.memory_mb / 1000).toFixed(1)} GB or more; context and browser overhead add to this estimate.`
    : '';
}
$('chat-mode').addEventListener('change', () =>
  guard(async () => {
    if (state.busy) return;
    state.chatMode = $('chat-mode').value === 'device' ? 'device' : 'standard';
    $('device-panel').hidden = state.chatMode !== 'device';
    if (state.chatMode === 'device') {
      $('device-panel').open = !window.FolioDevice?.readyModel();
      if (!state.deviceModels.length) {
        try {
          const config = await api('/api/chat/device/config');
          state.deviceModels = config.models;
          $('device-model').replaceChildren(
            ...config.models.map((model) => {
              const option = el('option', '', model.name);
              option.value = model.id;
              return option;
            }),
          );
          updateDeviceSize();
        } catch (error) {
          $('device-status').textContent = error.message;
        }
      }
    } else {
      state.deviceEpoch++;
      state.deviceLoading = false;
      window.FolioDevice?.terminate();
      $('device-progress').hidden = true;
      $('device-status').textContent =
        'Model unloaded. Cached files can be reused when you enable it again.';
      $('device-summary').textContent = 'Set up on-device AI';
    }
    updateDeviceControls();
  }),
);
$('device-model').addEventListener('change', () => {
  state.deviceEpoch++;
  window.FolioDevice?.terminate();
  $('device-summary').textContent = 'Set up on-device AI';
  $('device-status').textContent =
    'Enable the selected model to use it. No cloud fallback is used.';
  updateDeviceSize();
  updateDeviceControls();
});
$('device-enable').addEventListener('click', () =>
  guard(async () => {
    const epoch = ++state.deviceEpoch;
    state.deviceLoading = true;
    $('device-progress').hidden = false;
    $('device-progress').value = 0;
    $('device-status').textContent = 'Checking your GPU and loading the model… Keep this tab open.';
    updateDeviceControls();
    try {
      await window.FolioDevice.load($('device-model').value, (progress) => {
        if (epoch !== state.deviceEpoch) return;
        const amount = Math.max(0, Math.min(1, Number(progress.progress) || 0));
        $('device-progress').value = amount;
        $('device-status').textContent =
          `Loading on-device model… ${Math.round(amount * 100)}%. First use fetches model files; later loads reuse the browser cache.`;
      });
      if (epoch !== state.deviceEpoch) return;
      $('device-status').textContent =
        'Ready. Responses and summaries run on your device. Connected tools and chat history still use Folio.';
      $('device-summary').textContent =
        `${$('device-model').selectedOptions[0].textContent} ready · On-device settings`;
      $('device-panel').open = false;
    } catch (error) {
      if (epoch === state.deviceEpoch) $('device-status').textContent = error.message;
    } finally {
      if (epoch === state.deviceEpoch) {
        state.deviceLoading = false;
        $('device-progress').hidden = true;
        updateDeviceControls();
      }
    }
  }),
);
$('device-unload').addEventListener('click', () =>
  guard(async () => {
    state.deviceEpoch++;
    if (state.deviceLoading) window.FolioDevice.terminate();
    else await window.FolioDevice.unload();
    state.deviceLoading = false;
    $('device-progress').hidden = true;
    $('device-status').textContent = 'Model unloaded. Your cached files remain for the next time.';
    $('device-summary').textContent = 'Set up on-device AI';
    updateDeviceControls();
  }),
);
$('device-clear').addEventListener('click', () =>
  guard(async () => {
    const epoch = ++state.deviceEpoch;
    state.deviceLoading = true;
    $('device-status').textContent = 'Removing the selected model from this browser…';
    updateDeviceControls();
    try {
      await window.FolioDevice.clearCache($('device-model').value);
      if (epoch === state.deviceEpoch) {
        $('device-status').textContent =
          'The selected model was removed from this browser’s cache.';
        $('device-summary').textContent = 'Set up on-device AI';
      }
    } finally {
      if (epoch === state.deviceEpoch) {
        state.deviceLoading = false;
        updateDeviceControls();
      }
    }
  }, $('device-clear')),
);
window.addEventListener('folio-device-state', (event) => {
  if (state.chatMode !== 'device') return;
  state.deviceEpoch++;
  state.deviceLoading = false;
  $('device-progress').hidden = true;
  $('device-summary').textContent = 'On-device model unloaded';
  $('device-status').textContent = event.detail.message;
  $('device-panel').open = true;
  updateDeviceControls();
});
document.addEventListener('visibilitychange', () => {
  if (document.hidden && state.chatMode === 'device') {
    state.controller?.abort();
    window.FolioDevice?.terminate(
      'The model was unloaded while the tab was in the background to free your GPU.',
    );
  }
});
window.addEventListener('pagehide', () => window.FolioDevice?.terminate());
$('stop-button').addEventListener('click', () => state.controller?.abort());
$('holdings-search').addEventListener('input', renderHoldings);
$('holdings-sort').addEventListener('change', renderHoldings);
function openImport() {
  $('import-error').textContent = '';
  $('import-dialog').showModal();
  $('source-name').focus();
}
$('import-top').addEventListener('click', openImport);
$('close-import').addEventListener('click', () => $('import-dialog').close());
$('import-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const file = $('csv-file').files[0];
  if (!file) return;
  if (file.size > 1000000) {
    $('import-error').textContent = 'Choose a CSV smaller than 1 MB.';
    return;
  }
  $('import-submit').disabled = true;
  try {
    const r = await api('/api/portfolio/import', 'POST', {
      name: $('source-name').value.trim(),
      csv: await file.text(),
    });
    $('import-dialog').close();
    toast(`Imported ${r.count} holdings.`);
    await refresh();
    await route();
  } catch (error) {
    $('import-error').textContent = error.message;
  } finally {
    $('import-submit').disabled = false;
  }
});
async function renderPriceAlerts() {
  const rows = await api('/api/alerts');
  $('alerts-list').replaceChildren();
  for (const a of rows) {
    const row = el('div', 'list-row');
    const info = el('div');
    info.append(
      el('h3', '', `${a.symbol} ${a.condition} ${money(a.target_price)}`),
      el('p', '', `${a.exchange} · Created ${date(a.created)}`),
    );
    const actions = el('div', 'row-actions');
    actions.append(el('span', 'badge ' + a.status, a.status));
    if (a.status === 'pending')
      actions.append(
        button(
          'Confirm alert',
          async () => {
            await api(`/api/alerts/${a.id}/confirm`, 'POST');
            toast('Alert activated. Checked on broker refresh.');
            await renderAlerts();
          },
          'button primary',
        ),
      );
    if (['active', 'pending'].includes(a.status))
      actions.append(
        button(
          'Cancel',
          async () => {
            await api('/api/alerts/' + a.id, 'DELETE');
            await renderAlerts();
          },
          'button compact',
        ),
      );
    row.append(info, actions);
    $('alerts-list').append(row);
  }
  if (!rows.length)
    empty($('alerts-list'), 'No alerts yet. Create one here or ask Folio to prepare one.');
}
$('alert-form').addEventListener('submit', (e) => {
  e.preventDefault();
  guard(async () => {
    await api('/api/alerts', 'POST', {
      symbol: $('alert-symbol').value.trim().toUpperCase(),
      exchange: $('alert-exchange').value,
      condition: $('alert-condition').value,
      target_price: Number($('alert-price').value),
    });
    await renderAlerts();
    toast('Your alert is ready to review below.');
  }, e.submitter);
});
async function renderActivity() {
  const rows = await api('/api/activity');
  $('activity-list').replaceChildren(
    ...rows.map((r) => {
      const row = el('div', 'list-row');
      const info = el('div');
      info.append(
        el('h3', '', r.conversation_id ? 'Assistant request' : 'Background sync'),
        el('p', '', date(r.created)),
      );
      const details = el('div');
      for (const event of r.events)
        details.append(
          el(
            'span',
            'tool-chip' + (event.status === 'error' ? ' failed' : ''),
            `${toolLabels[event.name] || event.name.replaceAll('_', ' ')}${event.duration_ms != null ? ' · ' + (event.duration_ms < 1000 ? event.duration_ms + ' ms' : (event.duration_ms / 1000).toFixed(1) + ' s') : ''}`,
          ),
        );
      info.append(details);
      const actions = el('div', 'row-actions');
      actions.append(el('span', 'badge ' + r.status, r.status));
      if (r.conversation_id)
        actions.append(
          button(
            'Open conversation',
            async () => {
              state.conversation = r.conversation_id;
              location.hash = 'chat';
              const messages = await api('/api/conversations/' + r.conversation_id);
              $('chat-messages').replaceChildren();
              messages.forEach((m) => addMessage(m.role, m.content, false, m.sources || [], m));
              await route();
            },
            'button compact',
          ),
        );
      row.append(info, actions);
      return row;
    }),
  );
  if (!rows.length)
    empty(
      $('activity-list'),
      'Your assistant’s work will appear here after your first conversation.',
    );
}
$('refresh-activity').addEventListener('click', () => guard(renderActivity));
function connectionCard(logo, title, description, status, actions, timestamp = undefined) {
  const c = el('section', 'connection-card');
  const head = el('div', 'connection-head');
  const badge = el('span', 'badge', status);
  badge.classList.toggle(
    'badge-muted',
    ['Optional', 'Setup needed', 'Not configured', 'Unavailable'].includes(status),
  );
  head.append(el('span', 'connection-logo', logo), badge);
  c.append(head, el('h2', '', title), el('p', '', description));
  if (timestamp !== undefined)
    c.append(
      el(
        'small',
        'connection-synced',
        timestamp ? `Last synced · ${date(timestamp)}` : 'No successful sync yet',
      ),
    );
  const a = el('div', 'row-actions');
  a.append(...actions);
  c.append(a);
  return c;
}
async function renderConnections() {
  await refresh();
  const c = state.connections;
  const brokerStatus = new URLSearchParams(location.search).get('broker');
  if (brokerStatus) {
    const url = new URL(location.href);
    url.searchParams.delete('broker');
    history.replaceState(null, '', url);
    toast(
      brokerStatus === 'connected'
        ? 'Zerodha connected. Your holdings have been imported.'
        : 'Zerodha connected. Use Refresh holdings to retry the import.',
    );
  }
  const sync = (provider) =>
    guard(async () => {
      const r = await api(`/api/connections/${provider}/sync`, 'POST');
      toast(`Synced ${r.holdings} holdings.`);
      await renderConnections();
    });
  const cards = [
    connectionCard(
      'CSV',
      'Your holdings, your way',
      'Import a CSV from Groww, Zerodha, or another broker. Different exports may need matching to our template.',
      'Available',
      [
        button('Import holdings', openImport),
        ...(!state.portfolio.sources.some((source) => source.source !== 'sample')
          ? [
              button('Load sample', async () => {
                await api('/api/portfolio/sample', 'POST');
                await renderConnections();
              }),
            ]
          : []),
      ],
    ),
    connectionCard(
      'Zerodha',
      'Connect your demat holdings',
      'Bring your holdings into Folio through Zerodha’s secure login. Reconnect whenever your broker session expires.',
      c.zerodha.connected ? 'Connected' : c.zerodha.configured ? 'Ready to connect' : 'Unavailable',
      [
        button(
          !c.zerodha.configured
            ? 'Connection details'
            : c.zerodha.connected
              ? 'Reconnect Zerodha'
              : 'Connect Zerodha',
          async () => {
            if (!c.zerodha.configured) return setupInfo('zerodha');
            const d = await api('/api/connections/zerodha/connect', 'POST');
            location.assign(d.url);
          },
        ),
        ...(c.zerodha.connected
          ? [
              button('Refresh holdings', () => sync('zerodha')),
              button('Disconnect', async () => {
                await api('/api/connections/zerodha', 'DELETE');
                await renderConnections();
              }),
            ]
          : []),
      ],
      c.zerodha.last_sync,
    ),
    connectionCard(
      'OpenAlgo',
      'Connect Groww and other brokers',
      'Import holdings through your OpenAlgo instance. One active broker per instance.',
      c.openalgo.connected ? 'Connected' : c.openalgo.configured ? 'Ready to sync' : 'Available',
      [
        ...(c.openalgo.configured ? [button('Refresh holdings', () => sync('openalgo'))] : []),
        button(c.openalgo.connected ? 'Replace connection' : 'Connect OpenAlgo', () => {
          $('openalgo-form').reset();
          $('openalgo-error').hidden = true;
          $('openalgo-dialog').showModal();
          $('openalgo-url').focus();
        }),
        ...(c.openalgo.connected
          ? [
              button('Disconnect', async () => {
                await api('/api/connections/openalgo', 'DELETE');
                await renderConnections();
              }),
            ]
          : []),
      ],
      c.openalgo.last_sync,
    ),
    connectionCard(
      'Telegram',
      'Take the conversation with you',
      c.telegram.configured
        ? 'Chat with Folio in Telegram. Open the bot and tap Start to securely connect your account.'
        : 'Telegram is not available yet. You can continue chatting with Folio here.',
      c.telegram.connected
        ? 'Connected ' + c.telegram.account
        : c.telegram.configured
          ? 'Available'
          : 'Unavailable',
      [
        (() => {
          const action = button(
            c.telegram.connected ? 'Change account' : 'Connect Telegram',
            startTelegramPairing,
          );
          action.disabled = !c.telegram.configured;
          return action;
        })(),
        ...(c.telegram.connected
          ? [
              button(
                c.telegram.briefing ? 'Pause daily briefing' : 'Enable daily briefing',
                async () => {
                  await api(
                    '/api/connections/telegram/briefing?enabled=' + !c.telegram.briefing,
                    'POST',
                  );
                  await renderConnections();
                },
              ),
              button('Disconnect', async () => {
                await api('/api/connections/telegram', 'DELETE');
                await renderConnections();
              }),
            ]
          : []),
      ],
    ),
    connectionCard(
      'Folio',
      'Your portfolio companion',
      'Explore your holdings, ask follow-up questions, and review changes before they take effect. No paid fallback runs automatically.',
      c.model.configured ? 'Available' : 'Unavailable',
      [
        button(c.model.configured ? 'Open chat' : 'Availability details', () => {
          if (!c.model.configured) return setupInfo('model');
          location.hash = 'chat';
        }),
      ],
    ),
    connectionCard(
      'Research',
      'Evidence for the bigger picture',
      'Search several queries in parallel, read public pages, and follow numbered citations back to their sources. No search API key required.',
      c.search.configured ? 'Configured' : 'Optional',
      [button('How research works', () => setupInfo('research'))],
    ),
  ];
  $('connections-list').replaceChildren(...cards);
  $('sources-list').replaceChildren(
    ...state.portfolio.sources.map((s) => {
      const row = el('div', 'list-row');
      const info = el('div');
      info.append(el('h3', '', s.name), el('p', '', `Last snapshot: ${date(s.created)}`));
      row.append(
        info,
        button(
          'Remove source',
          async () => {
            if (!(await confirmSourceRemoval(s.name))) return;
            await api('/api/portfolio/sources/' + s.id, 'DELETE');
            await renderConnections();
          },
          'button compact',
        ),
      );
      return row;
    }),
  );
  if (!state.portfolio.sources.length)
    empty(
      $('sources-list'),
      'Import a CSV or connect a broker to bring your portfolio into view.',
      'Your sources will appear here',
    );
  const deliveries = await api('/api/deliveries');
  $('deliveries-list').replaceChildren(
    ...deliveries.map((d) => {
      const row = el('div', 'list-row');
      row.append(el('span', 'small', date(d.created)), el('span', 'badge ' + d.status, d.status));
      return row;
    }),
  );
  if (!deliveries.length)
    empty(
      $('deliveries-list'),
      'Once Telegram is connected, message delivery updates will appear here.',
    );
}
let registration = false;
$('google-signin').addEventListener('click', () =>
  guard(async () => {
    $('auth-error').textContent = '';
    const result = await api('/api/auth/google', 'POST');
    window.location.assign(result.url);
  }, $('google-signin')),
);
$('auth-toggle').addEventListener('click', () => {
  registration = !registration;
  $('auth-submit').textContent = registration ? 'Create account' : 'Sign in';
  $('auth-toggle').textContent = registration
    ? 'Already have an account? Sign in'
    : 'New here? Create an account';
  $('password').autocomplete = registration ? 'new-password' : 'current-password';
  $('auth-error').textContent = '';
});
$('auth-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  $('auth-submit').disabled = true;
  $('auth-error').textContent = '';
  try {
    await enter(
      await api('/api/auth/' + (registration ? 'register' : 'login'), 'POST', {
        email: $('email').value,
        password: $('password').value,
      }),
    );
    $('password').value = '';
  } catch (error) {
    $('auth-error').textContent = error.message;
  } finally {
    $('auth-submit').disabled = false;
  }
});
$('demo-button').addEventListener('click', () =>
  guard(async () => enter(await api('/api/auth/demo', 'POST')), $('demo-button')),
);
$('logout').addEventListener('click', () =>
  guard(async () => {
    state.controller?.abort();
    await api('/api/auth/logout', 'POST');
    showAuth();
  }),
);
(async () => {
  $('demo-button').disabled = true;
  $('auth-submit').disabled = true;
  try {
    const auth = await api('/api/auth/config');
    const google = auth.provider === 'supabase_google';
    $('google-signin').hidden = !google;
    $('google-signin').disabled = google && !auth.google_ready;
    $('google-signin-note').hidden = !google;
    $('google-signin-note').textContent = auth.google_ready
      ? 'Your password stays with Google. Folio only uses your account to sign you in.'
      : 'Google sign-in is being set up. Explore a sample portfolio meanwhile.';
    $('auth-form').hidden = google;
    $('auth-toggle').hidden = google;
    const authError = new URLSearchParams(location.search).get('auth_error');
    if (authError) {
      history.replaceState(null, '', location.pathname + location.hash);
      $('auth-error').textContent = 'Google sign-in did not finish. Please try again.';
    }
    await enter(await api('/api/me'));
  } catch {
    showAuth();
  } finally {
    $('demo-button').disabled = false;
    $('auth-submit').disabled = false;
    $('boot-screen').hidden = true;
  }
})();

// Model-proposed mutations are inert until the user uses these authenticated controls.
const pendingHeading = el('div', 'section-heading');
pendingHeading.append(el('h2', '', 'Changes waiting for your review'));
const pendingList = el('div', 'list-stack');
pendingList.id = 'pending-changes';
const watchHeading = el('div', 'section-heading');
watchHeading.append(el('h2', '', 'Your watchlist'));
const watchList = el('div', 'list-stack');
watchList.id = 'watchlist-list';
$('page-alerts').append(pendingHeading, pendingList, watchHeading, watchList);
async function renderAlerts() {
  await renderPriceAlerts();
  const [changes, watched] = await Promise.all([api('/api/actions'), api('/api/watchlist')]);
  pendingList.replaceChildren(
    ...changes.map((change) => {
      const row = el('div', 'list-row');
      const payload = change.payload;
      const label =
        change.kind === 'watchlist'
          ? `${payload.operation === 'add' ? 'Add' : 'Remove'} ${payload.exchange}:${payload.symbol} ${payload.operation === 'add' ? 'to' : 'from'} watchlist`
          : `Cancel ${payload.exchange}:${payload.symbol} alert ${payload.condition} ${money(payload.target_price)}`;
      const info = el('div');
      info.append(
        el('h3', '', label),
        el('p', '', 'Prepared by Folio. Confirm only if this matches what you requested.'),
      );
      const actions = el('div', 'row-actions');
      actions.append(
        button(
          'Confirm change',
          async () => {
            await api(`/api/actions/${change.id}/confirm`, 'POST');
            await renderAlerts();
            toast('Change confirmed.');
          },
          'button primary',
        ),
        button(
          'Reject',
          async () => {
            await api('/api/actions/' + change.id, 'DELETE');
            await renderAlerts();
          },
          'button compact',
        ),
      );
      row.append(info, actions);
      return row;
    }),
  );
  if (!changes.length) empty(pendingList, 'No pending changes.');
  watchList.replaceChildren(
    ...watched.map((item) => {
      const row = el('div', 'list-row');
      row.append(
        el('strong', '', item.symbol),
        el('span', 'badge', item.exchange),
        button(
          'Discuss with Folio',
          () => promptChat(`Help me research ${item.exchange}:${item.symbol}.`),
          'button compact',
        ),
      );
      return row;
    }),
  );
  if (!watched.length)
    empty(watchList, 'Ask Folio to add an instrument, then confirm the proposed change here.');
}
const mobileLogout = button(
  'Sign out',
  () => {
    $('logout').click();
  },
  'button compact mobile-only',
);
document.querySelector('.top-actions').append(mobileLogout);
function filterHistory() {
  const query = $('history-search').value.trim().toLowerCase();
  const rows = [...$('conversation-list').querySelectorAll('button')];
  for (const row of rows) row.hidden = !row.title.toLowerCase().includes(query);
  const none = !rows.some((row) => !row.hidden);
  $('history-empty').hidden = !none;
  $('history-empty').textContent = rows.length
    ? 'No matching conversations.'
    : 'No conversations yet. Start a new chat with Folio.';
}
$('history-search').addEventListener('input', filterHistory);
$('open-history').addEventListener('click', () =>
  guard(async () => {
    $('history-search').value = '';
    await renderConversations();
    $('history-dialog').showModal();
    $('history-search').focus();
  }, $('open-history')),
);
$('close-history').addEventListener('click', () => $('history-dialog').close());

let telegramPairing = null;
function stopTelegramPairing(cancel = false) {
  const previous = telegramPairing;
  telegramPairing = null;
  if (!previous) return;
  clearTimeout(previous.timer);
  if (cancel && previous.id && !previous.connected) {
    api(`/api/connections/telegram/pairing/${previous.id}`, 'DELETE').catch(() => {});
  }
}
function closeTelegramPairing() {
  stopTelegramPairing(true);
  if ($('telegram-dialog').open) $('telegram-dialog').close();
}
function pairingError(message) {
  $('telegram-dialog').dataset.state = 'expired';
  $('telegram-pair-status').textContent = message;
  $('telegram-open').hidden = true;
  $('telegram-open').removeAttribute('href');
  $('telegram-copy').hidden = true;
  $('telegram-retry').hidden = false;
  $('telegram-expiry').textContent = '';
}
async function checkTelegramPairing(current) {
  if (telegramPairing !== current || current.checking || current.connected) return;
  clearTimeout(current.timer);
  if (Date.now() >= current.deadline) {
    pairingError('This connection link has expired. Get a new one to continue.');
    return;
  }
  current.checking = true;
  try {
    const result = await api(`/api/connections/telegram/pairing/${current.id}`);
    if (telegramPairing !== current) return;
    if (result.status === 'connected') {
      current.connected = true;
      $('telegram-dialog').dataset.state = 'connected';
      $('telegram-title').textContent = 'You’re connected';
      $('telegram-description').textContent =
        'Folio is ready on Telegram. Ask about your portfolio, just like you do here.';
      $('telegram-pair-status').textContent =
        `${result.account || 'Your Telegram account'} is connected`;
      $('telegram-steps').hidden = true;
      $('telegram-expiry').textContent = '';
      $('telegram-copy').hidden = true;
      $('telegram-retry').hidden = true;
      $('telegram-open').textContent = 'Message Folio';
      $('telegram-open').href = current.url.split('?')[0];
      $('telegram-done').textContent = 'Done';
      await renderConnections();
    } else if (result.status !== 'pending') {
      current.finished = true;
      pairingError(
        result.status === 'expired'
          ? 'This connection link has expired. Get a new one to continue.'
          : 'This connection link is no longer active. Try again to get a new one.',
      );
    } else {
      $('telegram-pair-status').textContent = 'Waiting for you to tap Start…';
      const remaining = Math.max(1, Math.ceil((current.deadline - Date.now()) / 60000));
      $('telegram-expiry').textContent =
        `This link expires in ${remaining} ${remaining === 1 ? 'minute' : 'minutes'}.`;
    }
  } catch {
    if (telegramPairing === current)
      $('telegram-pair-status').textContent =
        'Reconnecting… Your connection may still complete. We’ll keep checking.';
  } finally {
    current.checking = false;
    if (telegramPairing === current && !current.connected && !current.finished)
      current.timer = setTimeout(() => checkTelegramPairing(current), 2000);
  }
}
async function startTelegramPairing() {
  stopTelegramPairing(true);
  const current = {};
  telegramPairing = current;
  $('telegram-title').textContent = 'Connect Telegram';
  $('telegram-description').textContent =
    'Open Folio’s bot in Telegram and tap Start. We’ll connect your account automatically.';
  $('telegram-dialog').dataset.state = 'loading';
  $('telegram-steps').hidden = false;
  $('telegram-pair-status').textContent = 'Preparing your connection…';
  $('telegram-expiry').textContent = '';
  $('telegram-open').hidden = true;
  $('telegram-open').removeAttribute('href');
  $('telegram-copy').hidden = true;
  $('telegram-retry').hidden = true;
  $('telegram-done').textContent = 'Cancel';
  if (!$('telegram-dialog').open) $('telegram-dialog').showModal();
  try {
    const result = await api('/api/connections/telegram/pair', 'POST');
    if (telegramPairing !== current) {
      if (result.pairing_id)
        api(`/api/connections/telegram/pairing/${result.pairing_id}`, 'DELETE').catch(() => {});
      return;
    }
    const url = new URL(result.url);
    if (
      url.protocol !== 'https:' ||
      url.hostname !== 't.me' ||
      !/^\/[A-Za-z0-9_]{5,32}$/.test(url.pathname) ||
      !/^[A-Za-z0-9_-]{32,64}$/.test(url.searchParams.get('start') || '') ||
      !result.pairing_id
    )
      throw new Error('Telegram connection is unavailable. Please try again later.');
    current.id = result.pairing_id;
    current.url = url.href;
    current.deadline = Date.now() + result.expires_in * 1000;
    $('telegram-dialog').dataset.state = 'waiting';
    $('telegram-open').href = current.url;
    $('telegram-open').textContent = 'Open Telegram';
    $('telegram-open').hidden = false;
    $('telegram-copy').hidden = false;
    await checkTelegramPairing(current);
  } catch (error) {
    if (telegramPairing === current) pairingError(error.message);
  }
}
$('close-telegram').addEventListener('click', closeTelegramPairing);
$('telegram-done').addEventListener('click', closeTelegramPairing);
$('telegram-dialog').addEventListener('cancel', () => stopTelegramPairing(true));
$('telegram-dialog').addEventListener('close', () => stopTelegramPairing(true));
$('telegram-retry').addEventListener('click', () =>
  guard(startTelegramPairing, $('telegram-retry')),
);
$('telegram-copy').addEventListener('click', () =>
  guard(async () => {
    if (!telegramPairing?.url) return;
    if (!navigator.clipboard?.writeText)
      throw new Error('Use Open Telegram to connect your account.');
    await navigator.clipboard.writeText(telegramPairing.url);
    toast('Connection link copied. Open it in Telegram and tap Start.');
  }, $('telegram-copy')),
);
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && telegramPairing?.id) checkTelegramPairing(telegramPairing);
});
window.addEventListener('pagehide', () => stopTelegramPairing());

function showSetup(title, description, details = '') {
  $('setup-title').textContent = title;
  $('setup-description').textContent = description;
  $('setup-details').textContent = details;
  $('setup-details').hidden = !details;
  $('setup-actions').replaceChildren();
  $('setup-dialog').showModal();
}
function setupInfo(provider) {
  const info = {
    zerodha: [
      'Zerodha connection unavailable',
      'Zerodha sign-in has not been enabled for this Folio installation. You can import a holdings CSV or explore a sample portfolio in the meantime.',
      'When available, you will sign in securely with Zerodha. Your password and OTP stay with your broker.',
    ],
    openalgo: [
      'OpenAlgo connection unavailable',
      'An OpenAlgo connection is not available for this account. You can import your broker holdings as a CSV instead.',
      'OpenAlgo currently supports one active broker per instance. Folio can sync holdings only for the account assigned to that connection.',
    ],
    telegram: [
      'Telegram is not available yet',
      'Telegram messaging has not been enabled for this Folio installation. You can continue chatting with Folio here.',
      'When available, connect your Telegram account by opening Folio’s bot and tapping Start.',
    ],
    model: [
      'Folio chat is unavailable',
      'Chat has not been enabled for this Folio installation. Your holdings and other portfolio features remain available.',
    ],
    research: [
      'How research works',
      'Folio searches public sources in parallel and can read selected articles. Citations link to retrieved sources; blocked pages remain labelled as snippets.',
      'Research availability depends on public search providers. Some sites block automated access; Folio will indicate when only a search snippet is available.',
    ],
  }[provider];
  showSetup(...info);
}
$('close-setup').addEventListener('click', () => $('setup-dialog').close());
$('close-openalgo').addEventListener('click', () => $('openalgo-dialog').close());
$('openalgo-dialog').addEventListener('close', () => $('openalgo-form').reset());
$('openalgo-form').addEventListener('submit', (event) => {
  event.preventDefault();
  guard(async () => {
    $('openalgo-error').hidden = true;
    try {
      const result = await api('/api/connections/openalgo', 'POST', {
        base_url: $('openalgo-url').value.trim(),
        api_key: $('openalgo-key').value,
      });
      $('openalgo-dialog').close();
      await renderConnections();
      toast(`OpenAlgo connected. Imported ${result.holdings} holdings.`);
    } catch (error) {
      $('openalgo-error').textContent = error.message;
      $('openalgo-error').hidden = false;
    } finally {
      $('openalgo-key').value = '';
    }
  }, $('save-openalgo'));
});
function confirmSourceRemoval(name) {
  const dialog = $('confirm-dialog');
  $('confirm-title').textContent = 'Remove this portfolio source?';
  $('confirm-description').textContent =
    `“${name}” and its holdings will be removed from this workspace. You can import the source again later.`;
  dialog.returnValue = '';
  return new Promise((resolve) => {
    dialog.addEventListener('close', () => resolve(dialog.returnValue === 'confirm'), {
      once: true,
    });
    dialog.showModal();
  });
}

for (const link of document.querySelectorAll('nav a[data-page]')) {
  link
    .querySelector('span:first-child')
    .replaceChildren(icon(link.dataset.page === 'chat' ? 'folio' : link.dataset.page));
}
for (const [id, name, label] of [
  ['import-top', 'plus', 'Import holdings'],
  ['new-chat', 'plus', 'New chat'],
  ['open-history', 'clock', 'History'],
  ['close-history', 'close', ''],
  ['logout', 'logout', ''],
  ['close-import', 'close', ''],
  ['close-setup', 'close', ''],
]) {
  $(id).replaceChildren(icon(name, 18));
  if (label) $(id).append(document.createTextNode(label));
}
for (const node of document.querySelectorAll('.sidebar-note>.brand-accent'))
  node.replaceChildren(icon('folio', 24));
for (const [i, node] of [...document.querySelectorAll('.prompt-grid button>span')].entries())
  node.replaceChildren(icon(['overview', 'search', 'folio'][i], 23));
document.querySelector('.dialog-symbol').append(icon('file', 24));
for (const node of document.querySelectorAll('[data-folio-mark]'))
  node.replaceChildren(icon('folio', 24));
document.querySelector('.skip-link').addEventListener('click', (event) => {
  event.preventDefault();
  $('main-content').focus();
});
for (const section of document.querySelectorAll('main>.page')) {
  const heading = section.querySelector('h1');
  if (heading) {
    heading.id = section.id + '-title';
    section.setAttribute('aria-labelledby', heading.id);
  }
}
updateComposer();
