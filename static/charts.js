// Small SVG chart kit: line charts with crosshair, columns, and HTML bars.
// Text always goes in through textContent, never as markup.

const NS = 'http://www.w3.org/2000/svg';

export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k === 'class') node.className = v;
    else if (k === 'text') node.textContent = v;
    else if (k === 'style') node.style.cssText = v;
    else if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? '' : v);
  }
  node.append(...children.flat().filter((c) => c != null && c !== false));
  return node;
}

function svg(tag, attrs = {}, text) {
  const node = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (text != null) node.textContent = text;
  return node;
}

export function niceTicks(low, high, count = 5) {
  if (low === high) { low -= 1; high += 1; }
  const rough = (high - low) / count;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= rough);
  const ticks = [];
  for (let t = Math.floor(low / step) * step; t < high + step * 0.999; t += step) ticks.push(Math.abs(t) < step / 1e6 ? 0 : t);
  return ticks;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
export const shortDate = (iso) => `${+iso.slice(8, 10)} ${MONTHS[+iso.slice(5, 7) - 1]} ${iso.slice(0, 4)}`;
export const monthLabel = (iso) => `${MONTHS[+iso.slice(5, 7) - 1]} ${iso.slice(2, 4)}`;

// ── Tooltip shared by every chart ───────────────────────────────────────────
const tip = el('div', { class: 'tooltip', role: 'status', hidden: true });
document.body.append(tip);

// chart: where it is on the screen, when it's a finger that asks
function showTip(x, y, title, rows, chart) {
  tip.replaceChildren(el('div', { class: 'tip-title', text: title }), ...rows.map((r) => el('div', { class: 'tip-row' },
    r.color ? el('span', { class: 'tip-key', style: `background:${r.color}` }) : null,
    el('strong', { text: r.value }), el('span', { text: r.label }))));
  // An open dialog covers the page, so the tooltip has to live inside it
  const dialog = document.querySelector('dialog[open]');
  (dialog || document.body).append(tip);
  tip.hidden = false;
  tip.style.left = '0px';  // near the right edge it would be measured squeezed
  const box = tip.getBoundingClientRect();
  let left = x + 16 + box.width > innerWidth - 8 ? x - box.width - 16 : x + 16, top = y - box.height / 2;
  if (chart) {  // above the chart, clear of the finger, or below when there's no room
    const under = (q) => document.querySelector(q)?.getBoundingClientRect().bottom || 0, roof = dialog ? 8 : Math.max(under('header'), under('.pinned')) + 6, floor = dialog ? innerHeight - 8 : document.querySelector('nav').getBoundingClientRect().top - 6;
    const above = chart.top - box.height - 2, below = chart.bottom + 2;
    left = x - box.width / 2;
    top = above < roof && below + box.height <= floor ? below : Math.max(roof, above);
  }
  tip.style.left = `${Math.max(8, Math.min(left, innerWidth - box.width - 8))}px`;
  tip.style.top = `${Math.max(8, Math.min(top, innerHeight - box.height - 8))}px`;
}
let shown = null;  // the chart it belongs to, and how to clear its marks
export const hideTip = () => { tip.hidden = true; shown?.clear(); shown = null; };
const showing = (root, clear) => { if (shown?.root !== root) hideTip(); shown = { root, clear }; };
addEventListener('scroll', hideTip, true);
addEventListener('pointerdown', (e) => { if (shown && !shown.root.contains(e.target)) hideTip(); }, true);

// A mouse shows the values as it moves over a chart. A finger does by tapping, holding or sliding sideways,
// so scrolling past shows nothing, and what it shows stays once it's lifted.
function explore(root, show, clear, onpick) {
  let finger = false, from = null, hold;
  const open = (e) => { showing(root, clear); show(e.clientX, e.clientY, finger); };
  const lift = () => { clearTimeout(hold); from = null; };
  root.addEventListener('pointerdown', (e) => {
    finger = e.pointerType === 'touch';
    if (!finger || !e.isPrimary) return;
    from = { x: e.clientX, y: e.clientY, sliding: false };
    hold = setTimeout(() => { from.sliding = true; open(e); }, 250);
  });
  root.addEventListener('pointermove', (e) => {
    finger = e.pointerType === 'touch';
    if (!finger) { open(e); return; }
    if (!from || !e.isPrimary) return;
    if (!from.sliding) {
      const across = Math.abs(e.clientX - from.x), along = Math.abs(e.clientY - from.y);
      if (Math.max(across, along) < 8) return;
      clearTimeout(hold);
      if (along > across) { from = null; return; }
      from.sliding = true;
    }
    open(e);
  });
  root.addEventListener('touchmove', (e) => { if (from?.sliding && e.cancelable) e.preventDefault(); }, { passive: false });  // the page stays still meanwhile
  root.addEventListener('pointerup', lift);
  root.addEventListener('pointercancel', lift);
  root.addEventListener('pointerleave', (e) => { if (e.pointerType !== 'touch') hideTip(); });
  root.addEventListener('click', (e) => { if (finger && !onpick) open(e); });
}

// An item can carry its total; one without a colour is just a figure
export function legend(items) {
  return el('div', { class: 'legend' }, items.map((s) => el('span', {},
    s.color && el('i', { class: s.shape || (s.dash ? 'dash' : 'line'), style: s.dash ? `border-color:${s.color}` : `background:${s.color}` }), s.name, s.total != null && el('strong', { text: s.total }))));
}

// The space between two lines as two shapes, split where they cross
function bands(upper, lower, x, y) {
  const out = { above: '', below: '' };
  let run = [], side = 0;
  const close = () => {
    if (run.length > 1 && side) {
      const there = run.map(([at, a]) => `${at.toFixed(1)},${a.toFixed(1)}`), back = run.map(([at, , b]) => `${at.toFixed(1)},${b.toFixed(1)}`).reverse();
      out[side > 0 ? 'above' : 'below'] += `M${there.concat(back).join('L')}Z`;
    }
    run = [];
  };
  upper.forEach((v, i) => {
    const gap = v - lower[i], now = Math.sign(gap);
    if (now && side && now !== side) {
      const before = upper[i - 1] - lower[i - 1], part = before / (before - gap);
      const at = y(upper[i - 1] + (v - upper[i - 1]) * part), cross = [x(i - 1 + part), at, at];
      run.push(cross);
      close();
      run.push(cross);
    }
    if (now) side = now;
    run.push([x(i), y(v), y(lower[i])]);
  });
  close();
  return out;
}

// ── Line chart ──────────────────────────────────────────────────────────────
// series: [{name, short, color, values, area, dash, width, real: {values, format}, end: {text, color, alone}, base}], the most important first;
// end: what to add beside its last value, or to write alone; base: the line the others are measured from, without a value at its end;
// real: what to write for a line that's drawn rescaled; markers: [{index, day, value, kind, text, also: {value, label}}]
// onpick(index, close) is called on a click, close being how many points away still count as the same spot
// gap: {above, below: {name, color}, format} fills between the first two series
export function lineChart(host, { days, series, format, tick, height = 280, zero = false, reference, markers = [], gap, label, picked, onpick }) {
  const written = (s, i, otherwise) => (s.real ? s.real.format(s.real.values[i]) : otherwise(s.values[i]));
  const draw = () => {
    const width = host.clientWidth;
    if (!width) return;
    const small = width < 520;
    const m = { top: 14, right: small ? 12 : series.some((s) => s.short || s.end) ? 122 : 64, bottom: 26, left: 52 };
    const w = width - m.left - m.right, h = height - m.top - m.bottom;
    const all = series.flatMap((s) => s.values).concat(markers.map((k) => k.value), zero ? [0] : [], reference ? [reference.value] : [])
      .filter((v) => v != null);
    const ticks = niceTicks(Math.min(...all), Math.max(...all), small ? 4 : 5);
    const low = ticks[0], high = ticks[ticks.length - 1];
    const x = (i) => m.left + (days.length > 1 ? (i / (days.length - 1)) * w : w / 2);
    const y = (v) => m.top + h - ((v - low) / (high - low)) * h;
    const root = svg('svg', { width, height, viewBox: `0 0 ${width} ${height}`, role: 'img', tabindex: 0, 'aria-label': label });

    for (const t of ticks) {
      root.append(svg('line', { x1: m.left, x2: m.left + w, y1: y(t), y2: y(t), class: t === 0 && low < 0 ? 'axis' : 'grid' }));
      root.append(svg('text', { x: m.left - 8, y: y(t) + 4, 'text-anchor': 'end', class: 'tick' }, tick(t)));
    }
    // One label per month, or per year on long charts (or every few), at its first day
    const long = days.length > 1 && Date.parse(days[days.length - 1]) - Date.parse(days[0]) > 4 * 365 * 864e5;
    const period = (d) => d.slice(0, long ? 4 : 7);
    const firsts = days.map((d, i) => [d, i]).filter(([d, i]) => i > 0 && period(d) !== period(days[i - 1]));
    const marks = firsts.length > 1 ? firsts : days.map((d, i) => [d, i]).filter((_, i) => i % 5 === 0);
    const every = Math.ceil(marks.length / Math.max(2, Math.floor(w / 72)));
    marks.forEach(([d, i], n) => {
      if (n % every || x(i) > m.left + w - 14) return;
      root.append(svg('text', { x: x(i), y: height - 6, 'text-anchor': 'middle', class: 'tick' },
        long ? d.slice(0, 4) : firsts.length > 1 ? monthLabel(d) : `${+d.slice(8)} ${MONTHS[+d.slice(5, 7) - 1]}`));
    });

    if (gap) {
      const shapes = bands(series[0].values, series[1].values, x, y);
      for (const k of ['above', 'below']) if (shapes[k]) root.append(svg('path', { d: shapes[k], fill: gap[k].color, 'fill-opacity': 0.2 }));
    }
    for (const s of [...series].reverse()) {  // the first one ends up on top
      const points = s.values.map((v, i) => (v == null ? null : `${x(i).toFixed(1)},${y(v).toFixed(1)}`));
      const path = points.map((p, i) => (p ? `${i && points[i - 1] ? 'L' : 'M'}${p}` : '')).join('');
      if (s.area) {
        const base = y(Math.max(low, Math.min(0, high)));
        root.append(svg('path', { d: `${path}L${x(days.length - 1)},${base}L${x(0)},${base}Z`, fill: s.color, 'fill-opacity': 0.15 }));
      }
      root.append(svg('path', { d: path, fill: 'none', stroke: s.color, 'stroke-width': s.width || 2, 'stroke-linejoin': 'round', ...(s.dash ? { 'stroke-dasharray': '6 4' } : { 'stroke-linecap': 'round' }) }));
    }
    if (reference) {
      root.append(svg('line', { x1: m.left, x2: m.left + w, y1: y(reference.value), y2: y(reference.value), class: 'reference' }));
    }
    if (picked != null) root.append(svg('line', { x1: x(picked), x2: x(picked), y1: m.top, y2: m.top + h, class: 'picked' }));
    // Values at the line ends, only where they don't collide
    if (!small) {
      const taken = [];
      for (const s of series) {
        const v = s.values[s.values.length - 1];
        if (v == null || s.base) continue;
        const at = y(v);
        root.append(svg('circle', { cx: x(days.length - 1), cy: at, r: 4, fill: s.color, class: 'ring' }));
        if (taken.every((t) => Math.abs(t - at) > 15)) {
          const text = svg('text', { x: m.left + w + 9, y: at + 4, class: 'end-label' }, s.end?.alone ? '' : `${s.short ? `${s.short} ` : ''}${written(s, days.length - 1, (n) => tick(n, true))}`);
          if (s.end) text.append(svg('tspan', { dx: s.end.alone ? 0 : 6, fill: s.end.color }, s.end.text));
          root.append(text);
          taken.push(at);
        }
      }
    }
    for (const k of markers) {
      const cx = x(k.index), cy = y(k.value), up = k.kind === 'Buy';
      root.append(svg('path', { d: up ? `M${cx},${cy - 6}l6,11h-12Z` : `M${cx},${cy + 6}l6,-11h-12Z`, class: `marker ${up ? 'buy' : 'sell'}` }));
    }

    if (reference) root.append(svg('text', { x: m.left + 6, y: y(reference.value) - 6, class: 'reference-label' }, `${reference.name} ${format(reference.value)}`));
    const cursor = svg('g', { visibility: 'hidden' });
    const hair = svg('line', { y1: m.top, y2: m.top + h, class: 'crosshair' });
    const dots = series.map((s) => svg('circle', { r: 4, fill: s.color, class: 'ring' }));
    cursor.append(hair, ...dots);
    root.append(cursor);
    let current = days.length - 1;
    const close = Math.max(0, Math.round(4 / (w / days.length)));
    const select = (i, clientX, clientY, finger) => {
      current = Math.max(0, Math.min(days.length - 1, i));
      cursor.setAttribute('visibility', 'visible');
      hair.setAttribute('x1', x(current)); hair.setAttribute('x2', x(current));
      series.forEach((s, n) => {
        const v = s.values[current];
        dots[n].setAttribute('visibility', v == null ? 'hidden' : 'inherit');
        if (v != null) { dots[n].setAttribute('cx', x(current)); dots[n].setAttribute('cy', y(v)); }
      });
      const box = root.getBoundingClientRect();
      const near = markers.filter((k) => Math.abs(k.index - current) <= close);
      const apart = gap && series[0].values[current] - series[1].values[current], kind = gap && gap[apart < 0 ? 'below' : 'above'];
      showTip(finger ? box.left + x(current) : clientX ?? box.left + x(current), clientY ?? box.top + height / 2, shortDate(days[current]), [
        ...series.map((s) => ({ color: s.color, value: s.values[current] == null ? '–' : written(s, current, format), label: s.name })),
        ...(gap ? [{ color: kind.color, value: gap.format(apart, current), label: kind.name }] : []),
        ...near.flatMap((k) => [{ value: k.kind, label: `${k.text}${k.day === days[current] ? '' : `, on ${shortDate(k.day)}`}` }, ...(k.also ? [k.also] : [])])], finger && box);
    };
    const clear = () => cursor.setAttribute('visibility', 'hidden');
    const at = (clientX) => Math.round(((clientX - root.getBoundingClientRect().left - m.left) / w) * (days.length - 1));
    explore(root, (clientX, ...rest) => select(at(clientX), clientX, ...rest), clear, onpick);
    root.addEventListener('blur', () => { if (shown?.root === root) hideTip(); });
    root.addEventListener('keydown', (e) => {
      const move = { ArrowLeft: -1, ArrowRight: 1, PageUp: -21, PageDown: 21 }[e.key];
      if (move) { e.preventDefault(); showing(root, clear); select(current + move); }
      if (onpick && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); onpick(current, close); }
    });
    if (onpick) {
      root.style.cursor = 'pointer';
      root.addEventListener('click', (e) => onpick(Math.max(0, Math.min(days.length - 1, at(e.clientX))), close));
    }
    host.replaceChildren(root);
  };
  draw();
  observe(host, draw);
}

// ── Columns by month, up and down from zero ─────────────────────────────────
// series: [{name, color, values}] drawn stacked, positives up and negatives down
export function columnChart(host, { labels, series, format, tick, height = 220, label }) {
  const draw = () => {
    const width = host.clientWidth;
    if (!width) return;
    const ups = labels.map((_, i) => series.reduce((t, s) => t + Math.max(s.values[i], 0), 0));
    const downs = labels.map((_, i) => series.reduce((t, s) => t + Math.min(s.values[i], 0), 0));
    const ticks = niceTicks(Math.min(0, ...downs), Math.max(0, ...ups), 4);
    const m = { top: 12, right: 8, bottom: 26, left: Math.max(52, 10 + 7 * Math.max(...ticks.map((t) => tick(t).length))) };  // room for the longest amount
    const w = width - m.left - m.right, h = height - m.top - m.bottom;
    const low = ticks[0], high = ticks[ticks.length - 1];
    const y = (v) => m.top + h - ((v - low) / (high - low)) * h;
    const slot = w / labels.length, bar = Math.min(24, Math.max(3, slot * 0.62));
    const root = svg('svg', { width, height, viewBox: `0 0 ${width} ${height}`, role: 'group', 'aria-label': label });
    for (const t of ticks) {
      root.append(svg('line', { x1: m.left, x2: m.left + w, y1: y(t), y2: y(t), class: t === 0 ? 'axis' : 'grid' }));
      root.append(svg('text', { x: m.left - 8, y: y(t) + 4, 'text-anchor': 'end', class: 'tick' }, tick(t)));
    }
    const groups = [], opens = [], every = Math.ceil(labels.length / Math.max(2, Math.floor(w / 52))), edge = width - 21;  // half a label from the side
    labels.forEach((name, i) => {
      const cx = m.left + slot * (i + 0.5);
      if (i % every === 0) root.append(svg('text', { x: Math.min(cx, edge), y: height - 6, 'text-anchor': 'middle', class: 'tick' }, monthLabel(`${name}-01`)));
      const rows = series.map((s) => ({ color: s.color, value: format(s.values[i]), label: s.name }));
      const group = svg('g', { class: 'column', tabindex: 0, role: 'img', 'aria-label': `${monthLabel(`${name}-01`)}: ${rows.map((r) => `${r.label} ${r.value}`).join(', ')}` });
      let above = 0, below = 0;
      series.forEach((s, n) => {
        const v = s.values[i];
        if (!v) return;
        const from = v > 0 ? above : below, to = from + v;
        if (v > 0) above = to; else below = to;
        const last = !series.slice(n + 1).some((other) => Math.sign(other.values[i]) === Math.sign(v));
        const a = y(from) + (from ? (v > 0 ? -2 : 2) : 0), b = y(to);
        if (Math.abs(a - b) < 0.5) return;
        group.append(svg('path', { d: column(cx - bar / 2, a, b, bar, last ? 4 : 0), fill: s.color }));
      });
      group.append(svg('rect', { x: m.left + slot * i, y: m.top, width: slot, height: h, fill: 'transparent' }));
      const open = (clientX, clientY, finger) => {
        const box = root.getBoundingClientRect();
        groups.forEach((g) => g.classList.toggle('on', g === group));
        showTip(finger ? box.left + cx : clientX ?? box.left + cx, clientY ?? box.top + h / 2, monthLabel(`${name}-01`), rows, finger && box);
      };
      group.addEventListener('focus', () => { if (group.matches(':focus-visible')) { showing(root, clear); open(); } });  // from the keyboard
      group.addEventListener('blur', () => { if (shown?.root === root) hideTip(); });
      root.append(group);
      groups.push(group); opens.push(open);
    });
    const clear = () => groups.forEach((g) => g.classList.remove('on'));
    explore(root, (clientX, ...rest) => {
      const i = Math.floor((clientX - root.getBoundingClientRect().left - m.left) / slot);
      opens[Math.max(0, Math.min(labels.length - 1, i))](clientX, ...rest);
    }, clear);
    host.replaceChildren(root);
  };
  draw();
  observe(host, draw);
}

// A column with its data end rounded and its base square
function column(x, base, end, width, radius) {
  const r = Math.min(radius, width / 2, Math.abs(end - base)), s = end < base ? 1 : -1;
  return `M${x},${base}V${end + s * r}Q${x},${end} ${x + r},${end}H${x + width - r}Q${x + width},${end} ${x + width},${end + s * r}V${base}Z`;
}

export function sparkline(values, color) {
  const low = Math.min(...values), high = Math.max(...values), w = 84, h = 24;
  const d = values.map((v, i) => `${i ? 'L' : 'M'}${((i / (values.length - 1 || 1)) * w).toFixed(1)},${(h - 2 - ((v - low) / (high - low || 1)) * (h - 4)).toFixed(1)}`).join('');
  const root = svg('svg', { width: w, height: h, 'aria-hidden': 'true' });
  root.append(svg('path', { d, fill: 'none', stroke: color, 'stroke-width': 1.5, 'stroke-linejoin': 'round' }));
  return root;
}

// ── Ranked horizontal bars (plain HTML) ─────────────────────────────────────
// rows: [{name, note, value, color, onclick}]; signed bars grow both ways from zero
export function bars(rows, { format, signed = false, max }) {
  const top = max ?? Math.max(...rows.map((r) => Math.abs(r.value)), 1e-9);
  const deepest = signed ? Math.max(0, ...rows.map((r) => -r.value)) : 0;
  const highest = signed ? Math.max(0, ...rows.map((r) => r.value)) : top;
  const zero = (deepest / (deepest + highest || 1)) * 100;
  return el('div', { class: 'bars' }, rows.map((r) => {
    const size = (Math.abs(r.value) / (deepest + highest || 1)) * 100;
    const bar = el('span', { class: `bar ${signed ? (r.value < 0 ? 'loss' : 'gain') : ''}`,
      style: `${r.value < 0 ? `right:${100 - zero}%` : `left:${zero}%`};width:${size}%${r.color ? `;background:${r.color}` : ''}` });
    return el(r.onclick ? 'button' : 'div', { class: 'bar-row', onclick: r.onclick, title: r.note },
      el('span', { class: 'bar-name', text: r.name }), el('span', { class: 'bar-track' }, bar),
      el('span', { class: 'bar-value', text: format(r.value) }));
  }));
}

const observer = new ResizeObserver((entries) => {
  for (const e of entries) {
    const known = drawn.get(e.target);
    if (known && Math.abs(known.width - e.contentRect.width) > 1) { known.width = e.contentRect.width; hideTip(); known.draw(); }
  }
});
const drawn = new WeakMap();
function observe(host, draw) {
  drawn.set(host, { draw, width: host.clientWidth });
  observer.observe(host);
}
