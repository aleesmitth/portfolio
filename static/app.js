import { bars, columnChart, el, hideTip, legend, lineChart, shortDate, sparkline } from './charts.js';
import { gestures } from './touch.js';

const $ = (id) => document.getElementById(id);
const css = (name) => `var(--${name})`;
// What each colour stands for, the same in every chart (style.css has the shades)
const MINE = css('s1'), MOVED = [css('s1'), css('s1-2')], PUT_IN = css('own'), GAIN = css('gain'), LOSS = css('loss'), RECEIVED = [GAIN, css('gain-2')], PAID = [LOSS, css('loss-2')];
const MARKET = { 'S&P 500': css('sp500'), 'Nasdaq 100': css('nasdaq') };

// ── Formatting ──────────────────────────────────────────────────────────────
// The eye beside the total puts dots in place of every figure, so any figure shown has to go through here
const mask = (figure) => (filters.hide ? '•••' : figure);
// The same for a sentence that comes already written. Its dates and names like AL30 stay
const maskText = (text) => (filters.hide ? text.replace(/\b\d\d\/\d\d\/\d{4}|\b\d(?:[\d,.]*\d)?/g, (found) => (found.includes('/') ? found : mask(found))) : text);
const money = (v, digits = 0) => (v == null ? '–' : `${v < 0 ? '−' : ''}$${mask(Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits }))}`);
const cents = (v) => money(v, 2);
const signed = (v, digits = 0) => (v == null ? '–' : `${v > 0 ? '+' : ''}${money(v, digits)}`);
const percent = (v, digits = 1) => (v == null ? '–' : `${v < 0 ? '−' : ''}${mask(Math.abs(v * 100).toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits }))}%`);
const signedPercent = (v, digits = 1) => (v == null ? '–' : `${v > 0 ? '+' : ''}${percent(v, digits)}`);
const compact = (v) => {
  const a = Math.abs(v), s = v < 0 ? '−' : '';
  if (filters.hide) return `${s}$${mask()}`;
  return a >= 1e6 ? `${s}$${+(a / 1e6).toFixed(1)}M` : a >= 1e4 ? `${s}$${+(a / 1e3).toFixed(1)}K` : `${s}$${a.toLocaleString('en-US', { maximumFractionDigits: a < 100 ? 2 : 0 })}`;
};
const units = (v) => mask(v.toLocaleString('en-US', { maximumFractionDigits: v % 1 ? 2 : 0 }));
const ratio = (v, digits = 2) => (v == null ? '–' : mask(v.toFixed(digits)));
const tone = (v) => (v > 0.00001 ? 'up' : v < -0.00001 ? 'down' : '');
const change = (v, text) => el('span', { class: tone(v), text });
const days = (n) => (n >= 60 ? `${mask(Math.round(n / 30.4))} months` : `${mask(Math.round(n))} days`);

// ── State ───────────────────────────────────────────────────────────────────
const TABS = { overview: 'Overview', holdings: 'Holdings', performance: 'Performance', activity: 'Activity', data: 'Data' };
// Some sections are in parts, with their names at the top. Swiping goes through all of them in this order
const PARTS = { holdings: ['Held now', 'All tickers'], activity: ['Trading', 'Money', 'History'] }, part = { holdings: 'Held now', activity: 'Trading' };
const SCREENS = Object.keys(TABS).flatMap((key) => (PARTS[key] || ['']).map((name) => [key, name]));
const ICONS = {
  overview: '<rect x="3.5" y="3.5" width="7" height="9" rx="1.2"/><rect x="13.5" y="3.5" width="7" height="5" rx="1.2"/><rect x="13.5" y="11.5" width="7" height="9" rx="1.2"/><rect x="3.5" y="15.5" width="7" height="5" rx="1.2"/>',
  holdings: '<rect x="3" y="7.5" width="18" height="12.5" rx="1.8"/><path d="M8.5 7.5V5.8A1.8 1.8 0 0 1 10.3 4h3.4a1.8 1.8 0 0 1 1.8 1.8v1.7M3 13h18"/>',
  performance: '<path d="m3 17 6-6 4 4 8-8.5M15.5 6.5H21V12"/>',
  activity: '<path d="M4 8.5h15.5M15.5 4.5l4 4-4 4M20 15.5H4.5M8.5 11.5l-4 4 4 4"/>',
  data: '<path d="M12 15.5V4M7.5 8.5 12 4l4.5 4.5M4 15v3.2A1.8 1.8 0 0 0 5.8 20h12.4a1.8 1.8 0 0 0 1.8-1.8V15"/>',
  filters: '<path d="M4 7h9.5M18.5 7H20M4 17h1.5M10.5 17H20"/><circle cx="16" cy="7" r="2.5"/><circle cx="8" cy="17" r="2.5"/>',
  table: '<rect x="3.5" y="4.5" width="17" height="15" rx="1.8"/><path d="M3.5 9.5h17M3.5 14.5h17M9.5 9.5v10"/>',
  chart: '<path d="M4 4v14.2A1.8 1.8 0 0 0 5.8 20H20M7.5 15.2l3.8-4.6 3.2 2.6 5-6.2"/>',
  add: '<circle cx="12" cy="12" r="9"/><path d="M12 8v8M8 12h8"/>',
  remove: '<circle cx="12" cy="12" r="9"/><path d="M8 12h8"/>',
  grip: '<path d="M5 9.5h14M5 14.5h14"/>',
  back: '<path d="M20 12H4.5M11 5l-7 7 7 7"/>',
  eye: '<path d="M2 12s3.6-6.5 10-6.5S22 12 22 12s-3.6 6.5-10 6.5S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
};
ICONS.closed = `${ICONS.eye}<path d="M4 3.5l16 17"/>`;
const saved = (() => { try { return JSON.parse(localStorage.getItem('view')) || {}; } catch { return {}; } })();
const filters = { range: 'ALL', broker: '', scope: 'all', fx: 'ccl', profitIn: 'Dollars', compare: ['S&P 500'], compareTicker: ['S&P 500'], hide: false, ...saved };
if (filters.private) filters.hide = true;
let state = null, messages = [], request = 0;
// updating: what's shown is from last time, until Python has started. trouble: why it stayed like that
let updating = false, refreshing = false, trouble = '';
const touch = matchMedia('(pointer: coarse)'), narrow = matchMedia('(max-width: 560px)');
const tab = () => (location.hash.slice(1) in TABS ? location.hash.slice(1) : 'overview');
const screen = () => [tab(), part[tab()]].join(' '), hasFigures = () => tab() in USUAL && (!PARTS[tab()] || part[tab()] === PARTS[tab()][0]);

async function api(path, body) {
  if (globalThis.tracker) {  // the web version: the same Python, running in this browser (web/start.js)
    const answer = await globalThis.tracker(path, body);
    if (answer.error) throw new Error(answer.error);
    return answer;
  }
  const response = await fetch(path, body && { method: 'POST', headers: { 'X-App': 'portfolio-tracker' }, body: JSON.stringify(body) })
    .catch(() => { throw new Error('The tracker isn’t running. Open run.bat again.'); });
  const data = await response.json().catch(() => ({ error: 'Unexpected answer from the tracker.' }));
  if (data.error) throw new Error(data.error);
  return data;
}

// Holdings is about today, and Performance about everything since the first purchase, whatever period the others show
const dated = () => !['holdings', 'performance'].includes(tab());
const wants = () => ({ ...filters, range: dated() ? filters.range : 'ALL' });
const view = () => { const { range, broker, scope, fx } = wants(); return [range, broker, scope, fx].join(); };
let viewed = '', coming = null;  // which view the state is of, and which one has been asked for
async function load() {
  const mine = ++request, wanted = coming = view();
  if (!updating || wanted !== viewed) $('main').classList.add('busy');
  try {
    const next = await api(`/api/state?${new URLSearchParams(wants())}`);
    if (mine !== request) return;
    const same = updating && JSON.stringify(next) === JSON.stringify(state), typing = document.activeElement?.matches('.search');
    [state, viewed, updating, trouble] = [next, wanted, false, ''];
    keep();
    if (same) working(); else keepPlace(render);
    if (typing && !same) { const box = document.querySelector('.search'); box?.focus(); box?.setSelectionRange(search.length, search.length); }
  } catch (err) {
    if (mine !== request) return;
    if (updating) {
      updating = false;
      trouble = `These are the figures from last time. ${err.message}`;
      render();
    } else $('main').replaceChildren(el('div', { class: 'notice', text: err.message }));
  } finally {
    if (mine === request) { coming = null; $('main').classList.remove('busy'); }
  }
}

// The web version takes a few seconds to start, so it opens with what it showed last time. It's kept on this device, like the files
function keep() {
  if (!globalThis.tracker || (!dated() && filters.range !== 'ALL')) return;  // it opens in Overview
  try {
    if (state.empty) localStorage.removeItem('last');
    else localStorage.setItem('last', JSON.stringify({ version: globalThis.tracker.version, view: viewed, state }));
  } catch { localStorage.removeItem('last'); }  // no room for it
}
function openWithLast() {
  try {
    const last = globalThis.tracker && JSON.parse(localStorage.getItem('last'));
    if (last?.version !== globalThis.tracker?.version || last?.view !== view()) return;
    [state, viewed, updating] = [last.state, last.view, true];
    render();
    document.body.classList.remove('starting');
  } catch { [state, updating] = [null, false]; }
}
function working() {
  $('refresh').disabled = updating || refreshing;  // it spins meanwhile
  $('updating').hidden = !updating;
}

// Another period changes the height of everything, so the card being read is put back where it was. If the page
// is too short for that, the next period tries again, unless the user has scrolled
let reading = null;
function keepPlace(redraw) {
  const line = innerHeight * 0.35, cards = () => [...$('main').querySelectorAll('.card')].map((c) => ({ name: c.querySelector('h2')?.firstChild?.data, at: c.getBoundingClientRect() }));
  if (reading?.screen !== screen() || Math.abs(reading.y - scrollY) > 1) {
    const read = scrollY > 0 && cards().find((c) => c.name && c.at.top < line && c.at.bottom > line);
    reading = read ? { screen: screen(), name: read.name, top: read.at.top } : null;
  }
  redraw();
  const now = reading && cards().find((c) => c.name === reading.name);
  if (now) scrollBy(0, now.at.top - (reading.top + now.at.height > line ? reading.top : 130));  // from its start if the rest would be out of sight
  if (reading) reading.y = scrollY;
}

const remember = () => localStorage.setItem('view', JSON.stringify(filters));
function setFilter(name, value) {
  filters[name] = value;
  remember();
  load();
}

// ── Moving around ───────────────────────────────────────────────────────────
// With a finger, the phone's back button goes to Overview from any section and leaves the app from there.
// With a mouse, back is the browser's: through every section seen
let shown = '';
const places = {};  // how far down each screen was
function go(key) {
  if (key === tab()) {
    if (touch.matches) scrollTo({ top: 0, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
    return null;
  }
  if (touch.matches && key === 'overview' && history.state?.above) {
    history.back();
    return new Promise((done) => addEventListener('popstate', done, { once: true }));
  }
  if (touch.matches && tab() !== 'overview') history.replaceState(history.state, '', `#${key}`);
  else history.pushState({ above: true }, '', `#${key}`);
  moved();
  return null;
}
function moved() {
  if (!state || screen() === shown) return;
  places[shown] = scrollY;
  render();
  scrollTo(0, (touch.matches && places[screen()]) || 0);
  if (view() !== (coming ?? viewed)) load();
}

// What opens over the page takes a step in the history, so that the phone's back button closes it
function openBox(box) {
  if (box.open) return;
  box.showModal();
  if (touch.matches) history.pushState({ ...history.state, box: box.id }, '');
}
const BOXES = [$('detail'), $('sheet')];
for (const box of BOXES) {
  box.addEventListener('click', (e) => { if (e.target === box) box.close(); });
  box.addEventListener('close', () => { hideTip(); if (history.state?.box === box.id) history.back(); });
}
addEventListener('popstate', () => {
  for (const box of BOXES) if (box.open && history.state?.box !== box.id) box.close();
  moved();
});

function render() {
  hideTip();
  const top = scrollY;
  shown = screen();
  $('tabs').replaceChildren(...Object.entries(TABS).map(([key, name]) =>
    iconButton(key, name, { 'aria-current': tab() === key && 'page', onclick: () => go(key) })));
  $('where').textContent = TABS[tab()];
  $('refresh').hidden = !state.files.length;
  $('preferences').hidden = state.empty || !hasFigures();
  working();
  const page = state.empty ? welcome : { overview, holdings, performance, activity, data }[tab()];
  // Cards are attached before their charts draw, because charts measure their width
  const later = [];
  $('main').replaceChildren(...[trouble && el('div', { class: 'notice', role: 'status', text: trouble }), ...page((fn) => later.push(fn))].filter(Boolean));
  later.forEach((fn) => fn());
  scrollTo(0, top);  // the page is shorter for a moment while it's drawn again
}

const icon = (name) => `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name]}</svg>`;
function iconButton(drawing, name, props) {
  const button = el('button', { title: name, 'aria-label': name, ...props });
  button.innerHTML = icon(drawing);
  return button;
}

function segments(name, options) {
  return el('div', { class: 'segments', role: 'group', 'aria-label': name }, options.map(([value, text]) =>
    el('button', { text, 'aria-pressed': String((filters[name] || state.filters[name]) === value), onclick: (e) => {
      for (const other of e.target.parentElement.children) other.setAttribute('aria-pressed', String(other === e.target));
      setFilter(name, value);
    } })));
}

function dropdown(name, label, options) {
  const box = el('select', { 'aria-label': label, onchange: (e) => setFilter(name, e.target.value) },
    options.map(([value, text]) => el('option', { value, text, selected: filters[name] === value })));
  return box;
}

const both = () => state.brokers.length > 1, hasIEB = () => state.brokers.includes('IEB') && state.filters.broker !== 'Balanz';
const RATES = [['ccl', 'Dollar CCL'], ['mep', 'Dollar MEP']], SCOPES = [['all', 'All investments'], ['equity', 'Stocks & CEDEARs only']];
const rateMenu = () => dropdown('fx', 'Exchange rate', RATES);
const brokerPick = () => segments('broker', [...(state.all_moved ? [['IEB', 'IEB portfolio'], ['Balanz', 'Closed at Balanz']] : [['IEB', 'IEB'], ['Balanz', 'Balanz']]), ['all', 'Both']]);
// On a narrow screen only the period stays in sight. The rest is behind a button, and what isn't as usual is written below
// The period stays in sight when scrolling. Where there's none to choose, something else goes first in the row
const ranges = () => segments('range', ['1M', '3M', '6M', 'YTD', '1Y', 'ALL'].map((r) => [r, r === 'ALL' ? 'All' : r]));
const partPick = () => el('div', { class: 'parts', role: 'group', 'aria-label': `Parts of ${TABS[tab()]}` }, PARTS[tab()].map((name) => el('button', { text: name, 'aria-pressed': String(part[tab()] === name), onclick: () => {
  part[tab()] = name;
  moved();
  document.querySelector('.parts [aria-pressed=true]').focus({ preventScroll: true });  // it's a new button by now
} })));
const filterRow = (first) => [el('div', { class: `filters${dated() ? ' pinned' : ' still'}` }, first,
  iconButton('filters', 'More filters', { class: `tool more${unusual().length ? ' on' : ''}`, 'aria-haspopup': 'dialog', onclick: openFilters }),
  el('div', { class: 'others' }, both() && brokerPick(), dropdown('scope', 'Investments included', SCOPES), rateMenu())),
  unusual().length > 0 && el('p', { class: 'unusual muted small', text: unusual().join(' · ') })];
function unusual() {
  const { broker, scope, fx } = state.filters, name = { IEB: 'IEB only', Balanz: state.all_moved ? 'Closed at Balanz' : 'Balanz only', all: 'Both brokers' }[broker];
  return [both() && broker !== (state.all_moved ? 'IEB' : 'all') && name, scope === 'equity' && SCOPES[1][1], fx === 'mep' && RATES[1][1]].filter(Boolean);
}
function openFilters() {
  const choice = (name, pick) => el('div', { class: 'choice' }, el('h3', { text: name }), pick);
  $('sheet').replaceChildren(el('div', { class: 'card-head' }, el('h2', { text: 'Filters' }), el('button', { class: 'quiet', text: 'Done', onclick: () => $('sheet').close() })),
    ...[both() && choice('Broker', brokerPick()), choice('Investments', segments('scope', SCOPES)), choice('Exchange rate', segments('fx', RATES))].filter(Boolean));
  $('sheet').className = '';
  $('sheet').setAttribute('aria-label', 'Filters');
  openBox($('sheet'));
}

const period = () => ({ '1M': 'in the last month', '3M': 'in the last 3 months', '6M': 'in the last 6 months', YTD: 'this year', '1Y': 'in the last year' }[state.filters.range]
  || `since ${shortDate(state.first_day)}`);

// ── Building blocks ─────────────────────────────────────────────────────────
function card(title, note, body, tableOf, about) {
  const content = el('div', {}, body);
  const tools = el('div', { class: 'card-tools' });
  if (tableOf) {
    let twin = null;
    const button = iconButton('table', 'Show as a table', { class: 'tool', onclick: () => {
      const show = !twin?.isConnected;
      if (show) content.after(twin = tableOf()); else twin.remove();
      content.hidden = show;
      button.innerHTML = icon(show ? 'chart' : 'table');
      button.title = show ? 'Show as a chart' : 'Show as a table';
      button.setAttribute('aria-label', button.title);
    } });
    tools.append(button);
  }
  // On a phone a long description goes behind the "?", so that the card starts with what it shows
  const long = narrow.matches && note && (note instanceof Node || note.length > 80), lines = [long && el('p', {}, note), ...(about || [])].filter(Boolean);
  return el('section', { class: 'card' }, el('div', { class: 'card-head' },
    el('div', {}, el('h2', {}, title, lines.length > 0 && help(title, ...lines)), note && !long && el('p', {}, note)), tools), content);
}

// A "?" that opens an explanation. The browser closes it on a click elsewhere or Escape
let helps = 0;
const help = (about, ...lines) => explained(el('button', { class: 'what', type: 'button', text: '?', 'aria-label': `What “${about}” means` }), about, lines);
function explained(button, about, lines) {
  const id = `help-${++helps}`, box = el('div', { class: 'help', id, popover: 'auto' }, el('strong', { text: about }), lines.filter(Boolean).map((t) => (t instanceof Node ? t : el('p', {}, t))));
  button.setAttribute('popovertarget', id);
  box.addEventListener('toggle', (e) => {
    box.watch?.abort();
    if (e.newState !== 'open') return;
    const from = button.getBoundingClientRect(), size = box.getBoundingClientRect(), below = from.bottom + 8;
    box.style.left = `${Math.max(8, Math.min(from.left - 24, innerWidth - size.width - 8))}px`;
    box.style.top = `${Math.max(8, below + size.height > innerHeight - 8 ? from.top - size.height - 8 : below)}px`;
    box.style.visibility = 'visible';  // hidden until it's in its place
    addEventListener('scroll', () => { if (Math.abs(button.getBoundingClientRect().top - from.top) > 4) box.hidePopover(); }, { capture: true, signal: (box.watch = new AbortController()).signal });
  });
  return [button, box];
}

// A small table for a "?": rows are [what, a figure per column]. With steps, the rows are joined as a timeline
const mini = (title, columns, rows, steps) => el('table', { class: `mini${steps ? ' steps' : ''}` },
  el('thead', {}, el('tr', {}, el('th', { text: title }), columns.map((c) => el('th', { text: c })))),
  el('tbody', {}, rows.map(([what, ...figures]) => el('tr', {}, el('td', {}, what),
    figures.map((f) => el('td', { class: /^\+|ahead$/.test(f) ? 'up' : /^−|behind$/.test(f) ? 'down' : '', text: f }))))));

const tile = (label, value, note, sign, about) => el('div', { class: 'tile' }, el('div', { class: 'label' }, label, about && help(label, ...about)),
  el('div', { class: `value ${sign == null ? '' : tone(sign)}`, text: value }), note && el('div', { class: 'note' }, note));

const sorted = (rows, column, down) => (column ? [...rows].sort((a, b) => {
  const x = column.get(a), y = column.get(b);
  if (x == null || y == null) return (x == null) - (y == null);
  return (x < y ? -1 : x > y ? 1 : 0) * (down ? -1 : 1);
}) : rows);

// A table on a phone: one line per row, with nothing to move sideways. On the right goes the figure it's sorted by.
// brief: {title, sub, value: the column shown at first, note, has: the columns already in the title and the line below it}
function lines(columns, rows, { sort, descending, onrow, brief, first = 10 }) {
  const list = el('div'), usual = columns.find((c) => c.name === brief.value), text = (r, c) => (c.show ? c.show(r) : c.get(r)) ?? '–';
  let by = columns.find((c) => c.name === sort), down = descending, all = rows.length <= first * 1.3;
  const turn = el('button', { class: 'quiet', onclick: () => { down = !down; draw(); } });
  const right = (r) => {
    if (!by || by === usual || brief.has.includes(by.name)) return [text(r, usual), brief.note && el('span', { class: 'sub' }, brief.note(r))];
    const shown = text(r, by);
    return [shown, !shown.querySelector?.('.sub') && el('span', { class: 'sub' }, `${usual.name} `, text(r, usual))];
  };
  const draw = () => {
    turn.textContent = down ? '↓' : '↑';
    turn.setAttribute('aria-label', down ? 'Descending' : 'Ascending');
    list.replaceChildren(...sorted(rows, by, down).slice(0, all ? rows.length : first).map((r) => el(onrow ? 'button' : 'div', { class: 'entry', onclick: onrow && (() => onrow(r)) },
      el('span', { class: 'what-it-is' }, el('strong', {}, brief.title(r)), el('span', { class: 'sub' }, brief.sub(r))), el('span', { class: 'figures' }, right(r)))),
    ...(all ? [] : [el('button', { class: 'quiet every', text: `Show all ${mask(rows.length)}`, onclick: () => { all = true; draw(); } })]));
  };
  draw();
  return el('div', { class: 'lines' }, rows.length > 2 && el('div', { class: 'sort' }, el('label', {}, 'Sort by ', el('select', { onchange: (e) => { by = columns[e.target.selectedIndex]; down = !by.left; draw(); } },
    columns.map((c) => el('option', { text: c.name, selected: c === by })))), turn), list);
}

// The figures at the top of a section. On a phone they go in one block, three across, so that the chart comes
// sooner: the note and the explanation come up on tapping one
const SHORT = { 'Portfolio value': 'Total value', 'Value in pesos': 'In pesos', 'Gain from prices': 'From prices', 'Money you put in': 'You put in', 'Cost per $100 traded': 'Cost per $100', 'Ahead of the Nasdaq 100': 'Over Nasdaq', 'Behind the Nasdaq 100': 'Under Nasdaq',
  'Below the peak': 'From peak', 'Typical bad day': 'Bad day', 'Correlation with the S&P 500': 'Correlation', 'Best on the last day': 'Best last day', 'Worst on the last day': 'Worst last day', 'Purchases and sales': 'Trades', 'Dividends and interest': 'Dividends', 'Ahead of the S&P 500': 'Ahead of S&P', 'Behind the S&P 500': 'Behind S&P', 'Value of holdings': 'Value', 'What they cost': 'Cost', 'Unrealised result': 'Unrealised',
  'Largest holding': 'Largest', 'Beta to S&P 500': 'Beta', 'Positive months': 'Months up', 'Result of closed trades': 'Closed trades', 'Average time held': 'Time held', 'Result of sales': 'From sales' };
function figure(label, value, note, sign, about) {
  if (!narrow.matches) return tile(label, value, note, sign, about);
  const inside = [el('span', { class: 'label', text: SHORT[label] || label }), el('strong', { class: `${sign == null ? '' : tone(sign)}${value.length > 9 ? ' long' : ''}`, text: value })];
  const lines = [note && note[0].toUpperCase() + note.slice(1), ...(about || [])].filter(Boolean);
  return el('div', { class: 'stat' }, lines.length ? explained(el('button', { type: 'button' }, inside), label, lines) : el('div', {}, inside));
}
const figures = (...list) => el('div', { class: narrow.matches ? 'stats' : 'tiles' }, list);

// columns: [{name, get, show, left}]; click a header to sort
function table(columns, rows, { sort, descending = true, tall, onrow, brief, first } = {}) {
  if (brief && narrow.matches && rows.length) return lines(columns, rows, { sort, descending, onrow, brief, first });
  const box = el('div', { class: `table ${tall ? 'tall' : ''}` });
  let by = sort, down = descending;
  const draw = () => {
    const list = sorted(rows, columns.find((c) => c.name === by), down);
    box.replaceChildren(el('table', {},
      el('thead', {}, el('tr', {}, columns.map((c) => el('th', { class: c.left && 'left', scope: 'col', 'aria-sort': by === c.name && (down ? 'descending' : 'ascending') },
        el('button', { text: c.name + (by === c.name ? (down ? ' ↓' : ' ↑') : ''), onclick: () => { down = by === c.name ? !down : !c.left; by = c.name; draw(); } }))))),
      el('tbody', {}, list.map((r) => el('tr', { class: onrow && 'link', onclick: onrow && (() => onrow(r)) }, columns.map((c) => {
        const shown = c.show ? c.show(r) : c.get(r);
        return el('td', { class: c.left && 'left' }, shown ?? '–');
      }))))));
  };
  draw();
  return rows.length ? box : el('p', { class: 'muted', text: 'Nothing in this period.' });
}

const named = (key) => state.assets[key]?.ticker || state.assets[key]?.name || key;
const security = (key, extra) => el('span', {}, el('button', { class: 'link-name', text: named(key), onclick: (e) => { e.stopPropagation(); openAsset(key); } }),
  el('span', { class: 'sub', text: extra ?? state.assets[key]?.name ?? '' }));

// ── The figures of each section ─────────────────────────────────────────────
// Any of them can go at the top of any section (openPreferences). Each one is: name, what it is, and what gives
// [value, note, sign, explanation, a label other than the name], or nothing when this view doesn't have it
function against(name) {
  const p = state.performance, index = p.benchmarks[name], since = shortDate(p.days[0]);
  const versus = (other) => `${money(Math.abs(p.profit - other))} ${p.profit < other ? 'behind' : 'ahead'}`;
  return index && [signed(p.profit - index.kept), `bought on the same days and never sold, it would have made ${signed(index.kept)}`, p.profit - index.kept, [
    `What if you had bought the ${name} on the same days?`,
    mini('', ['It made', 'You’re'], [['Never selling', signed(index.kept), versus(index.kept)], ['Selling when you did', signed(index.profit), versus(index.profit)]]),
    p.opening > 1 && `It starts with what you already had invested on ${since}.`,
    'The index includes dividends, but no trading costs.'], `${p.profit < index.kept ? 'Behind' : 'Ahead of'} the ${name}`];
}
const sumOf = (rows, key) => rows.reduce((t, r) => t + r[key], 0);
const indexReturn = (name) => { const index = state.performance.benchmarks[name]; return index && [signedPercent(index.twr), `${period()}, with dividends`, index.twr]; };
const months = () => Object.entries(state.performance.monthly).flatMap(([year, y]) => y.months.map((value, i) => ({ value, name: monthName(`${year}-${String(i + 1).padStart(2, '0')}`) }))).filter((m) => m.value != null);
const ofMonth = (m) => m && [signedPercent(m.value), m.name, m.value];
const extreme = (rows, key, sign) => rows.filter((r) => r[key] != null).sort((a, b) => sign * (b[key] - a[key]))[0];
const ofHolding = (r, key, digits, note) => r && [`${r.ticker || r.name} ${signedPercent(r[key], digits)}`, note(r), r[key]];
const ofDay = (found) => found && [signedPercent(found[0]), shortDate(found[1]), found[0]];
const judged = () => state.stats?.count > 0 && state.stats;  // the sales that count for the win rate and its friends
const FIGURES = {
  Money: {
    total: ['Portfolio value', 'What it’s all worth today', () => [money(state.total), state.cash ? `includes ${money(state.cash)} in cash at IEB` : 'cash not included']],
    pesos: ['Value in pesos', 'The total, at today’s dollar rate', () => { const v = state.total * state.rate; return [`ARS ${mask(v >= 1e6 ? `${(v / 1e6).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}M` : v.toLocaleString('en-US', { maximumFractionDigits: 0 }))}`, `at the ${state.filters.fx.toUpperCase()} rate of ${shortDate(state.as_of)}`]; }],
    day: ['Last day', 'What you gained or lost that day', () => [signed(state.day.gain), `${signedPercent(state.day.pct, 2)} on ${shortDate(state.day.date)}`, state.day.gain]],
    profit: ['Profit', 'What you made, with dividends and costs', () => {
      const p = state.performance, whole = state.filters.range === 'ALL', since = shortDate(p.days[0]);
      return [signed(p.profit), p.put_in ? `${signedPercent(p.profit / p.put_in)} on the ${money(p.put_in)} you ${whole ? 'put in' : 'had or added'} ${period()}` : period(), p.profit, p.put_in ? [
        ...(whole ? [
          `You put in ${money(p.put_in)}. Today it’s worth ${money(state.total)}, so you ${p.profit < 0 ? 'lost' : 'made'} ${money(Math.abs(p.profit))}.`,
        ] : [
          p.profit < 0 ? `You have ${money(state.total)} today, after losing ${money(-p.profit)} ${period()}. Without that loss you’d have ${money(p.put_in)}.`
            : `You have ${money(state.total)} today, and ${money(p.profit)} of it was made ${period()}. Without that you’d have ${money(p.put_in)}.`,
          `That ${money(p.put_in)} is what you had on ${since}, counting any money you added or took out after.`,
        ]),
        whole && 'What you put in is the money you added, minus what you took out.'] : [
        'What you made on everything held or sold in this view: price changes, dividends and interest, less costs.']];
    }],
    prices: ['Gain from prices', 'Profit before dividends and costs', () => { const p = state.performance; return [signed(p.price_gain), `${period()}, before dividends and costs`, p.price_gain, [
      mini('', [''], [['Price changes', signed(p.price_gain, 2)], ['Dividends and interest', signed(p.income, 2)], ['Costs', signed(-(p.fees + p.charges), 2)], ['Profit', signed(p.profit, 2)]])]]; }],
    putIn: ['Money you put in', 'What you added, minus what you took out', () => { const p = state.performance; return p.put_in && [money(p.put_in), state.filters.range === 'ALL' ? 'added, minus what you took out' : `what you had on ${shortDate(p.days[0])}, plus what you added after`]; }],
    income: ['Dividends and interest', 'What you received', () => [cents(state.performance.income), 'received']],
    costs: ['Costs', 'Commissions, taxes and charges', () => { const p = state.performance; return [cents(p.fees + p.charges), `${cents(p.fees)} trading, ${cents(p.charges)} account`]; }],
    costRate: ['Cost per $100 traded', 'What each purchase or sale costs you', () => {
      const trades = state.trades.filter((t) => state.assets[t.asset]?.type !== 'Fund'), traded = sumOf(trades, 'usd');
      return traded > 0 && [cents(sumOf(trades, 'fee') / traded * 100), `on ${money(traded)} bought and sold ${period()}`, null, ['Commissions and taxes on trades. Funds aren’t counted, and neither are the broker’s account charges.']];
    }],
    rate: ['Dollar rate', 'Pesos per dollar today', () => [`ARS ${mask(state.rate.toLocaleString('en-US', { maximumFractionDigits: 0 }))}`, `${state.filters.fx.toUpperCase()} on ${shortDate(state.as_of)}`]],
  },
  Returns: {
    twr: ['Return', 'How much each dollar grew', () => { const p = state.performance, sp = p.benchmarks['S&P 500']; return [signedPercent(p.twr), sp ? `S&P 500: ${signedPercent(sp.twr)}` : 'time-weighted', p.twr, [
      `How much $1 invested on ${shortDate(p.days[0])} and never touched would have grown.${tab() === 'overview' ? ' The chart below follows it day by day.' : ''}`,
      'It ignores how much money you had at each moment, so it’s the one to compare with an index. The % under Profit is different because there your larger amounts count for more.']]; }],
    xirr: ['Yearly return', 'Per year, on your own money (XIRR)', () => { const { xirr } = state.performance; return [signedPercent(xirr), xirr == null ? 'needs over a month of data' : 'on your own money (XIRR)', xirr]; }],
    sp500: ['Compared with the S&P 500', 'If you had bought it on the same days', () => against('S&P 500')],
    nasdaq: ['Compared with the Nasdaq 100', 'If you had bought it on the same days', () => against('Nasdaq 100')],
    sp500Return: ['S&P 500', 'Its own return', () => indexReturn('S&P 500')],
    nasdaqReturn: ['Nasdaq 100', 'Its own return', () => indexReturn('Nasdaq 100')],
    month: ['This month', 'Return so far this month', () => ofMonth(months().at(-1))],
    bestMonth: ['Best month', 'The month with the highest return', () => ofMonth(extreme(months(), 'value', 1))],
    worstMonth: ['Worst month', 'The month with the lowest return', () => ofMonth(extreme(months(), 'value', -1))],
    bestDay: ['Best day', 'The day with the highest return', () => ofDay(state.performance.risk?.best_day)],
    worstDay: ['Worst day', 'The day with the lowest return', () => ofDay(state.performance.risk?.worst_day)],
    daysUp: ['Days up', 'How many days ended with a gain', () => {
      const p = state.performance, moved = p.gains.filter((g, i) => g !== 0 || p.returns[i] !== 0), up = moved.filter((g) => g > 0).length;
      return moved.length > 0 && [percent(up / moved.length, 0), `${mask(up)} of ${mask(moved.length)} days`];
    }],
  },
  Risk: {
    volatility: ['Volatility', 'How much it swings in a year', () => withRisk((r) => [percent(r.volatility, 0), 'yearly swing of returns'])],
    sharpe: ['Sharpe ratio', 'Return for the risk taken', () => withRisk((r) => [ratio(r.sharpe), 'above 1 is good'])],
    sortino: ['Sortino ratio', 'Like Sharpe, counting only bad swings', () => withRisk((r) => [ratio(r.sortino), 'like Sharpe, counting only bad swings', null, ['The return above a 4% risk-free rate, per unit of downward swing. Higher is better.']])],
    fall: ['Largest fall', 'From a high to the low that followed', () => withRisk((r) => [percent(r.max_drawdown), `${shortDate(r.peak)} to ${shortDate(r.trough)}`, r.max_drawdown])],
    fromPeak: ['Below the peak', 'How far it is today from its best point', () => withRisk((r) => [percent(r.drawdown_now), r.drawdown_now < -0.0005 ? 'today, from the best point of the period' : 'at its best point of the period', r.drawdown_now])],
    badDay: ['Typical bad day', 'One day in twenty is worse than this', () => withRisk((r) => [percent(r.var95), 'one day in twenty was worse', r.var95, ['Also called the 95% value at risk.']])],
    beta: ['Beta to S&P 500', 'How much it moves when the index does', () => withRisk((r) => [ratio(r.beta), 'below 1 moves less'])],
    correlation: ['Correlation with the S&P 500', 'Whether they move together', () => withRisk((r) => [ratio(r.correlation), '1 moves together, 0 is unrelated'])],
    monthsUp: ['Positive months', 'How many months ended with a gain', () => withRisk((r) => [`${mask(r.positive_months)} of ${mask(r.months)}`])],
  },
  Holdings: {
    value: ['Value of holdings', 'What you hold today, without cash', () => [money(state.invested_value), `${mask(state.holdings.length)} open`]],
    cost: ['What they cost', 'What you paid for what you hold', () => [money(sumOf(state.holdings, 'cost')), 'at each purchase day’s rate']],
    unrealised: ['Unrealised result', 'Gain or loss on what you still hold', () => { const cost = sumOf(state.holdings, 'cost'), open = sumOf(state.holdings, 'unrealised'); return [signed(open), cost ? signedPercent(open / cost) : '', open]; }],
    largest: ['Largest holding', 'How much of the total is in one', () => { const [top] = state.holdings; return [top ? `${narrow.matches && top.ticker ? `${top.ticker} ` : ''}${percent(top.weight, 0)}` : '–', top?.name]; }],
    report: ['Next earnings', 'Which holding reports next', () => { const [r] = reporting(); return r && [`${named(r.key)} ${dayMonth(r.report.day)}`, [inDays(until(r.report.day)), REPORTED[r.report.when]].filter(Boolean).join(', ')]; }],
    three: ['Three largest', 'How much of the total they are', () => { const top = state.holdings.slice(0, 3); return state.holdings.length > 3 && [percent(sumOf(top, 'weight'), 0), top.map((r) => r.ticker || r.name).join(', ')]; }],
    cash: ['Cash at IEB', 'Not invested', () => hasIEB() && state.filters.scope === 'all' && [money(state.cash)]],
    best: ['Best holding', 'The one that gained the most, in %', () => ofHolding(extreme(state.holdings, 'unrealised_pct', 1), 'unrealised_pct', 0, (r) => `${signed(r.unrealised)} since you bought it`)],
    worst: ['Worst holding', 'The one that gained the least, in %', () => ofHolding(extreme(state.holdings, 'unrealised_pct', -1), 'unrealised_pct', 0, (r) => `${signed(r.unrealised)} since you bought it`)],
    bestToday: ['Best on the last day', 'The holding that did best', () => ofHolding(extreme(state.holdings, 'day_pct', 1), 'day_pct', 1, (r) => `${signed(r.day)} on ${shortDate(state.as_of)}`)],
    worstToday: ['Worst on the last day', 'The holding that did worst', () => ofHolding(extreme(state.holdings, 'day_pct', -1), 'day_pct', 1, (r) => `${signed(r.day)} on ${shortDate(state.as_of)}`)],
  },
  Trades: {
    closed: ['Result of closed trades', 'What your sales made or lost', () => {
      const s = state.stats, has = (type) => state.closed.some((c) => state.assets[c.asset].type === type), some = [has('Fund') && 'funds', has('Bond') && 'bonds'].filter(Boolean).join(' and ');
      return s && [signed(s.realised), `${mask(s.sales)} sales${some ? `, ${some} included` : ''}`, s.realised];
    }],
    winRate: ['Win rate', 'How many sales made money', () => {
      const s = judged(), funds = state.closed.filter((c) => state.assets[c.asset].type === 'Fund').length, conversions = s && s.sales - funds > s.count;
      const aside = s && s.sales > s.count ? `; ${[funds && 'funds', conversions && 'same-day bond conversions'].filter(Boolean).join(' and ')} aside` : '';
      return s && [percent(s.win_rate, 0), `${mask(s.wins)} of ${mask(s.count)} made money${aside}`];
    }],
    averageWin: ['Average win', 'Of the sales that made money', () => judged() && [money(judged().average_win), `average loss ${money(judged().average_loss)}`]],
    averageLoss: ['Average loss', 'Of the sales that lost money', () => judged()?.average_loss != null && [money(judged().average_loss), `average win ${money(judged().average_win)}`, judged().average_loss]],
    average: ['Average trade', 'What a sale makes, wins and losses together', () => { const s = judged(), made = s && (s.wins * (s.average_win || 0) + (s.count - s.wins) * (s.average_loss || 0)) / s.count; return s && [signed(made, 2), `over ${mask(s.count)} sales`, made]; }],
    profitFactor: ['Profit factor', 'Gained for each $1 lost', () => judged() && [judged().profit_factor > 100 ? `Over ${mask(100)}` : ratio(judged().profit_factor, 1), 'gained per $1 lost']],
    held: ['Average time held', 'From purchase to sale', () => judged() && [days(judged().held_days)]],
    bestTrade: ['Best trade', 'The sale that made the most', () => { const s = judged(); return s && [named(s.best.asset), `${signed(s.best.pnl)}; worst ${named(s.worst.asset)}, ${signed(s.worst.pnl)}`]; }],
    worstTrade: ['Worst trade', 'The sale that made the least', () => { const s = judged(); return s && [named(s.worst.asset), `${signed(s.worst.pnl)}, sold on ${shortDate(s.worst.sold)}`]; }],
    trades: ['Purchases and sales', 'How many you made', () => { const bought = state.trades.filter((t) => t.side === 'Buy').length, sold = state.trades.length - bought; return [String(mask(state.trades.length)), `${mask(bought)} bought, ${mask(sold)} sold ${period()}`]; }],
  },
};
const withRisk = (get) => state.performance.risk && get(state.performance.risk);
const ALL_FIGURES = Object.assign({}, ...Object.values(FIGURES));
const USUAL = { overview: ['profit', 'twr', 'xirr', 'sp500', 'income', 'costs'], holdings: ['value', 'cost', 'unrealised', 'largest', 'cash'],
  performance: ['volatility', 'sharpe', 'fall', 'beta', 'monthsUp'], activity: ['closed', 'winRate', 'averageWin', 'profitFactor', 'held', 'bestTrade'] };

// What was chosen for each section: {figures: which, and in what order}. A section that isn't here is as usual
const chosen = (() => { try { return JSON.parse(localStorage.getItem('cards')) || {}; } catch { return {}; } })();
const myList = () => (chosen[tab()]?.figures || USUAL[tab()]).filter((id) => id in ALL_FIGURES);
function choose(figures) {
  if (String(figures) === String(USUAL[tab()])) delete chosen[tab()]; else chosen[tab()] = { figures };
  localStorage.setItem('cards', JSON.stringify(chosen));
  render();
}
function myFigures() {
  const list = myList().map((id) => {
    const [name, what, get] = ALL_FIGURES[id], [value, note, sign, about, label = name] = get() || [];
    return value && figure(label, value, note || (narrow.matches && what), sign, about);  // on a phone every one says something when tapped
  }).filter(Boolean);
  return list.length > 0 && figures(...list);
}

let group = 'Money';
function openPreferences() {
  drawPreferences();
  $('sheet').className = 'preferences';
  $('sheet').setAttribute('aria-label', 'Preferences');
  openBox($('sheet'));
  $('sheet').scrollTop = 0;
}
function drawPreferences() {
  const sheet = $('sheet'), mine = myList(), again = (figures) => { choose(figures); drawPreferences(); };
  const row = (id, drawing, action, press, grip) => {
    const [name, what, get] = ALL_FIGURES[id], found = get();
    return el('li', { 'data-id': id }, iconButton(drawing, `${action} ${name}`, { class: `tool ${drawing}`, onclick: press }), el('span', { class: 'what-it-is' }, el('strong', { text: name }), el('span', { class: 'sub', text: found ? what : 'Not available in this view' })),
      el('span', { class: `now ${found && found[2] != null ? tone(found[2]) : ''}`, text: found ? found[0] : '–' }), grip);
  };
  const remove = (id) => {
    const at = mine.indexOf(id);
    again(mine.filter((x) => x !== id));
    (sheet.querySelectorAll('.choices .remove')[at] || sheet.querySelector('.choices .add'))?.focus({ preventScroll: true });
  };
  const add = (id) => {
    // The list above grows by one, so what's under the finger is kept where it is
    const at = () => sheet.querySelector('.more-figures').getBoundingClientRect().top, before = at();
    again([...mine, id]);
    sheet.scrollTop += at() - before;
    sheet.querySelector('.choices .add')?.focus({ preventScroll: true });
  };
  const list = el('ul', { class: 'choices' }, mine.map((id) => row(id, 'remove', 'Remove', () => remove(id), iconButton('grip', `Move ${ALL_FIGURES[id][0]}`, { class: 'tool grip' }))));
  reorder(list, sheet, () => again([...list.children].map((li) => li.dataset.id)));
  const more = Object.keys(FIGURES[group]).filter((id) => !mine.includes(id));
  sheet.replaceChildren(el('div', { class: 'card-head' }, el('div', {}, el('h2', { text: 'Preferences' }), el('p', { text: `The cards ${TABS[tab()]} shows on this device` })), el('button', { class: 'quiet', text: 'Done', onclick: () => sheet.close() })),
    el('h3', { text: mine.length ? 'Shown' : 'None shown' }), list, el('h3', { class: 'more-figures', text: 'Add more' }),
    el('div', { class: 'segments', role: 'group', 'aria-label': 'Kind of card' }, Object.keys(FIGURES).map((n) => el('button', { text: n, 'aria-pressed': String(n === group), onclick: () => { group = n; drawPreferences(); } }))),
    more.length ? el('ul', { class: 'choices' }, more.map((id) => row(id, 'add', 'Add', () => add(id)))) : el('p', { class: 'muted', text: 'They’re all shown already.' }),
    chosen[tab()]?.figures ? el('button', { class: 'quiet usual', text: `Put ${TABS[tab()]} back as it was`, onclick: () => again(USUAL[tab()]) }) : '');
}

// Rows that are dragged by their handle, or moved with the arrow keys on it. The others move around the one held, so that it keeps the finger
function reorder(list, box, done) {
  const middle = (row) => { const r = row.getBoundingClientRect(); return r.top + r.height / 2; };
  // Otherwise the browser also takes it for a flick, and ignores a tap that comes right after
  list.addEventListener('touchstart', (e) => { if (e.target.closest('.grip')) e.preventDefault(); }, { passive: false });
  list.addEventListener('pointerdown', (e) => {
    const grip = e.target.closest('.grip'), row = grip?.closest('li');
    if (!row || e.button) return;
    e.preventDefault();
    const hold = e.clientY - row.getBoundingClientRect().top, before = [...list.children].indexOf(row), end = new AbortController(), { signal } = end;
    grip.setPointerCapture(e.pointerId);
    row.classList.add('held');
    grip.addEventListener('pointermove', ({ clientY: y }) => {
      const edge = box.getBoundingClientRect();
      if (y < edge.top + 100) box.scrollTop -= 8; else if (y > edge.bottom - 50) box.scrollTop += 8;
      while (row.previousElementSibling && y < middle(row.previousElementSibling)) row.after(row.previousElementSibling);
      while (row.nextElementSibling && y > middle(row.nextElementSibling)) row.before(row.nextElementSibling);
      row.style.translate = '0';
      row.style.translate = `0 ${y - hold - row.getBoundingClientRect().top}px`;
    }, { signal });
    const drop = () => { end.abort(); row.classList.remove('held'); row.style.translate = ''; if ([...list.children].indexOf(row) !== before) done(); };
    grip.addEventListener('pointerup', drop, { signal });
    grip.addEventListener('pointercancel', drop, { signal });
  });
  list.addEventListener('keydown', (e) => {
    const row = e.target.closest('.grip')?.closest('li'), up = e.key === 'ArrowUp', other = row && (up ? row.previousElementSibling : e.key === 'ArrowDown' && row.nextElementSibling);
    if (!other) return;
    e.preventDefault();
    if (up) row.after(other); else row.before(other);
    const { id } = row.dataset;
    done();
    box.querySelector(`[data-id="${id}"] .grip`).focus();
  });
}

// The names of the indexes are also the buttons that show and hide their lines. Which ones are on is kept in filters[place]
const lineSwitches = (names, place, redraw) => names.map((name) => el('button', { class: 'line-switch', 'aria-pressed': String(filters[place].includes(name)), onclick: (e) => {
  const on = !filters[place].includes(name);
  filters[place] = on ? [...filters[place], name] : filters[place].filter((n) => n !== name);
  remember();
  e.currentTarget.setAttribute('aria-pressed', String(on));
  redraw();
} }, el('i', { class: 'line', style: `background:${MARKET[name]}` }), name));

// ── Overview ────────────────────────────────────────────────────────────────
function overview(later) {
  const p = state.performance, since = shortDate(p.days[0]);
  const out = [mismatch(), heroRow(p), oldStatement(), reportingSoon(), ...filterRow(ranges()), myFigures()];
  const mine = { name: 'Your portfolio', short: 'You', color: MINE, values: p.index, width: 2.5 }, growth = el('div', { class: 'chart' });
  const lines = () => [mine, ...Object.entries(p.benchmarks).filter(([name]) => filters.compare.includes(name)).map(([name, b]) => ({ name, short: name, color: MARKET[name], values: b.index, width: 1.5 }))];
  const drawGrowth = () => lineChart(growth, { days: p.days, series: lines(), zero: true, format: (v) => signedPercent(v), tick: (v, end) => (end ? signedPercent(v, 0) : percent(v, 0)), height: 300, label: `Portfolio return: ${lines().map((s) => `${s.name} ${signedPercent(s.values.at(-1))}`).join(', ')}` });
  const key = legend([{ ...mine, name: narrow.matches ? mine.short : mine.name }]);
  key.append(...lineSwitches(Object.keys(p.benchmarks), 'compare', drawGrowth));
  const growthCard = card('Return compared with the market', `How much $1 invested on ${since} would have grown. Adding or taking out money doesn’t move your line.`, [key, growth],
    () => table([{ name: 'Date', get: (r) => r.d, show: (r) => shortDate(r.d), left: true }, ...lines().map((s) => ({ name: s.name, get: (r) => s.values[r.i], show: (r) => signedPercent(s.values[r.i]) }))],
      p.days.map((d, i) => ({ d, i })), { sort: 'Date', tall: true }), [
      mini('An example', ['You have', 'Your line'], [['You deposit $100', '$100', '0%'], ['It grows 10%', '$110', '+10%'],
        ['You deposit $1,000', '$1,110', '+10%'], ['It all grows 10%', '$1,221', '+21%']], true),
      'It’s the same as 10% compounding twice. The S&P 500 and Nasdaq lines work the same way. Tap their names above the chart to show or hide them.']);
  later(drawGrowth);

  const worth = [{ name: 'Portfolio value', color: MINE, values: p.value, width: 2.5 }, { name: 'Money you put in', color: PUT_IN, values: p.invested, dash: true, width: 1.5 }];
  const gap = { above: { name: 'Profit', color: GAIN, shape: 'box' }, below: { name: 'Loss', color: LOSS, shape: 'box' },
    format: (v, i) => signed(v) + (p.put_in && p.invested[i] > 1 ? ` (${signedPercent(v / p.invested[i])})` : '') };
  const last = p.days.length - 1, made = p.value[last] - p.invested[last];
  if (p.put_in && p.invested[last] > 1) worth[0].end = { text: signedPercent(made / p.invested[last]), color: css(made < 0 ? 'loss-ink' : 'gain-ink') };
  // In dollars an old 10% is a sliver beside today's; as a % it's as tall on any day
  const part = p.value.map((v, i) => (p.invested[i] > 1 ? v / p.invested[i] - 1 : null));
  const share = [{ name: 'Profit or loss', color: MINE, width: 2.5, values: part, end: worth[0].end && { ...worth[0].end, alone: true } },
    { name: 'Money you put in', color: PUT_IN, dash: true, base: true, values: part.map(() => 0), real: { values: p.invested, format: (v) => money(v) } }];
  const about = el('span'), value = el('div'), pick = el('div', { class: 'segments', role: 'group', 'aria-label': 'Show in' });
  const showIn = (unit) => {
    const inPercent = unit === '%', chart = el('div', { class: 'chart' }), lines = inPercent ? share : worth;
    about.textContent = [inPercent ? `Your profit or loss since ${shortDate(state.first_day)}, as a % of the money you put in.` : `The gap between the two lines is your profit or loss since ${shortDate(state.first_day)}.`,
      !(hasIEB() && state.filters.scope === 'all') && 'Cash isn’t counted, so both lines drop when you sell.'].filter(Boolean).join(' ');
    pick.replaceChildren(...['Dollars', '%'].map((u) => el('button', { text: u, 'aria-pressed': String(u === unit), onclick: () => { filters.profitIn = u; remember(); showIn(u); } })));
    value.replaceChildren(legend(lines), chart);
    lineChart(chart, { days: p.days, series: lines, zero: true, height: 280, ...(inPercent
      ? { gap: { ...gap, format: (v, i) => signed(p.value[i] - p.invested[i]) }, format: (v) => signedPercent(v), tick: (v) => percent(v, 0), label: 'Profit or loss as a percentage of the money you put in' }
      : { gap, format: (v) => money(v), tick: compact, label: 'Portfolio value and the money you put in' }) });
  };
  const profitCard = card('Your profit over time', about, [p.put_in && el('div', { style: 'margin-bottom:10px' }, pick), value],
    () => table([{ name: 'Date', get: (r) => r.d, show: (r) => shortDate(r.d), left: true }, ...worth.map((s) => ({ name: s.name, get: (r) => s.values[r.i], show: (r) => money(s.values[r.i]) })),
      { name: 'Profit or loss', get: (r) => p.value[r.i] - p.invested[r.i], show: (r) => change(p.value[r.i] - p.invested[r.i], signed(p.value[r.i] - p.invested[r.i])) },
      p.put_in && { name: '%', get: (r) => part[r.i], show: (r) => change(part[r.i], signedPercent(part[r.i])) }].filter(Boolean),
      p.days.map((d, i) => ({ d, i })), { sort: 'Date', tall: true }), p.put_in && [
      mini('An example', ['Dollars', '%'], [['You deposit $1,000', '$0', '0%'], ['It grows to $1,100', '+$100', '+10%'], ['You deposit another $1,000', '+$100', '+5%']], true)]);
  later(() => showIn(p.put_in ? filters.profitIn : 'Dollars'));

  growthCard.classList.add('wide');
  profitCard.classList.add('wide');
  const { date, gain, pct, movers } = state.day;
  out.push(el('div', { class: 'columns even' }, growthCard, whatMoved(date, gain, pct, movers), profitCard, contribution()));
  return out;
}

// What each holding did on one day. The same for the last one in Overview and for any other in the calendar
const biggest = (rows, key) => [...rows.filter((r) => r[key] > 0).slice(0, 6), ...rows.filter((r) => r[key] < 0).slice(-6)];  // on each side
function whatMoved(day, gain, pct, movers) {
  const rows = movers.filter((r) => Math.abs(r.gain) >= 0.005 || r.bought || r.sold), name = (r) => (state.assets[r.key] ? named(r.key) : r.key), open = (r) => state.assets[r.key] && openAsset(r.key);
  const did = (r) => [r.bought > 0.5 && `bought ${money(r.bought)}`, r.sold > 0.5 && `sold ${money(r.sold)}`, r.income > 0.005 && `received ${cents(r.income)}`, r.income < -0.005 && `charged ${cents(-r.income)}`].filter(Boolean).join(', ');
  const upper = (text) => text.replace(/^./, (c) => c.toUpperCase()), events = rows.filter(did).map((r) => `${name(r)}: ${did(r)}.`).join(' ');
  const shown = biggest([...rows].sort((a, b) => b.gain - a.gain), 'gain');
  return card(`What moved it on ${dayMonth(day)}`, null, [
    el('p', { class: 'facts', style: 'margin-bottom:8px' }, el('span', {}, 'In total ', el('strong', {}, change(gain, `${signed(gain, 2)} (${signedPercent(pct, 2)})`)))),
    shown.length ? bars(shown.map((r) => ({ name: name(r), value: r.gain, note: r.change == null ? '' : `Price ${signedPercent(r.change, 2)}`, onclick: state.assets[r.key] && (() => open(r)) })), { format: (v) => signed(v, Math.abs(v) < 10 ? 2 : 0), signed: true }) : el('p', { class: 'muted', text: 'Nothing moved.' }),
    events && el('p', { class: 'muted small', style: 'margin-top:8px', text: events })].filter(Boolean),
  () => table([
    { name: 'Security', get: name, show: (r) => (state.assets[r.key] ? security(r.key, upper(did(r)) || undefined) : el('span', {}, el('strong', { text: r.key }), el('span', { class: 'sub', text: upper(did(r)) }))), left: true },
    { name: 'Price', get: (r) => r.change, show: (r) => (r.change == null ? '–' : change(r.change, signedPercent(r.change, 2))) },
    { name: 'US share', get: (r) => r.us, show: (r) => (r.us == null ? '–' : change(r.us, signedPercent(r.us, 2))) },
    { name: 'Result', get: (r) => r.gain, show: (r) => change(r.gain, signed(r.gain, 2)) }], rows, { sort: 'Result', onrow: narrow.matches && open, brief: { title: name, sub: (r) => upper(did(r)) || state.assets[r.key]?.name || '', value: 'Result',
    note: (r) => (r.change == null ? '' : ['price ', change(r.change, signedPercent(r.change, 2))]), has: ['Security'] } }),
  ['What each investment added to your total that day, or took from it. Tap one to open it.', 'In the table, “Price” is what you hold, in dollars, and “US share” is the same company in the US.']);
}

// An IEB statement says up to which day it goes, so this doesn't depend on having traded. Balanz's file doesn't say it
// A figure that isn't what the broker printed matters more than anything else on the page
function mismatch() {
  const wrong = state.checks.filter((c) => c.vital && !c.ok).length;
  return wrong > 0 && el('div', { class: 'notice', role: 'status' }, 'Something here doesn’t match your broker’s file, so don’t rely on these figures yet. ', el('button', { text: 'See what doesn’t match', onclick: () => { folds.Checks = true; go('data'); } }));
}

function oldStatement() {
  if (!hasIEB() || !isOld('IEB')) return null;
  return el('p', { class: 'old muted small' }, `Your last IEB statement ends on ${shortDate(lastDay('IEB'))}, so anything newer isn’t counted. `, el('button', { text: 'Add a newer one', onclick: () => go('data') }));
}

// The days companies report earnings, which can move their price a lot
const until = (iso) => Math.round((new Date(`${iso}T00:00`) - new Date().setHours(0, 0, 0, 0)) / 864e5);
const inDays = (n) => (n < 2 ? ['today', 'tomorrow'][n] : `in ${n} days`);
const dayMonth = (iso) => shortDate(iso).slice(0, -5);
const REPORTED = { before: 'before the market opens', after: 'after the market closes', around: 'not confirmed yet' };
const reportDay = (r) => `${r.when === 'around' ? 'around ' : ''}${dayMonth(r.day)}`;
const reporting = () => state.holdings.map((h) => ({ ...h, report: state.reports[h.key] })).filter((h) => h.report && until(h.report.day) >= 0)
  .sort((a, b) => (a.report.day < b.report.day ? -1 : a.report.day > b.report.day ? 1 : b.value - a.value));
function reportingSoon() {
  const soon = reporting().filter((h) => until(h.report.day) <= 7);
  return soon.length > 0 && el('p', { class: 'old muted small' }, 'Reporting earnings soon: ', soon.flatMap((h, i) => [i > 0 && '; ', el('button', { text: named(h.key), onclick: () => openAsset(h.key) }),
    ` ${h.report.when === 'around' ? `around ${dayMonth(h.report.day)}` : [inDays(until(h.report.day)), REPORTED[h.report.when]].filter(Boolean).join(', ')}`]), '.');
}
function nextReports() {
  const rows = reporting(), wait = (r) => inDays(until(r.report.day));
  return rows.length > 0 && card('Next earnings', 'When each company you hold reports its results, which can move its price a lot. Until a company confirms the day, it’s an estimate from last year’s, shown as “around”. Index funds don’t report.', table([
    { name: 'Security', get: (r) => named(r.key), show: (r) => security(r.key), left: true },
    { name: 'Date', get: (r) => r.report.day, show: (r) => el('span', {}, reportDay(r.report), !narrow.matches && REPORTED[r.report.when] && el('span', { class: 'sub', text: REPORTED[r.report.when] })) },
    { name: 'Days left', get: (r) => until(r.report.day), show: wait },
    { name: 'Weight', get: (r) => r.weight, show: (r) => percent(r.weight) },
  ], rows, { sort: 'Date', descending: false, onrow: (r) => openAsset(r.key), brief: { title: (r) => named(r.key), sub: (r) => [wait(r), REPORTED[r.report.when]].filter(Boolean).join(', '), value: 'Date',
    note: (r) => `${percent(r.weight)} of the total`, has: ['Security', 'Days left'] } }));
}

function heroRow(p) {
  return el('div', { class: 'hero' }, el('div', {},
    el('div', { class: 'muted', text: 'Portfolio value' }),
    el('div', { class: 'total' }, el('div', { class: 'figure', text: money(state.total) }),
      iconButton(filters.hide ? 'closed' : 'eye', filters.hide ? 'Show numbers' : 'Hide numbers', { id: 'hide', class: 'tool', onclick: hideOrShow })),
    el('div', {}, change(state.day.pct, `${signed(state.day.gain)} (${signedPercent(state.day.pct, 2)})`), el('span', { class: 'muted', text: ` on ${shortDate(state.day.date)}` }))),
  el('div', { class: 'muted small' },
    el('div', { text: state.cash ? `Includes ${money(state.cash)} in cash at IEB` : 'Cash not included' }),
    el('div', { text: `1 USD = ARS ${mask(state.rate.toLocaleString('en-US', { maximumFractionDigits: 0 }))}, ${{ ccl: 'CCL', mep: 'MEP' }[state.filters.fx]} rate` }),
    el('div', { text: 'Past amounts use the rate of their own day' })));
}

function allocation() {
  const box = el('div'), rows = state.holdings;
  const by = {
    Holding: () => rows.map((h) => ({ name: h.ticker || h.name, value: h.weight, note: `${h.name}: ${money(h.value)}`, onclick: () => openAsset(h.key) })),
    Sector: () => grouped((h) => h.sector), Type: () => grouped((h) => h.type),
  };
  function grouped(key) {
    const sums = {};
    rows.forEach((h) => { sums[key(h)] = (sums[key(h)] || 0) + h.value; });
    return Object.entries(sums).map(([name, v]) => ({ name, value: v / state.total, note: money(v) }));
  }
  const pick = el('div', { class: 'segments', role: 'group', 'aria-label': 'Group by' });
  const draw = (choice) => {
    const list = by[choice]();
    if (state.cash > 0.5) list.push({ name: 'Cash (IEB)', value: state.cash / state.total, note: money(state.cash), color: PUT_IN });
    list.sort((a, b) => b.value - a.value);
    box.replaceChildren(list.length ? bars(list, { format: (v) => percent(v) }) : el('p', { class: 'muted', text: 'Nothing held right now.' }));
    pick.replaceChildren(...Object.keys(by).map((k) => el('button', { text: k, 'aria-pressed': String(k === choice), onclick: () => draw(k) })));
  };
  draw('Holding');
  const top = rows[0];
  return card('Allocation', top && top.weight > 0.3 ? `${top.ticker || top.name} alone is ${percent(top.weight, 0)} of the portfolio, so the total mostly follows its price.` : 'Share of the total, today.',
    [el('div', { style: 'margin-bottom:10px' }, pick), box]);
}

function contribution() {
  const all = state.contributions;
  const label = (key) => named(key);
  return card('Where the result came from', `Profit or loss ${period()}, including holdings already sold. The largest on each side.`,
    all.length ? bars(biggest(all, 'profit').map((c) => ({ name: label(c.key), note: c.name, value: c.profit, onclick: state.assets[c.key] && (() => openAsset(c.key)) })), { format: (v) => signed(v), signed: true }) : el('p', { class: 'muted', text: 'Nothing in this period.' }),
    () => table([{ name: 'Security', get: (r) => label(r.key), show: (r) => (state.assets[r.key] ? security(r.key) : r.name), left: true }, { name: 'Status', get: (r) => (r.held ? 'Held' : 'Sold'), show: (r) => (state.assets[r.key] ? (r.held ? 'Held' : 'Sold') : ''), left: true },
      { name: 'Income less charges', get: (r) => r.income, show: (r) => (r.income ? signed(r.income, 2) : '–') }, { name: 'Total', get: (r) => r.profit, show: (r) => change(r.profit, signed(r.profit, 2)) }], all, { sort: 'Total', tall: true, brief: { title: (r) => label(r.key), sub: (r) => (state.assets[r.key] ? r.name : ''), value: 'Total', has: ['Security'] } }));
}

// ── Holdings ────────────────────────────────────────────────────────────────
const toBreakEven = (r) => r.average / r.price - 1;
const breakEvenNote = (r) => `now ${cents(r.us.price)}, ${toBreakEven(r) > 0 ? `${signedPercent(toBreakEven(r))} to go` : `${percent(r.price / r.average - 1)} above it`}`;

// Moves one holding's price and leaves everything else as it is today
let tried = null;
function whatIf(rows) {
  let r = rows.find((x) => x.key === tried) || rows[0], move = 0;
  const out = el('div', { class: 'tiles' }), unit = el('span'), now = () => (r.us ? r.us.price : r.price);
  const slider = el('input', { type: 'range', step: 0.5, 'aria-label': 'Change in price', oninput: () => { move = slider.value / 100; draw(); } });
  const typed = el('input', { type: 'number', min: 0, step: 'any', 'aria-label': 'Price to try', disabled: filters.hide, placeholder: mask(''), oninput: () => { if (typed.value !== '') { move = Math.max(typed.value / now(), 0) - 1; draw(true); } } });
  const go = (to) => () => { move = to(); draw(); };
  const draw = (typing) => {
    const total = r.value / r.weight, value = r.value * (1 + move), cent = (v) => Math.round(v * 100) / 100, gain = cent(value - r.cost), added = cent(value - r.value);
    slider.value = move * 100;
    slider.setAttribute('aria-valuetext', `${signedPercent(move)}, ${cents(now() * (1 + move))}`);
    if (!typing) typed.value = filters.hide ? '' : (now() * (1 + move)).toFixed(2);
    moved.replaceChildren(change(move, signedPercent(move)));
    out.replaceChildren(
      tile(`Your ${named(r.key)}`, money(value), added ? `${signed(added)} from today` : 'as it is today'),
      tile('Your result on it', signed(gain), `${signedPercent(gain / r.cost)} on ${money(r.cost)}`, gain),
      tile('Whole portfolio', money(total + added), added ? `${signed(added)}, ${signedPercent(added / total)}` : 'as it is today'),
      tile('Its weight', percent(value / (total + added)), added ? `${percent(r.weight)} today` : 'of the portfolio'));
  };
  const moved = el('strong', { class: 'moved' });
  const choose = (key) => {
    r = rows.find((x) => x.key === key); tried = key; move = 0;
    slider.min = -60; slider.max = Math.max(100, Math.ceil(toBreakEven(r) * 10) * 10 + 10);
    unit.textContent = r.us ? 'US share at $' : 'Price at $';
    draw();
  };
  const node = card('What if the price moves?', 'Everything else stays as it is today, including the exchange rate, and a CEDEAR is taken to follow its US share exactly. The result is before the cost of selling.', [
    el('div', { class: 'what-if' },
      rows.length > 1 && el('select', { 'aria-label': 'Holding', onchange: (e) => choose(e.target.value) }, rows.map((x) => el('option', { value: x.key, text: named(x.key), selected: x.key === r.key }))),
      el('label', {}, unit, typed), slider, moved,
      el('button', { class: 'quiet', text: 'Break-even', onclick: go(() => toBreakEven(r)) }), el('button', { class: 'quiet', text: 'Today', onclick: go(() => 0) })), out]);
  choose(r.key);
  return node;
}

function holdings() {
  if (part.holdings === 'All tickers') return allTickers();
  const rows = state.holdings;
  return [...filterRow(partPick()), myFigures(), card('Open holdings', `As of ${shortDate(state.as_of)}`, table([
    { name: 'Security', get: (r) => r.ticker || r.name, show: (r) => security(r.key, r.name), left: true },
    { name: 'Units', get: (r) => r.qty, show: (r) => units(r.qty) },
    { name: 'Avg. cost', get: (r) => r.average, show: (r) => cents(r.average) },
    { name: 'Price', get: (r) => r.price, show: (r) => cents(r.price) },
    { name: 'US break-even', get: (r) => r.us && toBreakEven(r), show: (r) => (r.us ? el('span', {}, cents(r.us.breakeven), el('span', { class: 'sub', text: breakEvenNote(r) })) : '–') },
    { name: '90 days', get: (r) => r.price / r.spark[0] - 1, show: (r) => sparkline(r.spark, r.price < r.spark[0] ? LOSS : GAIN) },
    { name: 'Last day', get: (r) => r.day_pct, show: (r) => el('span', {}, change(r.day_pct, signedPercent(r.day_pct, 2)), r.day_us != null && el('span', { class: 'sub', text: `US ${signedPercent(r.day_us, 2)}` })) },
    { name: 'Value', get: (r) => r.value, show: (r) => money(r.value) },
    { name: 'Weight', get: (r) => r.weight, show: (r) => percent(r.weight) },
    { name: 'Unrealised', get: (r) => r.unrealised, show: (r) => el('span', {}, change(r.unrealised, signed(r.unrealised)), el('span', { class: 'sub', text: signedPercent(r.unrealised_pct) })) },
    { name: 'Total result', get: (r) => r.total, show: (r) => change(r.total, signed(r.total)) },
  ], rows, { sort: 'Value', onrow: (r) => openAsset(r.key), brief: { title: (r) => r.ticker || r.name, sub: (r) => `${units(r.qty)} · ${r.name}`, value: 'Value',
    note: (r) => [change(r.day_pct, signedPercent(r.day_pct, 2)), ' last day'], has: ['Security', 'Units'] } }), null, [
    'Total result adds past sales and dividends of the same security.', '“US break-even” is the US share price at which you’d get back what you paid, purchase costs included, at today’s exchange rate and before the cost of selling.', 'Select one to see its chart and trades.']),
  el('div', { class: 'columns even' }, allocation(), nextReports()),
  rows.length > 0 && whatIf(rows)];
}

function broughtFromBalanz() {
  const rows = state.carried.filter((c) => c.moved >= state.performance.days[0]);
  return rows.length > 0 && card('Brought from Balanz', `Moved to IEB on ${shortDate(rows[0].moved)}. Buy prices are what you paid at Balanz, with commission, at the rate of each purchase day. Sales use the oldest units first.`, table([
    { name: 'Security', get: (r) => named(r.key), show: (r) => security(r.key), left: true },
    { name: 'Units moved', get: (r) => r.qty, show: (r) => units(r.qty) },
    { name: 'Bought', get: (r) => r.from, show: (r) => (r.from === r.to ? shortDate(r.from) : el('span', {}, shortDate(r.from), el('span', { class: 'sub', text: `to ${shortDate(r.to)}` }))) },
    { name: 'Buy price', get: (r) => r.average, show: (r) => cents(r.average) },
    { name: 'Price when moved', get: (r) => r.moved_price, show: (r) => cents(r.moved_price) },
    { name: 'Gain by then', get: (r) => r.gain, show: (r) => change(r.gain, signed(r.gain)) },
    { name: 'Result when sold', get: (r) => r.sales, show: (r) => change(r.sales, signed(r.sales)) },
    { name: 'Still held', get: (r) => r.held, show: (r) => (r.held > 0.001 ? units(r.held) : 'All sold') },
  ], rows, { sort: 'Security', descending: false, onrow: (r) => openAsset(r.key), brief: { title: (r) => named(r.key), sub: (r) => `${units(r.qty)} units, bought ${r.from === r.to ? shortDate(r.from) : `from ${shortDate(r.from)}`}`,
    value: 'Gain by then', note: () => 'gain by then', has: ['Security', 'Units moved', 'Bought'] } }));
}

// ── Performance ─────────────────────────────────────────────────────────────
function performance(later) {
  const p = state.performance, r = p.risk, out = [...filterRow(el('span', { class: 'when muted small', text: `Since ${shortDate(state.first_day)}` })), myFigures(), dailyResults(p)];
  const fall = el('div', { class: 'chart' }), row = (name, value, note) => el('div', { class: 'metric' }, el('span', { text: name }), el('strong', { text: value }), el('p', { text: note }));
  out.push(el('div', { class: 'columns even' }, r && card('Returns', null, [
    row('Return since you started', signedPercent(p.twr), 'Time-weighted (TWR): the measure used to compare with funds and indexes.'),
    row('The same, per year', p.annualised == null ? '–' : signedPercent(p.annualised), 'Shown once there’s a year of data.'),
    row('Yearly return on your money', signedPercent(p.xirr), 'XIRR: also reflects how much you had invested at each moment.'),
    row('Best day', `${signedPercent(r.best_day[0])}`, shortDate(r.best_day[1])),
    row('Worst day', `${signedPercent(r.worst_day[0])}`, shortDate(r.worst_day[1]))]),
  card('Falls from the peak', 'How far the portfolio was below its best point so far. Zero means a new high.', fall,
    () => table([{ name: 'Date', get: (x) => x.d, show: (x) => shortDate(x.d), left: true }, { name: 'Below peak', get: (x) => p.drawdown[x.i], show: (x) => percent(p.drawdown[x.i]) }], p.days.map((d, i) => ({ d, i })), { sort: 'Date', tall: true }))));
  later(() => lineChart(fall, { days: p.days, series: [{ name: 'Below peak', color: LOSS, values: p.drawdown, area: true }], zero: true, format: (v) => percent(v), tick: (v) => percent(v, 0), height: 220, label: 'Fall from the previous peak over time' }));
  if (r) {
    out.push(card('Risk', null, el('div', { class: 'metrics' },
      row('Sharpe ratio', ratio(r.sharpe), 'Return above a 4% risk-free rate, per unit of volatility.'),
      row('Sortino ratio', ratio(r.sortino), 'The same, counting only the bad swings.'),
      row('Typical bad day', percent(r.var95), 'One day in twenty was worse than this (95% value at risk).'),
      row('Recovery from the largest fall', r.recovered ? shortDate(r.recovered) : 'Not yet', `Now ${percent(r.drawdown_now)} from the peak.`),
      row('Correlation with the S&P 500', ratio(r.correlation), '1 moves together, 0 is unrelated.'))));
  } else out.push(el('p', { class: 'muted', text: 'Risk measures need at least a month of data.' }));
  return out;
}

const tint = (v, top) => `background:color-mix(in srgb, var(--${v < 0 ? 'loss' : 'gain'}) ${Math.round(8 + 52 * Math.min(1, Math.abs(v) / top))}%, var(--surface))`;
const MONTH_NAMES = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
const monthName = (ym) => `${MONTH_NAMES[+ym.slice(5) - 1]} ${ym.slice(0, 4)}`;

// A calendar of each day's gain or loss, and what caused the selected one
let chosenDay = null, dayRequest = 0;
function dailyResults(p) {
  const at = Object.fromEntries(p.days.map((d, i) => [d, i]));
  const active = (i) => p.gains[i] !== 0 || p.returns[i] !== 0;
  const months = [...new Set(p.days.map((d) => d.slice(0, 7)))];
  if (!(chosenDay in at)) chosenDay = null;
  let month = (chosenDay || p.days[p.days.length - 1]).slice(0, 7);
  const grid = el('div'), facts = el('div', { class: 'facts' }), cause = el('div');
  const pick = el('select', { 'aria-label': 'Month', onchange: (e) => { month = e.target.value; draw(); } }, [...months].reverse().map((m) => el('option', { value: m, text: monthName(m) })));
  const step = (n) => { month = months[months.indexOf(month) + n]; draw(); };
  const back = el('button', { class: 'quiet', text: '‹', 'aria-label': 'Previous month', onclick: () => step(-1) }), next = el('button', { class: 'quiet', text: '›', 'aria-label': 'Next month', onclick: () => step(1) });
  const short = (v) => `${v > 0 ? '+' : ''}${compact(Math.round(v))}`;

  function draw() {
    pick.value = month;
    back.disabled = month === months[0];
    next.disabled = month === months[months.length - 1];
    const [y, m] = month.split('-').map(Number), length = new Date(Date.UTC(y, m, 0)).getUTCDate();
    const weeks = [];
    for (let n = 1; n <= length; n++) {
      const weekday = new Date(Date.UTC(y, m - 1, n)).getUTCDay();
      if (weekday === 0 || weekday === 6) continue;
      if (!weeks.length || weekday === 1) weeks.push(Array(5).fill(null));
      weeks[weeks.length - 1][weekday - 1] = `${month}-${String(n).padStart(2, '0')}`;
    }
    const counted = weeks.flat().filter((d) => d in at && active(at[d])), sum = (list) => list.reduce((t, d) => t + p.gains[at[d]], 0);
    facts.replaceChildren(el('span', {}, 'Month ', el('strong', {}, change(sum(counted), signed(sum(counted))))),
      el('span', {}, 'Days up ', el('strong', { text: `${mask(counted.filter((d) => p.gains[at[d]] > 0).length)} of ${mask(counted.length)}` })));
    const cell = (d) => {
      if (!d) return el('td');
      const i = at[d], number = el('span', { class: 'date', text: +d.slice(8) });
      if (i == null || !active(i)) return el('td', {}, el('div', { class: 'day empty' }, number));
      return el('td', {}, el('button', { class: 'day', style: tint(p.returns[i], 0.04), 'aria-pressed': String(d === chosenDay), onclick: () => { chosenDay = d === chosenDay ? null : d; draw(); show(true); },
        'aria-label': `${shortDate(d)}: ${signed(p.gains[i], 2)}, ${signedPercent(p.returns[i], 2)}` },
      number, el('strong', { text: short(p.gains[i]) }), el('span', { class: 'pct', text: signedPercent(p.returns[i]) })));
    };
    grid.replaceChildren(el('table', { class: 'calendar' },
      el('thead', {}, el('tr', {}, ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Week'].map((n) => el('th', { scope: 'col', text: n })))),
      el('tbody', {}, weeks.map((week) => {
        const list = week.filter((d) => counted.includes(d)), total = sum(list);
        return el('tr', {}, week.map(cell), el('td', { class: 'week' }, list.length ? change(total, short(total)) : ''));
      }))));
  }

  async function show(tapped) {
    const mine = ++dayRequest, day = chosenDay, i = at[day];
    if (!day) { cause.replaceChildren(); return; }
    cause.classList.add('busy');
    try {
      const d = await api(`/api/day?${new URLSearchParams({ ...filters, day })}`);
      if (mine === dayRequest) cause.replaceChildren(whatMoved(day, p.gains[i], p.returns[i], d.movers));
    } catch (err) {
      if (mine === dayRequest) cause.replaceChildren(el('div', { class: 'notice', text: err.message }));
    } finally {
      if (mine === dayRequest) cause.classList.remove('busy');
    }
    if (tapped && mine === dayRequest) cause.scrollIntoView({ block: 'nearest', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  }
  draw();
  show();
  return el('div', { class: 'columns wide-left' },
    card('Daily results', 'Select a day to see what caused it.', [el('div', { class: 'chart-top' }, el('div', { class: 'month' }, back, pick, next), facts), grid], null,
      ['What you gained or lost each day, in dollars, not counting money you added or took out. Stronger colours are larger percentages.']),
    el('div', {}, cause, card('Monthly returns', 'Time-weighted, in dollars.', monthGrid(p.monthly))));
}

// Each year is a block of twelve months, the latest first, so that nothing is out of sight on a phone
function monthGrid(years) {
  const top = Math.max(0.05, ...Object.values(years).flatMap((y) => y.months).map((v) => Math.abs(v ?? 0)));
  return el('div', {}, Object.entries(years).reverse().flatMap(([year, y]) => [
    el('div', { class: 'year' }, el('strong', { text: year }), y.total != null && change(y.total, signedPercent(y.total))),
    el('ul', { class: 'months' }, y.months.map((v, i) => el('li', { class: v == null && 'none', style: v != null && tint(v, top) }, el('span', { text: MONTH_NAMES[i].slice(0, 3) }), el('strong', { text: v == null ? '' : signedPercent(v) }))))]));
}

// ── Activity ────────────────────────────────────────────────────────────────
function byMonth(groups) {
  const all = Object.values(groups).flat().map((e) => e.day.slice(0, 7)).sort();
  if (!all.length) return null;
  const labels = [];
  for (let [y, m] = all[0].split('-').map(Number); ; m === 12 ? (y++, m = 1) : m++) {
    labels.push(`${y}-${String(m).padStart(2, '0')}`);
    if (labels.at(-1) >= all.at(-1)) break;
  }
  const values = Object.fromEntries(Object.entries(groups).map(([name, entries]) => {
    const sums = Object.fromEntries(labels.map((l) => [l, 0]));
    entries.forEach((e) => { sums[e.day.slice(0, 7)] += e.usd; });
    return [name, labels.map((l) => sums[l])];
  }));
  return { labels, values };
}

// sum: the name of the total of every series; more: other figures to show beside it
function monthlyCard(later, title, note, groups, colors, format = money, { sum = 'Total', more = [] } = {}) {
  const data = byMonth(groups);
  if (!data) return card(title, note, el('p', { class: 'muted', text: 'Nothing in this period.' }));
  const series = Object.entries(data.values).map(([name, values], i) => ({ name, values, color: colors[i], shape: 'box' })).filter((s) => s.values.some((v) => v));
  const chart = el('div', { class: 'chart' });
  later(() => columnChart(chart, { ...data, series, format, tick: compact, label: title }));
  const total = (s) => s.values.reduce((t, v) => t + v, 0);
  const totals = legend([...series.map((s) => ({ ...s, total: format(total(s)) })), series.length > 1 && { name: sum, total: format(series.reduce((t, s) => t + total(s), 0)) }, ...more].filter(Boolean));
  return card(title, note, [totals, chart], () => table([{ name: 'Month', get: (r) => r.l, left: true }, ...series.map((s) => ({ name: s.name, get: (r) => s.values[r.i], show: (r) => format(s.values[r.i]) }))], data.labels.map((l, i) => ({ l, i })), { sort: 'Month' }));
}

const activity = (later) => [el('div', { class: 'filters' }, partPick()), ...filterRow(ranges()), ...{ Trading: trading, Money: moneyInAndOut, History: tradeHistory }[part.activity](later)];
const trading = () => [myFigures(), neverSold(), hindsight()];

function moneyInAndOut(later) {
  const out = [], income = (test) => state.income.filter((i) => test(i.label));
  const payers = {};
  income((l) => l === 'Dividend' || l === 'Coupon').forEach((i) => { if (i.asset) payers[i.asset] = (payers[i.asset] || 0) + i.usd; });
  const topPayer = Object.entries(payers).sort((a, b) => b[1] - a[1])[0];
  out.push(el('div', { class: 'columns even' },
    monthlyCard(later, 'Dividends and interest', 'Dividends as received, after the tax withheld abroad.', { Dividends: income((l) => l === 'Dividend' || l === 'Coupon'), 'Caución interest': income((l) => l.includes('nterest')) }, RECEIVED, cents, { more: topPayer ? [{ name: `Top payer: ${named(topPayer[0])}`, total: cents(topPayer[1]) }] : [] }),
    monthlyCard(later, 'Costs', `Commissions and taxes on trades, plus what your ${both() ? 'brokers charge' : 'broker charges'}.`, { Trading: state.trades.filter((t) => t.fee).map((t) => ({ day: t.day, usd: -t.fee })), 'Account and other': state.charges.map((c) => ({ day: c.day, usd: -c.usd })) }, PAID, cents)));
  out.push(brokerCosts());
  if (hasIEB() && state.filters.scope === 'all') {
    const brought = state.carried.filter((c) => c.moved >= state.performance.days[0]).reduce((t, c) => t + c.cost, 0);
    out.push(monthlyCard(later, 'Deposits and withdrawals', 'Money in and out of IEB. Holdings moved from another broker aren’t counted.', { Deposits: state.deposits.filter((d) => d.usd > 0), Withdrawals: state.deposits.filter((d) => d.usd < 0) }, MOVED, money, { sum: 'Net', more: brought ? [{ name: 'Also brought from Balanz, at cost', total: money(brought) }] : [] }));
  }
  return out;
}

function tradeHistory() {
  const s = state.stats, out = [];
  const facts = (...pairs) => el('div', { class: 'facts', style: 'margin-bottom:10px' }, pairs.map(([k, v]) => el('span', {}, `${k} `, el('strong', {}, v))));
  const count = (n, word) => `${mask(n)} ${word}${n === 1 ? '' : 's'}`;
  out.push(card('Closed trades', 'Each side in dollars at the rate of its own day. Costs are already deducted.', [s && facts(['Total cost', money(s.cost)], ['Total proceeds', money(s.proceeds)], ['Total result', change(s.realised, `${signed(s.realised)} (${signedPercent(s.realised / s.cost)})`)]), table([
    { name: 'Security', get: (r) => named(r.asset), show: (r) => security(r.asset), left: true },
    { name: 'Sold', get: (r) => r.sold, show: (r) => shortDate(r.sold) }, { name: 'Bought', get: (r) => r.bought, show: (r) => el('span', {}, shortDate(r.bought), r.bought_at.some((b) => b !== r.broker) && el('span', { class: 'sub', text: r.bought_at.length > 1 ? 'partly at Balanz' : 'at Balanz' })) },
    { name: 'Units', get: (r) => r.qty, show: (r) => units(r.qty) }, { name: 'Cost', get: (r) => r.cost, show: (r) => cents(r.cost) }, { name: 'Proceeds', get: (r) => r.proceeds, show: (r) => cents(r.proceeds) },
    { name: 'Result', get: (r) => r.pnl, show: (r) => el('span', {}, change(r.pnl, signed(r.pnl, 2)), el('span', { class: 'sub', text: signedPercent(r.pct) })) },
    { name: 'Broker', get: (r) => r.broker, show: (r) => (r.note ? `${r.broker} · ${r.note}` : r.broker), left: true },
  ], state.closed, { sort: 'Sold', tall: true, onrow: narrow.matches && ((r) => openAsset(r.asset)), brief: { title: (r) => named(r.asset), sub: (r) => `Sold ${shortDate(r.sold)} · ${units(r.qty)} units`, value: 'Result', has: ['Security', 'Sold', 'Units'] } })]));
  const side = (name) => state.trades.filter((t) => t.side === name);
  const amount = (rows, key) => rows.reduce((t, r) => t + r[key], 0);
  out.push(card('Purchases and sales', 'Prices per unit in dollars at the rate shown.', [state.trades.length > 0 && facts([count(side('Buy').length, 'purchase'), money(amount(side('Buy'), 'usd'))], [count(side('Sell').length, 'sale'), money(amount(side('Sell'), 'usd'))], ['Costs', cents(amount(state.trades, 'fee'))]), table([
    { name: 'Date', get: (r) => r.day, show: (r) => shortDate(r.day), left: true }, { name: 'Type', get: (r) => r.side, left: true },
    { name: 'Security', get: (r) => named(r.asset), show: (r) => security(r.asset), left: true }, { name: 'Units', get: (r) => r.qty, show: (r) => units(r.qty) },
    { name: 'Price', get: (r) => r.price, show: (r) => cents(r.price) }, { name: 'Amount', get: (r) => r.usd, show: (r) => cents(r.usd) }, { name: 'Costs', get: (r) => r.fee, show: (r) => cents(r.fee) },
    { name: 'ARS per USD', get: (r) => r.rate, show: (r) => mask(r.rate.toLocaleString('en-US', { maximumFractionDigits: 1 })) }, { name: 'Broker', get: (r) => r.broker, left: true },
  ], state.trades, { sort: 'Date', tall: true, onrow: narrow.matches && ((r) => openAsset(r.asset)), brief: { title: (r) => named(r.asset), sub: (r) => `${r.side} · ${shortDate(r.day)} · ${units(r.qty)} units`, value: 'Amount',
    note: (r) => `at ${cents(r.price)}`, has: ['Date', 'Type', 'Security', 'Units'] } })]), broughtFromBalanz());
  return out;
}

// What each broker charged. Always every trade at both, because a view leaves some of Balanz out
function brokerCosts() {
  const { brokers, saving } = state.broker_costs, title = 'What each broker charges';
  const shares = (b) => b.trades.Shares, traded = brokers.filter((b) => shares(b)?.rate != null);
  if (!brokers.some((b) => b.total)) return card(title, null, el('p', { class: 'muted', text: 'No costs in this period.' }));
  const kinds = [...new Set(brokers.flatMap((b) => Object.keys(b.trades)))].filter((k) => k !== 'Shares' && brokers.some((b) => b.trades[k]?.fees));
  const none = (text) => el('span', { class: 'muted', text });
  // Balanz's file has trades and cauciones only: a blank there isn't a zero
  const label = (name) => (b) => (name in b.other ? cents(b.other[name]) : b.broker === 'Balanz' && name !== 'Caución costs' ? none(name === 'Monthly fee' ? '–' : 'Not in its file') : none('–'));
  const first = (name) => name === 'Monthly fee';  // it depends on trading, so it goes with the fees on trades
  const labels = [...new Set(brokers.flatMap((b) => Object.keys(b.other)))].sort((a, b) => first(b) - first(a) || brokers.reduce((t, x) => t + (x.other[b] || 0) - (x.other[a] || 0), 0));
  const names = { 'Monthly fee': 'Fee for months with trades', 'Other account charge': 'Other account charges', 'Dividend fee': 'Fees on dividends', 'Caución costs': 'Fees on cauciones' };
  const rows = [
    ['Stock and CEDEAR trades', (b) => (shares(b) ? String(mask(shares(b).count)) : none('–'))],
    ['Amount traded', (b) => (shares(b) ? money(shares(b).traded) : none('–'))],
    ['Fees on those trades', (b) => (shares(b) ? cents(shares(b).fees) : none('–'))],
    ...kinds.map((k) => [k === 'Bond' ? 'Fees on bonds' : `Fees: ${k.toLowerCase()}`, (b) => (b.trades[k] ? cents(b.trades[k].fees) : none('–'))]),
    ...labels.map((l) => [names[l] || l, label(l)])];
  const line = (tag, name, cell) => el('tr', {}, el(tag, { class: 'left', text: name }), brokers.map((b) => el(tag, {}, cell(b))));
  const main = el('div', {}, el('h3', { text: 'Trading fee per $100 of stocks or CEDEARs', style: 'margin-bottom:8px' }),
      traded.length ? bars(traded.map((b) => ({ name: b.broker, value: shares(b).rate * 100, color: PAID[0], note: `${percent(shares(b).rate, 3)} of the amount` })), { format: cents }) : el('p', { class: 'muted', text: 'No trades in this period.' }),
      saving && el('p', { style: 'margin-top:12px' }, `Your ${saving.broker} trades would have cost ${money(saving.would)} at ${saving.at}’s rate. You paid ${money(saving.paid)}${saving.monthly ? ` plus ${money(saving.monthly)} in monthly fees` : ''}, so you ${saving.would < saving.paid + saving.monthly ? 'spent' : 'saved'} about `, el('strong', { text: money(Math.abs(saving.would - saving.paid - saving.monthly)) }), saving.would < saving.paid + saving.monthly ? ' more.' : '.'));
  const detail = el('div', { class: 'table side-by-side' }, el('table', {}, el('thead', {}, line('th', '', (b) => b.broker)),
    el('tbody', {}, rows.map(([name, cell]) => line('td', name, cell)), el('tr', {}, el('td', { class: 'left' }, el('strong', { text: 'Total' })), brokers.map((b) => el('td', {}, el('strong', { text: cents(b.total) })))))));
  return card(title, `${brokers.length > 1 ? 'Your two brokers compared: every trade and charge at each one' : 'Every trade and charge'} ${period()}, in dollars at each day’s rate.`,
    narrow.matches ? main : el('div', { class: 'columns', style: 'margin:0' }, main, detail), narrow.matches && (() => detail),
    [brokers.some((b) => b.broker === 'Balanz') && 'Balanz charges a commission on every trade.', brokers.some((b) => b.broker === 'IEB') && 'IEB charges no commission: each trade pays only market rights and VAT, and there’s a fixed fee in the months you trade.', 'Funds have no listed fee; theirs is normally taken out of the price.'].filter(Boolean));
}

// All the buying and selling in one number: what was made, against having sold nothing
function neverSold() {
  const n = state.never_sold;
  if (!n) return null;  // nothing was sold, which the next card says
  const gap = n.made - n.kept, unsure = n.unsure.length > 0 && `${n.unsure.map(named).join(', ')} ${n.unsure.length > 1 ? 'are' : 'is'} left out, because today’s price isn’t confirmed.`;
  return card('Did trading pay off?', `What your stocks and CEDEARs made ${period()}, against never having sold any. You’d still have what you held, and what the money you added bought.`, [
    el('p', { style: 'margin-bottom:12px' }, gap < 0 ? 'By never selling, you’d have made ' : 'By trading, you made ', el('strong', {}, change(gap, money(Math.abs(gap)))), ' more.'),
    bars([{ name: 'What you did', value: n.made }, { name: 'Never selling', value: n.kept }], { format: (v) => signed(v), signed: true })],
  () => el('div', {}, el('h3', { text: 'What you’d hold today', style: 'margin-bottom:4px' }), table([
    { name: 'Security', get: (r) => named(r.asset), show: (r) => security(r.asset), left: true },
    { name: 'Units', get: (r) => r.units, show: (r) => units(r.units) },
    { name: 'Cost', get: (r) => r.paid, show: (r) => money(r.paid) },
    { name: 'Worth now', get: (r) => r.worth, show: (r) => money(r.worth) },
    { name: 'Result', get: (r) => r.result, show: (r) => change(r.result, signed(r.result)) },
  ], n.holdings, { sort: 'Worth now', tall: true, onrow: narrow.matches && ((r) => openAsset(r.asset)), brief: { title: (r) => named(r.asset), sub: (r) => `${units(r.units)} units`, value: 'Worth now', note: (r) => change(r.result, signed(r.result)), has: ['Security', 'Units'] } })), [
    'If you bought something with the money of a sale, it isn’t in “Never selling”, because without the sale you couldn’t have bought it.',
    'Both sides include the cost of trading and leave dividends out.', unsure].filter(Boolean));
}

// Whether each sale was a good call, seen from today
function hindsight() {
  const known = state.hindsight.filter((r) => r.saved != null), day = shortDate(state.as_of);
  const title = 'Was selling a good call?';
  if (!state.hindsight.length) return card(title, null, el('p', { class: 'muted', text: 'No stocks or CEDEARs sold in this period.' }));
  const total = known.reduce((t, r) => t + r.saved, 0), good = known.filter((r) => r.saved > 0).length;
  const sums = {};
  known.forEach((r) => { sums[r.asset] = (sums[r.asset] || 0) + r.saved; });
  const ranked = Object.entries(sums).sort((a, b) => b[1] - a[1]);
  const verdict = (v) => (v == null ? el('span', { class: 'muted', text: 'Price not confirmed' }) : change(v, `${v < 0 ? 'Missed' : 'Saved'} ${cents(Math.abs(v))}`));
  return card(title, `What each sale brought in, against what the same units would be worth on ${day}. This isn’t extra profit, because the money from a sale can be earning elsewhere. Dividends paid since the sale aren’t counted.`, [
    el('div', { class: 'facts', style: 'margin-bottom:12px' },
      el('span', {}, 'Good calls so far ', el('strong', { text: `${mask(good)} of ${mask(known.length)}` })),
      el('span', {}, total < 0 ? 'Missed overall ' : 'Saved overall ', el('strong', {}, change(total, money(Math.abs(total)))))),
    bars(biggest(ranked, 1).map(([key, v]) => ({ name: named(key), value: v, note: `${state.assets[key].name}: ${v < 0 ? 'missed' : 'saved'} ${cents(Math.abs(v))} by selling`, onclick: () => openAsset(key) })), { format: (v) => signed(v), signed: true })],
  () => el('div', {}, el('h3', { text: 'Sale by sale', style: 'margin-bottom:4px' }), table([
      { name: 'Security', get: (r) => named(r.asset), show: (r) => security(r.asset), left: true },
      { name: 'Sold', get: (r) => r.sold, show: (r) => shortDate(r.sold) },
      { name: 'Units', get: (r) => r.qty, show: (r) => (Math.abs(r.units_now - r.qty) < 0.001 ? units(r.qty) : el('span', {}, units(r.qty), el('span', { class: 'sub', text: `${units(r.units_now)} after the split` }))) },
      { name: 'You received', get: (r) => r.proceeds, show: (r) => cents(r.proceeds) },
      { name: 'Worth now', get: (r) => r.worth, show: (r) => cents(r.worth) },
      { name: 'Since then', get: (r) => r.worth && r.worth / r.proceeds - 1, show: (r) => (r.worth == null ? '–' : signedPercent(r.worth / r.proceeds - 1)) },
      { name: 'By selling', get: (r) => r.saved, show: (r) => verdict(r.saved) },
    ], state.hindsight, { sort: 'By selling', tall: true, onrow: narrow.matches && ((r) => openAsset(r.asset)), brief: { title: (r) => named(r.asset), sub: (r) => `Sold ${shortDate(r.sold)} · ${units(r.qty)} units`, value: 'By selling',
      note: (r) => (r.worth == null ? '' : `price ${signedPercent(r.worth / r.proceeds - 1)} since`), has: ['Security', 'Sold', 'Units'] } })));
}

// ── Data ────────────────────────────────────────────────────────────────────
const filePicker = (text, busy) => el('input', { type: 'file', accept: '.pdf,.xlsx', multiple: true, onchange: (e) => { importFiles([...e.target.files], text, busy); e.target.value = ''; } });
function dropZone() {
  const text = el('strong', { text: touch.matches ? 'Choose your files' : 'Drop your files here, or click to choose' });
  return el('label', { class: 'drop' }, filePicker(text), text, el('span', { class: 'muted', text: 'IEB’s “Resumen de Cuenta” in PDF, the Balanz results export, or a workbook made by ieb-converter' }));
}

let adding = '';  // what was shared from another app, while it's imported
const messageList = () => [...(adding ? [{ text: adding }] : []), ...messages].map((m) => el('div', { class: 'notice', role: 'status', text: m.text }));

function welcome() {
  return [...messageList(), state.message && el('div', { class: 'notice', text: state.message }),
    el('div', { style: 'margin:12px 0 18px' }, el('h2', { text: 'Add your investments' }), el('p', { class: 'muted', text: 'Files stay on this device. Only ticker symbols are sent out, to look up prices.' })), dropZone(), state.files.length > 0 && fileList()];
}

const fileRows = (files) => el('ul', { class: 'list files' }, files.map((f) => el('li', {},
  el('div', {}, el('strong', { text: f.broker ? `${shortDate(f.from)} to ${shortDate(f.to)}` : f.name }), f.broker && el('div', { class: 'muted small', text: `${mask(f.rows)} movements · ${f.name}` })),
  el('button', { class: 'quiet', text: 'Remove', onclick: async () => {
    if (!confirm(`Remove ${f.broker ? `the ${f.broker} file ` : ''}${f.name} from the tracker? Your original file isn’t touched.`)) return;
    await act(() => api('/api/remove', { id: f.id }));
  } }))));
const fileList = () => card('Imported files', null, fileRows(state.files));

// A statement a month old is worth replacing. Balanz's file only shows its last movement, which can be old without anything missing
const lastDay = (broker) => state.files.filter((f) => f.broker === broker).map((f) => f.to).sort().at(-1);
const isOld = (broker) => broker === 'IEB' && Date.now() - Date.parse(lastDay(broker)) >= 32 * 864e5;
const EXPORT = { IEB: '“Resumen de Cuenta” in PDF', Balanz: 'results export in Excel' };
// Each broker on its own, so that it's clear which one needs a newer file
function brokerData(broker) {
  const last = lastDay(broker), files = state.files.filter((f) => f.broker === broker).sort((a, b) => (a.to < b.to ? 1 : a.to > b.to ? -1 : 0)), held = state.held[broker], days = -until(last);
  const node = card(broker, null, [
    el('p', { class: 'muted small', text: held ? `You hold ${mask(held)} investment${held === 1 ? '' : 's'} there. To add what came later, choose a new ${EXPORT[broker]} that starts on ${shortDate(last)} or earlier. What’s repeated is counted once.`
      : `It only needs updating if something happened at ${broker} after that day.` }),
    fileRows(files)]);
  const text = el('span', { text: 'Update' }), head = node.querySelector('.card-head');
  node.classList.add('broker');
  if (isOld(broker) || !held) head.querySelector('h2').append(el('span', { class: `tag ${held ? 'due' : ''}`, text: held ? 'Needs updating' : 'Nothing held' }));
  head.firstChild.append(el('p', { class: 'up-to' }, 'Up to ', el('strong', { text: shortDate(last) }), days > 0 && ', ', days > 0 && el('span', { class: 'ago', text: days === 1 ? 'yesterday' : `${days} days ago` })));
  head.append(el('label', { class: `quiet update ${held ? 'needed' : ''}` }, filePicker(text, 'Reading…'), text));
  return node;
}
function brokersData() {
  const brokers = [...new Set(state.files.map((f) => f.broker).filter(Boolean))].sort((a, b) => (state.held[b] > 0) - (state.held[a] > 0) || (a === 'IEB' ? -1 : 1)), others = state.files.filter((f) => !f.broker);
  return [...brokers.map(brokerData), others.length > 0 && card('Other files', 'Nothing in them could be used.', fileRows(others))];
}

// Coming back to the app counts as opening it, because a phone keeps it in the background for days
const privacy = () => card('Privacy', null, el('label', { class: 'switch' }, el('span', {}, el('strong', { text: 'Start with the numbers hidden' }),
  el('span', { class: 'muted small', text: 'Every time you open the app or come back to it, until you tap the eye on Overview.' })),
el('input', { type: 'checkbox', role: 'switch', checked: filters.private, onchange: (e) => { filters.private = e.target.checked; remember(); } })));
document.addEventListener('visibilitychange', () => {
  if (!document.hidden || !filters.private || filters.hide || !state) return;
  filters.hide = true;
  remember();
  $('detail').close();
  render();
});

// Long text that's rarely needed: one line, which opens on a tap. What's open stays open when the page is drawn again
const folds = {};
function fold(title, line, body, open = false) {
  const node = el('details', { class: 'card fold', open: folds[title] ?? open }, el('summary', { onclick: () => { folds[title] = !node.open; } }, el('div', {}, el('h2', { text: title }), el('p', {}, line))), body);
  return node;
}

function data() {
  const wrong = state.checks.filter((c) => !c.ok), all = mask(state.checks.length);
  return [...messageList(), ...brokersData(), dropZone(), touch.matches && privacy(),
    state.problems.length > 0 && card('Worth reviewing', null, el('ul', { class: 'list' }, state.problems.map((p) => el('li', { text: maskText(p) })))),
    fold('Checks', wrong.length ? el('span', { class: 'down', text: `✗ ${mask(wrong.length)} of ${all} didn’t pass` }) : [el('span', { class: 'up', text: '✓ ' }), `All ${all} passed. What’s here matches your brokers’ files.`], el('ul', { class: 'list' }, [...wrong, ...state.checks.filter((c) => c.ok)].map((c) => el('li', {},
      el('span', {}, el('strong', { class: c.ok ? 'up' : 'down', text: c.ok ? '✓ ' : '✗ ' }), c.name), el('span', { class: 'muted', text: maskText(c.detail) })))), wrong.length > 0),
    fold('How it’s calculated', state.prices_updated ? `Prices updated ${new Date(state.prices_updated).toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' })}` : 'Returns, exchange rates, sales and prices', el('ul', { class: 'list' }, [
      'Everything is in dollars. Each purchase, sale, dividend and cost is converted at the rate of the day it happened, and each day’s value at that day’s rate.',
      'Returns measure money while it’s invested. Cash waiting between a sale and the next purchase doesn’t count, so holding cash neither helps nor hurts the percentage.',
      state.brokers.includes('IEB') && 'Money put in is counted in dollars on the day you invested it, so it can differ a little from your deposits.',
      state.moved && `Holdings moved from Balanz to IEB count at IEB from the day you bought them at Balanz, at the price you paid. The move isn’t a sale.${state.all_moved ? ' “Closed at Balanz” has only what you both bought and sold there.' : ''}`,
      'Sales use the oldest purchase first (FIFO). Funds have no public quotes here, so they’re valued between the prices you paid and received. Bonds without a price history use today’s price too.',
      'The comparison with the S&P 500 puts your new money into the index on the days you invested it and never sells, with dividends reinvested. For a single ticker, the money leaves the index when you sold.',
      'Prices come from Yahoo Finance and data912, exchange rates from ArgentinaDatos.',
    ].filter(Boolean).map((t) => el('li', { text: t }))))];
}

async function act(work) {
  $('main').classList.add('busy');
  try { await work(); messages = messages.filter((m) => m.fresh); } catch (err) { messages = [{ text: err.message }]; go('data'); }
  adding = '';
  await load();
  messages = [];
}

const readFile = (file) => new Promise((resolve, reject) => {
  const reader = new FileReader();
  reader.onload = () => resolve({ name: file.name, data: reader.result.split(',')[1] || '' });
  reader.onerror = () => reject(reader.error);
  reader.readAsDataURL(file);
});

async function importFiles(files, text, busy = 'Reading files and looking up prices…') {
  if (!files.length) return;
  if (text) text.textContent = busy;
  await act(async () => {
    const answer = await api('/api/import', { files: await Promise.all(files.map(readFile)) });
    messages = answer.messages.map((m) => ({ text: m.text, fresh: true }));
    go('data');
  });
}

// ── Every ticker ever traded ────────────────────────────────────────────────
let search = '';
function allTickers() {
  const cards = el('div');
  const columns = [
    { name: 'Security', get: (r) => named(r.key), show: (r) => security(r.key), left: true },
    { name: 'Now', get: (r) => r.held, show: (r) => (r.held > 0.02 ? `${units(r.held)} held` : 'Sold') },
    { name: 'Trades', get: (r) => r.buys + r.sells, show: (r) => el('span', {}, String(mask(r.buys + r.sells)), el('span', { class: 'sub', text: `${mask(r.buys)} bought, ${mask(r.sells)} sold` })) },
    { name: 'Last trade', get: (r) => r.last, show: (r) => el('span', {}, shortDate(r.last), el('span', { class: 'sub', text: `first ${shortDate(r.first)}` })) },
    { name: 'Total bought', get: (r) => r.bought, show: (r) => money(r.bought) }, { name: 'Total sold', get: (r) => r.sold, show: (r) => money(r.sold) },
    { name: 'Result', get: (r) => r.result, show: (r) => change(r.result, signed(r.result, 2)) }];
  const versus = { name: 'Against S&P 500', get: (r) => r.ahead, show: (r) => (r.ahead == null ? '–' : change(r.ahead, signed(r.ahead, 2))) };
  const compared = state.tickers.filter((r) => r.ahead != null), ahead = compared.filter((r) => r.ahead > 0).length;
  const draw = () => {
    const wanted = search.trim().toLowerCase();
    const found = state.tickers.filter((r) => `${named(r.key)} ${state.assets[r.key].name}`.toLowerCase().includes(wanted));
    const funds = found.filter((r) => r.type === 'Fund'), rest = found.filter((r) => r.type !== 'Fund');
    const options = { sort: 'Last trade', first: 20, onrow: (r) => openAsset(r.key), brief: { title: (r) => named(r.key), sub: (r) => `${r.held > 0.02 ? `${units(r.held)} held` : 'Sold'} · last trade ${shortDate(r.last)}`, value: 'Result',
      note: () => 'result', has: ['Security', 'Now', 'Last trade'] } };
    cards.replaceChildren(...[
      rest.length > 0 && card('Stocks, CEDEARs and bonds', `Everything you’ve traded${both() ? ' at both brokers' : ''}, sold or not. Select one to see its chart and every purchase and sale. The result includes dividends and, if you still hold it, today’s value.`, [
        compared.length > 0 && el('p', { class: 'facts', style: 'margin:-2px 0 8px;display:block' }, el('strong', { text: `${mask(ahead)} of ${mask(compared.length)}` }), ' did better than the S&P 500 would have with the same dollars, bought and sold on the same days.'),
        table([...columns, versus], rest, options)].filter(Boolean)),
      funds.length > 0 && card('Funds', 'Mostly used to park cash.', table(columns, funds, options)),
      !found.length && el('p', { class: 'muted', text: 'No ticker matches.' })].filter(Boolean));
  };
  draw();
  return [el('div', { class: 'filters' }, partPick(), el('input', { type: 'search', class: 'search', placeholder: 'Find a ticker or company', 'aria-label': 'Find a ticker or company', value: search, oninput: (e) => { search = e.target.value; draw(); } }), rateMenu()), cards];
}

// ── One security ────────────────────────────────────────────────────────────
const SPANS = { '1M': 30, '3M': 91, '6M': 182, '1Y': 365, '5Y': 1826 };
const daysBefore = (iso, n) => new Date(Date.parse(iso) - n * 864e5).toISOString().slice(0, 10);

function priceChart(d, past) {
  const { days: all, price } = past, last = all[all.length - 1], first = d.summary?.first;
  const starts = { '1M': 0, '3M': 0, '6M': 0, YTD: `${last.slice(0, 4)}-01-01`, '1Y': 0, '5Y': 0, All: all[0] };
  for (const [name, n] of Object.entries(SPANS)) starts[name] = daysBefore(last, n);
  if (first) starts['My trades'] = daysBefore(first, 30);
  const offered = ['My trades', '1M', '3M', '6M', 'YTD', '1Y', '5Y', 'All'].filter((k) => k === 'All' || starts[k] > all[0]);
  const chart = el('div', { class: 'chart' }), facts = el('div', { class: 'facts' }), note = el('p', { class: 'muted small' }), indexes = Object.keys(past.indexes);
  const ticker = state.assets[d.key].ticker || d.name;
  const asked = el('div', { class: 'pick muted small', 'aria-live': 'polite' });
  let choice = offered[0], picked = null;  // picked: the day whose average cost is shown, or null for today's
  const key = el('div', { class: 'legend' }, indexes.length > 0 && el('span', {}, el('i', { class: 'line', style: `background:${MINE}` }), ticker), lineSwitches(indexes, 'compareTicker', () => draw(choice)),
    el('span', {}, el('b', { class: 'up', text: '▲' }), 'Purchase'), el('span', {}, el('b', { class: 'down', text: '▼' }), 'Sale'));
  const pick = el('div', { class: 'segments', role: 'group', 'aria-label': 'Period' });
  // Trades from before a split are drawn in today's units, like the line
  const unit = (day) => past.splits.reduce((f, [when, factor]) => (day < when ? f / factor : f), 1);

  const draw = (wanted) => {
    choice = wanted;
    pick.replaceChildren(...offered.map((k) => el('button', { text: k, 'aria-pressed': String(k === choice), onclick: () => draw(k) })));
    let shown = all.map((_, i) => i).filter((i) => all[i] >= starts[choice]);
    const every = shown.map((i) => price[i]);
    // An index starts at the ticker's price, so the gap shows which one did better. The Nasdaq 100 is younger than some companies
    const lines = indexes.filter((name) => filters.compareTicker.includes(name)).map((name) => ({ name, real: past.indexes[name], from: shown.find((i) => past.indexes[name][i] != null) })).filter((l) => l.from != null);
    const total = every[every.length - 1] / every[0] - 1, begins = all[shown[0]];
    // One point a week is plenty for decades, and keeps the time axis even
    const week = (i) => Math.floor((Date.parse(all[i]) / 864e5 + 3) / 7);
    if (shown.length > 1600) shown = shown.filter((i, n) => n === shown.length - 1 || week(i) !== week(shown[n + 1]));
    const days = shown.map((i) => all[i]), values = shown.map((i) => price[i]);
    if (picked && picked < days[0]) picked = null;
    const then = picked && d.averages.filter((a) => a.day <= picked).at(-1), average = picked ? then?.average : d.holding?.average;
    asked.replaceChildren(...(picked ? [el('span', {}, ...(average == null ? [`You held no ${ticker} at the end of ${shortDate(picked)}.`] : [`On ${shortDate(picked)} you held ${units(then.units)}, at an average cost of `, el('strong', { text: cents(average) }), '.'])),
      el('button', { class: 'quiet', text: 'Back to today', onclick: () => { picked = null; draw(choice); } })] : [`${touch.matches ? 'Tap' : 'Click'} the chart to see your average cost on that date.`]));
    const markers = d.operations.filter((t) => (t.side === 'Buy' || t.side === 'Sell') && t.day >= days[0]).map((t) => {
      const at = days.findIndex((x) => x >= t.day);
      return { index: at < 0 ? days.length - 1 : at, day: t.day, value: t.price * unit(t.day), kind: t.side, text: `${units(t.qty)} ${t.us ? 'CEDEARs ' : ''}at ${cents(t.price)}`,
        also: t.us && (t.us.then ? { value: `≈${cents(t.us.then)}`, label: 'US share when you traded' } : { value: cents(t.us.price), label: t.us.day === t.day ? 'US share, at that day’s close' : `US share, at the close of ${shortDate(t.us.day)}` }) };
    });
    facts.replaceChildren(...[['Change', change(total, signedPercent(total))], ...lines.map(({ name, real, from }) => {
      const theirs = real.at(-1) / real[from] - 1;
      return [all[from] > begins ? `${name} since ${all[from].slice(0, 4)}` : name, change(theirs, signedPercent(theirs))];
    }), ['High', cents(Math.max(...every))], ['Low', cents(Math.min(...every))],
      ['Your trades here', String(mask(markers.length))]].map(([k, v]) => el('span', {}, `${k} `, el('strong', {}, v))));
    note.textContent = [
      past.follows_us && days[0] < past.own_from ? `Before ${shortDate(past.own_from)} the line follows the US share price, converted to CEDEAR units.` : '',
      d.source === 'Your trades' ? 'There are no public quotes, so it’s drawn between the prices you paid and received.' : '',
      past.splits.length ? 'Prices and trades before a split are shown in today’s units.' : '',
      lines.length ? `The scale is ${ticker}’s price. Each index starts at the same point so you can compare them, but its label shows its real value. All lines are prices only, without dividends. Your own comparison with the S&P 500, at the top, uses the days you bought and sold, so the two can differ.` : '',
      past.complete ? '' : 'Older prices couldn’t be downloaded. Try again later.'].filter(Boolean).join(' ');
    lineChart(chart, { days, series: [{ name: lines.length ? ticker : 'Price', short: lines.length > 0 && ticker, color: MINE, values }, ...lines.map(({ name, real, from }) => ({ name, short: name, color: MARKET[name], width: 1.5,
      values: shown.map((i) => (real[i] == null ? null : (real[i] / real[from]) * price[from])), real: { values: shown.map((i) => real[i]), format: (v) => mask(v.toLocaleString('en-US', { maximumFractionDigits: 0 })) } }))], format: cents, tick: (v, end) => (end ? cents(v) : compact(v)), height: innerWidth < 700 ? 260 : 380, markers,
      reference: average != null && { name: picked ? 'Average cost then' : 'Your average cost', value: average },
      picked: picked ? Math.max(0, days.findIndex((x) => x >= picked)) : null,
      onpick: (i, close) => { picked = picked && Math.abs(days.findIndex((x) => x >= picked) - i) <= close ? null : days[i]; hideTip(); draw(choice); }, label: `${d.name} price with your purchases and sales` });
  };
  return { node: el('div', {}, el('div', { class: 'chart-top' }, el('div', { class: 'month' }, pick), facts), key, asked, chart, !narrow.matches && note), note,
    draw: () => draw(offered[0]) };
}

function operationsTable(d) {
  const word = { Buy: 'Purchase', Sell: 'Sale', Moved: 'Moved to IEB', Split: 'Split' };
  return table([
    { name: 'Date', get: (r) => r.day, show: (r) => shortDate(r.day), left: true },
    { name: 'Operation', get: (r) => word[r.side], show: (r) => (r.side === 'Split' ? `Split, ${units(r.factor)} for 1` : el('span', {}, r.side === 'Buy' ? el('b', { class: 'up', text: '▲ ' }) : r.side === 'Sell' ? el('b', { class: 'down', text: '▼ ' }) : '', word[r.side])), left: true },
    { name: 'Units', get: (r) => r.qty, show: (r) => (r.qty == null ? '' : units(r.qty)) },
    { name: 'Price', get: (r) => r.price, show: (r) => (r.price == null ? '' : cents(r.price)) },
    d.us && { name: 'US share', get: (r) => r.us?.then ?? r.us?.price, show: (r) => (r.us ? el('span', {}, r.us.then ? `≈${cents(r.us.then)}` : cents(r.us.price), (r.us.then || r.us.day !== r.day) && el('span', { class: 'sub', text: r.us.day === r.day ? `closed at ${cents(r.us.price)}` : `close of ${shortDate(r.us.day)}` })) : '') },
    { name: 'Amount', get: (r) => r.usd, show: (r) => (r.usd == null ? '' : cents(r.usd)) },
    { name: 'Costs', get: (r) => r.fee, show: (r) => (r.fee == null ? '' : cents(r.fee)) },
    { name: 'Result', get: (r) => r.pnl, show: (r) => (r.pnl == null ? '' : el('span', {}, change(r.pnl, signed(r.pnl, 2)), el('span', { class: 'sub', text: signedPercent(r.pct) }))) },
    { name: 'Held after', get: (r) => r.after, show: (r) => units(r.after) },
    { name: 'Broker', get: (r) => r.broker, left: true },
  ].filter(Boolean), [...d.operations].reverse(), { brief: { title: (r) => (r.side === 'Split' ? `Split, ${units(r.factor)} for 1` : [r.side === 'Buy' ? el('b', { class: 'up', text: '▲ ' }) : r.side === 'Sell' ? el('b', { class: 'down', text: '▼ ' }) : '', word[r.side]]),
    sub: (r) => [shortDate(r.day), r.qty != null && `${units(r.qty)} units`].filter(Boolean).join(' · '), value: 'Amount', note: (r) => (r.price == null ? '' : `at ${cents(r.price)}`), has: ['Date', 'Operation', 'Units'] } });
}

let opened = 0;
async function openAsset(key) {
  const mine = ++opened, box = $('detail'), query = new URLSearchParams({ key, fx: filters.fx }), asset = state.assets[key];
  const plot = el('div', { class: 'plot' }, el('p', { class: 'muted', text: 'Loading prices…' }));
  const head = el('div', { class: 'card-head' }, iconButton('back', 'Back', { class: 'tool back', onclick: () => box.close() }), el('div', {}, el('h1', { text: asset.name }), el('p', { text: [asset.ticker, asset.type].filter(Boolean).join(' · ') })),
    el('button', { class: 'quiet', text: 'Close', onclick: () => box.close() }));
  box.replaceChildren(head, plot);
  openBox(box);
  box.scrollTop = 0;
  try {
    const history = api(`/api/history?${query}`);
    history.catch(() => {});
    const d = await api(`/api/asset?${query}`);
    if (mine !== opened) return;
    const h = d.holding, s = d.summary, sales = d.operations.filter((t) => t.pnl != null), sold = sales.reduce((t, c) => t + c.pnl, 0);
    plot.before(figures(
      s && figure('Total result', signed(s.result), h ? 'sales, dividends and today’s value' : 'sales and dividends', s.result),
      h && figure('Value today', money(h.value), `${units(h.qty)} units, ${percent(h.weight)} of the portfolio`),
      h && figure('Unrealised', signed(h.unrealised), `${signedPercent(h.unrealised_pct)} on ${money(h.cost)}`, h.unrealised),
      h?.us && figure('US break-even', cents(h.us.breakeven), breakEvenNote(h)),
      s?.ahead != null && figure(`${s.ahead < 0 ? 'Behind' : 'Ahead of'} the S&P 500`, signed(s.ahead), `the same money there would have made ${signed(s.index)}`, s.ahead, [
        `What if each of these purchases had gone into the S&P 500 on the same day? It would have made ${signed(s.index)}, and this made ${signed(s.result)}.`,
        'The money leaves the index on the day you sold those units, because from then on it was in something else. On Overview, the comparison with your whole portfolio never sells.']),
      (sales.length > 0 || !narrow.matches) && figure('Result of sales', sales.length ? signed(sold) : '–', sales.length ? `${mask(sales.length)} ${sales.length === 1 ? 'sale' : 'sales'}` : 'none yet', sold),
      (d.income || !narrow.matches) && figure('Dividends', d.income ? cents(d.income) : '–'),
      d.report && until(d.report.day) >= 0 && figure('Next earnings', `${d.report.when === 'around' ? '~' : ''}${dayMonth(d.report.day)}`, [inDays(until(d.report.day)), REPORTED[d.report.when]].filter(Boolean).join(', '), null,
        d.report.when === 'around' && ['It’s an estimate from the day it reported last year.'])));
    plot.after(...[
      h && whatIf([h]),
      d.operations.length > 0 && card('Your purchases and sales', `${both() ? 'At both brokers, in' : 'In'} dollars at each day’s rate. Trades on the same day are added together. Results already include costs.${d.us ? ` “US share” is where it was when you traded, worked out from your CEDEAR price (≈), with that day’s close below; both adjusted for later splits. It last closed at ${cents(d.us.price)} on ${shortDate(d.us.day)}.` : ''}`, operationsTable(d)),
      h && d.lots.length > 1 && card('What you hold, by purchase', null, table([
        { name: 'Bought', get: (r) => r.day, show: (r) => shortDate(r.day), left: true }, { name: 'Units', get: (r) => r.qty, show: (r) => units(r.qty) },
        { name: 'Cost per unit', get: (r) => r.cost / r.qty, show: (r) => cents(r.cost / r.qty) }, { name: 'Cost', get: (r) => r.cost, show: (r) => cents(r.cost) },
        { name: 'Result', get: (r) => r.qty * h.price - r.cost, show: (r) => change(r.qty * h.price - r.cost, signed(r.qty * h.price - r.cost, 2)) }], d.lots, { sort: 'Bought', brief: { title: (r) => shortDate(r.day), sub: (r) => `${units(r.qty)} units at ${cents(r.cost / r.qty)}`,
          value: 'Result', note: (r) => `cost ${cents(r.cost)}`, has: ['Bought', 'Units', 'Cost per unit'] } }))].filter(Boolean));
    const past = await history;
    if (mine !== opened) return;
    const chart = past.days.length > 1 && priceChart(d, past);
    const source = `Per unit, in dollars at each day’s rate. Source: ${d.source === 'Your trades' ? 'your own trades' : d.source}.`, short = narrow.matches && chart;
    plot.replaceChildren(card('Price', !short && source, chart ? chart.node : el('p', { class: 'muted', text: 'No prices to draw.' }), null, short && [source, chart.note]));
    if (chart) chart.draw();
  } catch (err) {
    if (mine === opened) plot.replaceChildren(el('div', { class: 'notice', text: err.message }));
  }
}

$('preferences').onclick = openPreferences;
$('refresh').onclick = async () => {
  refreshing = true;
  working();
  await act(() => api('/api/refresh', {}));
  refreshing = false;
  working();
};
function hideOrShow() {
  filters.hide = !filters.hide;
  remember();
  render();
  $('hide').focus({ preventScroll: true });  // it's a new button by now
}
const beside = (step) => (state?.empty ? null : SCREENS[SCREENS.findIndex(([key, name]) => key === tab() && (!name || name === part[key])) + step]);
gestures($('main'), $('pull'), { has: (step) => !!beside(step), move: (step) => {
  const [key, name] = beside(step);
  if (name) part[key] = name;
  return key === tab() ? moved() : go(key);
},
  canPull: () => !!state?.files.length && !$('refresh').disabled, pull: () => $('refresh').click() });
narrow.addEventListener('change', () => { if (state) render(); });  // tables change shape
// Files can be dropped anywhere on the page
addEventListener('dragover', (e) => { e.preventDefault(); document.querySelector('.drop')?.classList.add('over'); });
addEventListener('dragleave', (e) => { if (!e.relatedTarget) document.querySelector('.drop')?.classList.remove('over'); });
addEventListener('drop', (e) => { e.preventDefault(); importFiles([...e.dataTransfer.files], document.querySelector('.drop strong')); });
if (touch.matches) history.scrollRestoration = 'manual';  // each section's place is kept here
if (history.state?.box) history.back();  // it was open when the page was loaded again
openWithLast();
const started = load();
if (globalThis.tracker) addShared();
async function addShared() {
  const files = await globalThis.tracker.shared().catch(() => []), names = files.map((f) => f.name).join(', ');
  if (!files.length) return;
  adding = `Adding ${names}…`;
  if (state) render();
  await started;
  if (state && !trouble) { await importFiles(files); return; }
  adding = `${names} is kept, and will be added the next time the tracker opens.`;  // Python couldn't start
  if (state) render(); else $('main').append(...messageList());
}
