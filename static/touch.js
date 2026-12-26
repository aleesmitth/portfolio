// What a finger does to the page as a whole: sideways changes section, and down from the top
// updates the prices. Charts have gestures of their own (charts.js).
const still = matchMedia('(prefers-reduced-motion: reduce)');
const PULL = 58;  // how far down the mark has to come

// Charts, fields and whatever scrolls sideways need that same movement for themselves
function taken(target, main) {
  if (target.closest('.chart, input, select')) return true;
  for (let node = target; node && node !== main; node = node.parentElement) {
    if (node.scrollWidth > node.clientWidth + 1 && /auto|scroll/.test(getComputedStyle(node).overflowX)) return true;
  }
  return false;
}

// has(step) says whether there's a section that way, and move(step) goes there
export function gestures(main, mark, { has, move, canPull, pull }) {
  let from = null, way = '', by = 0, busy = false, trail = [];

  const slide = (a, b, duration, easing) => {
    const [x, seen] = [0, 1].map((i) => [a[i], b[i]]);
    return main.animate({ transform: x.map((v) => `translateX(${v}px)`), opacity: seen }, { duration: still.matches ? 0 : duration, easing, fill: 'both' });
  };
  const follow = () => {
    if (way === 'across') main.style.transform = `translateX(${has(by < 0 ? 1 : -1) ? by : by / 5}px)`;
    if (way !== 'down') return;
    const down = Math.min(Math.max(by, 0) * 0.45, PULL + 14);
    mark.className = down >= PULL ? 'held ready' : 'held';
    mark.style.transform = `translate(-50%, ${down}px) rotate(${down * 4}deg)`;
  };

  async function finish(time, cancelled) {
    if (!from) return;
    const ready = mark.classList.contains('ready');
    from = null;
    if (way === 'down') {
      mark.className = '';
      mark.style.transform = '';
      if (ready && !cancelled) pull();
    }
    if (way !== 'across') return;
    // Far enough, or a quick flick: what counts is the speed when it's let go
    const end = trail.at(-1), late = trail.find((p) => time - p.time < 120) || end, start = late === end ? trail.at(-2) : late;
    const total = end.x - trail[0].x, step = total < 0 ? 1 : -1, speed = -step * (end.x - start.x) / Math.max(time - start.time, 1);
    const goes = !cancelled && has(step) && (Math.abs(total) > innerWidth * 0.33 || (speed > 0.3 && Math.abs(total) > 30));
    const at = new DOMMatrix(getComputedStyle(main).transform).m41, steps = [];
    busy = true;
    try {
      main.style.transform = '';
      if (goes) {
        steps.push(slide([at, 1], [-step * innerWidth * 0.6, 0], 110, 'ease-in'));
        await steps[0].finished;
        await Promise.race([move(step), new Promise((done) => setTimeout(done, 400))]);
        steps.push(slide([step * innerWidth * 0.3, 0], [0, 1], 170, 'ease-out'));
      } else steps.push(slide([at, 1], [0, 1], 160, 'ease-out'));
      await steps.at(-1).finished;
    } finally {
      steps.forEach((s) => s.cancel());
      busy = false;
    }
  }

  main.addEventListener('touchstart', (e) => {
    if (e.touches.length > 1) { finish(e.timeStamp, true); return; }
    if (busy || taken(e.target, main)) return;
    from = { x: e.touches[0].clientX, y: e.touches[0].clientY };
    way = '';
    by = 0;
    trail = [{ x: from.x, time: e.timeStamp }];
    // On what was touched, because it stops telling the page if it's drawn again meanwhile
    const over = new AbortController();
    for (const type of ['touchend', 'touchcancel']) {
      e.target.addEventListener(type, (end) => { over.abort(); finish(end.timeStamp, type === 'touchcancel'); }, { signal: over.signal });
    }
  }, { passive: true });

  main.addEventListener('touchmove', (e) => {
    if (!from) return;
    const { clientX: x, clientY: y } = e.touches[0], time = e.timeStamp, across = x - from.x, down = y - from.y;
    if (!way) {
      if (Math.max(Math.abs(across), Math.abs(down)) < 10) return;
      way = Math.abs(across) > Math.abs(down) * 1.3 ? 'across' : down > 0 && scrollY <= 0 && canPull() ? 'down' : '';
      if (!way) { from = null; return; }
      from = { x, y };  // it starts moving from here, without a jump
    }
    if (e.cancelable) e.preventDefault();
    trail.push({ x, time });
    by = way === 'across' ? x - from.x : y - from.y;
    follow();
  }, { passive: false });
}
