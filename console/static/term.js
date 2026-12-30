/* 브라우저 터미널. 화면 아래에 붙고, 다른 화면으로 옮겨도 이어진다.
   SSH 연결은 서버가 붙들고 있다(term.py). 여기서는 이 탭이 열어 둔 것만 기억했다가 다시 붙는다. */
(() => {
  const box = document.getElementById('term');
  if (!box) return;
  const $ = s => box.querySelector(s);
  const small = matchMedia('(max-width:900px)');
  const KEY = 'term';
  let m = { open: false, max: false, h: 320, h4: 0, n: 1, p: [], tabs: [], on: '' };   // n: 나눈 칸 수, p: 칸마다 놓인 터미널
  try { m = { ...m, ...JSON.parse(sessionStorage.getItem(KEY) || '{}') }; } catch (e) {}
  const keep = () => { try { sessionStorage.setItem(KEY, JSON.stringify(m)); } catch (e) {} };
  const page = document.body.classList.contains('termpage');   // 터미널만 있는 탭인가
  const live = new Map();                 // 터미널 id -> { x, fit, el, at, dead, quiet }
  const under = new Map();                // 터미널 id -> 그 칸에 먼저 있던 터미널. 닫으면 되돌린다
  let es = null, lib = null;

  const nodes = () => window.lab?.state.nodes || [];
  const post = (sid, op, body) => fetch(`/term/${sid}/${op}`, { method: 'POST', body });

  function load() {                       // 처음 열 때만 받는다
    return lib ||= new Promise((ok, no) => {
      const css = document.createElement('link');
      css.rel = 'stylesheet'; css.href = box.dataset.css;
      document.head.append(css);
      const add = src => new Promise((a, b) => {
        const s = document.createElement('script'); s.src = src; s.onload = a; s.onerror = b; document.head.append(s);
      });
      add(box.dataset.xterm).then(() => add(box.dataset.fit)).then(ok, no);
    });
  }

  // ------------------------------------------------------------ 출력 받기
  const bytes = b => Uint8Array.from(atob(b), c => c.charCodeAt(0));
  function listen() {
    es?.close();
    es = null;
    const on = [...live].filter(([, t]) => !t.dead);
    if (!on.length) return;
    es = new EventSource('/term/stream?s=' + on.map(([s, t]) => `${s}:${t.at}`).join(','));
    es.onmessage = e => {
      const d = JSON.parse(e.data), t = live.get(d.s);
      if (!t) return;
      if (d.r) t.x.reset();
      const b = bytes(d.b);
      t.at = +(e.lastEventId.split(',').find(p => p.startsWith(d.s))?.split(':')[1] || t.at + b.length);
      const replay = t.quiet;
      if (d.e) t.x.write(b, () => { if (replay) t.quiet = false; }); else t.x.write(b);
    };
    es.addEventListener('gone', e => {
      const t = live.get(JSON.parse(e.data).s);
      if (!t || t.dead) return;
      t.dead = true;
      t.x.write('\r\n\x1b[33m연결이 끝났습니다. Enter 를 누르면 다시 연결합니다.\x1b[0m\r\n');
      draw();
      if (![...live.values()].some(x => !x.dead)) { es.close(); es = null; }
    });
  }

  // ------------------------------------------------------------ 터미널 하나
  function mount(sid, node, fresh) {
    const el = document.createElement('div');
    el.className = 'tty'; el.dataset.s = sid;
    el.innerHTML = '<div class="tbar" draggable="true"><span></span><select aria-label="칸 옮기기"></select></div><div class="tscr"></div>';
    $('.ttys').append(el);
    el.addEventListener('focusin', () => { if (m.on !== sid) { m.on = sid; draw(); keep(); } });
    el.firstChild.onclick = e => { if (e.target.tagName !== 'SELECT') live.get(sid)?.x.focus(); };
    el.firstChild.ondragstart = e => drag(e, sid);
    el.querySelector('select').onchange = e => place(sid, +e.target.value);
    const x = new Terminal({
      fontFamily: '"Geist Mono",ui-monospace,SFMono-Regular,Menlo,Consolas,"D2Coding",monospace',
      fontSize: small.matches ? 12 : 13, lineHeight: 1.25, cursorBlink: true, scrollback: 5000,
      theme: { background: '#111111', foreground: '#ededed', cursor: '#ededed', selectionBackground: '#3b5b8c' }
    });
    const fit = new FitAddon.FitAddon();
    x.loadAddon(fit);
    x.open(el.lastChild);
    // quiet: 지난 출력을 다시 그리는 동안에는 프로그램이 터미널에 묻던 것에 또 답하지 않는다.
    const t = { x, fit, el, node, at: 0, dead: false, quiet: !fresh, out: '', busy: false };
    live.set(sid, t);
    x.onData(d => {
      if (t.dead) { if (d === '\r') again(sid); return; }
      if (!t.quiet) type(sid, d);
    });
    x.onResize(({ cols, rows }) => { if (!t.dead) post(sid, 'size', new URLSearchParams({ cols, rows })); });
    x.attachCustomKeyEventHandler(e => {
      if (e.type !== 'keydown') return true;
      const k = e.key.toLowerCase();
      if ((e.ctrlKey || e.metaKey) && k === 'c' && x.hasSelection()) {
        window.copyText(x.getSelection(), document.createElement('i')).then(() => { x.clearSelection(); x.focus(); });
        e.preventDefault();
        return false;
      }
      // Cisco 의 중단 키. 브라우저 터미널은 이 조합을 스스로 보내지 않는다.
      if (e.ctrlKey && e.shiftKey && e.code === 'Digit6') { x.input('\x1e'); e.preventDefault(); return false; }
      return !((e.ctrlKey || e.metaKey) && k === 'v');       // 붙여넣기는 브라우저에 맡긴다
    });
    return t;
  }
  // 글자마다 요청 하나씩이면 순서가 섞일 수 있다. 앞의 것이 끝나면 그동안 친 것을 모아 보낸다.
  async function type(sid, d) {
    const t = live.get(sid);
    t.out += d;
    if (t.busy) return;
    t.busy = true;
    while (t.out && !t.dead) {
      const chunk = t.out;
      t.out = '';
      try {
        const r = await post(sid, 'in', chunk);
        if (r.status === 413) t.x.write(`\r\n${(await r.json()).error}\r\n`);
      } catch (e) { t.out = chunk + t.out; await new Promise(r => setTimeout(r, 1000)); }
    }
    t.busy = false;
  }
  async function connect(node) {
    const r = await fetch('/term/open', { method: 'POST', body: new URLSearchParams({
      node, cols: 100, rows: 24 }) });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error);
    return j;
  }
  async function add(node, cell) {
    tell('');
    try {
      const [j] = await Promise.all([connect(node), load()]);
      m.tabs.push({ s: j.s, node });
      if (count() > 1) {                  // 고른 칸, 없으면 빈 칸에 연다
        const at = cell ?? cells().indexOf('');
        if (at >= 0) m.p[at] = j.s;
      }
      m.on = j.s; m.open = true;
      mount(j.s, node, true);
      show(); listen();
    } catch (e) { tell(e.message || '터미널을 열지 못했습니다'); m.open = true; show(); }
  }
  async function again(sid) {
    const tab = m.tabs.find(t => t.s === sid), i = m.tabs.indexOf(tab);
    try {
      const j = await connect(tab.node), at = m.p.indexOf(sid);
      drop(sid, true);
      if (at >= 0) m.p[at] = j.s;
      if (under.has(sid)) under.set(j.s, under.get(sid));
      m.tabs.splice(i, 0, { s: j.s, node: tab.node });
      m.on = j.s;
      mount(j.s, tab.node, true);
      show(); listen();
    } catch (e) { live.get(sid)?.x.write(`${e.message}\r\n`); }
  }
  function drop(sid, silent) {
    const t = live.get(sid), i = m.tabs.findIndex(x => x.s === sid);
    if (!silent || !t?.dead) post(sid, 'close').catch(() => {});
    t?.x.dispose(); t?.el.remove();
    live.delete(sid);
    m.tabs.splice(i, 1);
    const at = m.p.indexOf(sid), was = m.on === sid;
    if (at >= 0) m.p[at] = '';
    if (was) m.on = (m.tabs[i] || m.tabs[i - 1] || {}).s || '';
    if (silent || at < 0 || count() === 1) return;
    // 빈 칸에는 그 자리에 먼저 있던 것, 없으면 가려져 있던 것을 되돌린다
    const hidden = m.tabs.map(t => t.s).filter(s => !m.p.includes(s));
    const back = hidden.includes(under.get(sid)) ? under.get(sid) : hidden.at(-1);
    if (back) { m.p[at] = back; if (was) m.on = back; }
    under.delete(sid);
  }

  // ------------------------------------------------------------ 분할 화면
  const count = () => small.matches ? 1 : m.n;
  let last = 0;                           // 마지막으로 쓰던 칸
  function cells() {
    if (count() === 1) return [m.on];
    const has = new Set(m.tabs.map(t => t.s));
    m.p = Array.from({ length: m.n }, (_, i) => has.has(m.p[i]) && m.p.indexOf(m.p[i]) === i ? m.p[i] : '');
    last = Math.min(last, m.n - 1);
    if (m.on && !m.p.includes(m.on)) {    // 빈 칸부터 쓰고, 없으면 쓰던 칸에 놓는다
      let at = m.p.indexOf('');
      if (at < 0) { at = last; under.set(m.on, m.p[at]); }
      m.p[at] = m.on;
    }
    if (m.on) last = m.p.indexOf(m.on);
    return m.p;
  }
  function place(sid, i) {                // 고른 칸으로 옮긴다. 그 칸에 있던 것과는 자리를 바꾼다
    const from = m.p.indexOf(sid), was = m.p[i];
    if (from === i || !live.has(sid)) return;
    if (from >= 0) m.p[from] = was; else if (was) under.set(sid, was);
    m.p[i] = sid;
    m.on = sid;
    show();
  }
  function drag(e, sid) {
    if (count() === 1) return e.preventDefault();
    e.dataTransfer.setData('text/x-term', sid);
    e.dataTransfer.effectAllowed = 'move';
  }
  // 끌어온 것이 터미널일 때만 받는다. 글자를 끌어다 놓는 것은 터미널에 맡긴다.
  const over = e => e.dataTransfer?.types.includes('text/x-term') && e.target.closest('.tty,.tcell');
  const aim = el => box.querySelectorAll('.aim').forEach(v => v !== el && v.classList.remove('aim'));
  $('.ttys').addEventListener('dragover', e => {
    const el = over(e);
    if (!el) return;
    e.preventDefault();
    aim(el); el.classList.add('aim');
  }, true);
  $('.ttys').addEventListener('dragleave', e => { if (!$('.ttys').contains(e.relatedTarget)) aim(); });
  $('.ttys').addEventListener('drop', e => {
    const el = over(e);
    if (!el) return;
    e.preventDefault(); e.stopPropagation();
    aim();
    place(e.dataTransfer.getData('text/x-term'), +el.dataset.i);
  }, true);
  document.addEventListener('dragend', () => aim());
  function split(n) {
    const seen = cells().filter(Boolean);
    m.n = n;
    // 쓰던 것과 보던 것부터 고르고, 남는 칸은 다른 터미널로 채운다. 놓는 순서는 탭 순서다
    const rest = m.tabs.map(t => t.s).filter(s => !seen.includes(s));
    const use = new Set([...new Set([m.on, ...seen, ...rest])].filter(Boolean).slice(0, n));
    m.p = m.tabs.map(t => t.s).filter(s => use.has(s));
    show();
  }
  // 네 칸은 두 줄이라 더 높아야 읽힌다. 높이를 따로 기억한다.
  const hkey = () => count() === 4 ? 'h4' : 'h';
  const height = v => box.style.setProperty('--th', `${Math.min(Math.max(v || innerHeight * .62, 160), innerHeight - 120)}px`);
  function picks(cell) {
    const w = document.createElement('div');
    w.className = 'ttypick';
    nodes().forEach(v => {
      const b = document.createElement('button');
      b.type = 'button'; b.className = 'btn'; b.textContent = v; b.onclick = () => add(v, cell);
      w.append(b);
    });
    return w;
  }

  // ------------------------------------------------------------ 그리기
  function tell(msg) { $('.ttymsg').textContent = msg; $('.ttymsg').hidden = !msg; }
  const names = new Map();                // 터미널 id -> 탭에 적은 이름
  function draw() {
    const n = {};
    $('.ttabs').innerHTML = '';
    m.tabs.forEach(t => {
      n[t.node] = (n[t.node] || 0) + 1;
      const name = t.node + (n[t.node] > 1 ? ` (${n[t.node]})` : '');
      const b = document.createElement('span');
      b.className = 'ttab' + (t.s === m.on ? ' on' : '') + (live.get(t.s)?.dead ? ' dead' : '');
      b.innerHTML = '<button type="button" role="tab"></button><button type="button" class="x">×</button>';
      b.firstChild.textContent = name;
      names.set(t.s, name);
      const at = count() > 1 ? m.p.indexOf(t.s) : -1;
      if (at >= 0) b.firstChild.insertAdjacentHTML('afterbegin', `<i>${at + 1}</i>`);
      b.draggable = true;
      b.ondragstart = e => drag(e, t.s);
      const bar = live.get(t.s)?.el.firstChild;
      if (bar) {
        bar.firstChild.textContent = name;
        bar.parentNode.classList.toggle('on', t.s === m.on);
        const sel = bar.lastChild;        // 펼쳐 둔 목록이 닫히지 않게 바뀐 때만 고친다
        if (sel.length !== m.n) sel.replaceChildren(...Array.from({ length: m.n }, (_, i) => new Option(`${i + 1}번 칸`, i)));
        if (at >= 0 && +sel.value !== at) sel.value = at;
      }
      b.firstChild.setAttribute('aria-selected', t.s === m.on);
      b.firstChild.onclick = () => { m.on = t.s; show(); };
      b.lastChild.setAttribute('aria-label', `${name} 닫기`);
      b.lastChild.onclick = () => { drop(t.s); show(); listen(); };
      $('.ttabs').append(b);
    });
    const list = nodes(), pick = $('.ttynew');
    if (pick._k !== list.join()) {
      pick._k = list.join();
      pick.innerHTML = '<option value="">+ 장비 열기</option>';
      list.forEach(v => pick.add(new Option(v, v)));
      $('.ttyempty .ttypick').replaceWith(picks());
    }
    pick.hidden = !list.length;
    $('.ttyempty').hidden = m.tabs.length > 0;
    $('.ttyempty p').textContent = list.length ? '어느 장비를 열까요?' : '실습 환경이 준비되면 여기서 장비를 열 수 있습니다.';
    $('.ttykeys').hidden = !m.tabs.length;
    const btn = document.getElementById('termbtn');
    if (btn) {
      btn.hidden = !page && !list.length && !m.tabs.length && window.lab?.state.status !== 'creating';
      btn.setAttribute('aria-expanded', m.open);
      btn.classList.toggle('live', m.tabs.length > 0);
    }
  }
  function fitNow() {
    if (m.open) live.forEach(t => { if (t.el.offsetWidth) try { t.fit.fit(); } catch (e) {} });
  }
  function show() {
    box.hidden = !m.open;
    box.classList.toggle('max', m.max);
    height(m[hkey()]);
    $('.ttymax').textContent = m.max ? '작게' : '크게';
    const n = count(), p = cells(), on = m.tabs.length > 0;
    $('.ttys').dataset.n = on ? n : 1;
    box.querySelectorAll('.tcell').forEach(c => c.remove());
    const put = (el, i) => { el.dataset.i = i; el.style.gridArea = `${(i >> 1) + 1} / ${i % 2 + 1}`; };
    live.forEach((t, s) => { const i = p.indexOf(s); t.el.hidden = i < 0; if (i >= 0) put(t.el, i); });
    draw();
    if (on && n > 1) p.forEach((s, i) => {
      if (s) return;
      const c = document.createElement('div');
      c.className = 'tcell';
      const have = document.createElement('div');
      have.className = 'ttypick';
      m.tabs.forEach(t => {
        const b = document.createElement('button'), at = p.indexOf(t.s);
        b.type = 'button'; b.className = 'btn';
        b.textContent = names.get(t.s) + (at < 0 ? '' : ` · ${at + 1}번 칸`);
        b.onclick = () => place(t.s, i);
        have.append(b);
      });
      c.innerHTML = `<b>${i + 1}번 칸</b><p>열려 있는 터미널 가져오기</p><p>새로 열기</p>`;
      c.children[1].after(have);
      c.append(picks(i)); put(c, i);
      $('.ttys').append(c);
    });
    box.querySelectorAll('.tsplit button').forEach(b => b.setAttribute('aria-pressed', +b.dataset.n === m.n));
    keep();
    if (m.open) requestAnimationFrame(() => { fitNow(); live.get(m.on)?.x.focus(); });
  }
  // 휴대폰에서는 화면을 통째로 덮는다. [뒤로] 를 누르면 터미널부터 접는다.
  let mark = false, swallow = false;
  function toggle(on) {
    m.open = on || page;
    if (small.matches && !page) {
      if (on && !mark) {
        const had = window.dropSheet?.();     // 열려 있던 [내 랩] 창의 자리를 이어 쓴다
        history[had ? 'replaceState' : 'pushState']({ ...history.state, sheet: undefined, term: 1 }, '');
        mark = true;
      }
      else if (!on && mark) { mark = false; swallow = true; history.back(); }
    }
    show();
  }
  addEventListener('popstate', e => {
    if (swallow) { swallow = false; e.stopImmediatePropagation(); return; }
    if (mark) { mark = false; m.open = false; show(); e.stopImmediatePropagation(); }
  });

  // ------------------------------------------------------------ 새 탭에서 보기
  // 터미널만 있는 탭이 하나 떠 있으면, 다른 탭의 [터미널] 단추는 모두 그쪽을 쓴다.
  const wire = 'BroadcastChannel' in window ? new BroadcastChannel('term') : null;
  let away = false;
  if (wire) wire.onmessage = ({ data: d }) => {
    if (page) {
      if (d.ask) wire.postMessage({ here: true });
      if (d.open) window.openTerm(d.open);
      if (d.take) adopt(d.take);
    }
    else if (d.here) away = true;
    else if (d.bye) away = false;
  };
  if (page) {
    wire?.postMessage({ here: true });
    addEventListener('pagehide', () => wire?.postMessage({ bye: true }));
    addEventListener('pageshow', e => { if (e.persisted) location.reload(); });
  } else wire?.postMessage({ ask: true });

  function adopt(list) {                  // 이미 열려 있는 접속을 이 탭으로 이어받는다
    const more = list.filter(t => !live.has(t.s));
    if (!more.length) return Promise.resolve();
    return load().then(() => {
      more.forEach(t => { m.tabs.push({ s: t.s, node: t.node }); mount(t.s, t.node, false); });
      m.on = more.at(-1).s;
      show(); listen();
    });
  }
  function let_go() {                     // 접속은 두고 이 탭에서만 치운다
    es?.close(); es = null;
    live.forEach(t => { t.x.dispose(); t.el.remove(); });
    live.clear();
    m.tabs = []; m.p = []; m.on = ''; m.open = false;
    show();
  }
  function visit() {                      // 떠 있는 터미널 탭을 앞으로 가져온다
    const w = window.open('', 'labterm');
    try { if (w && w.location.pathname !== '/terminal') w.close(); else w?.focus(); } catch (e) {}
  }
  function detach() {
    if (away) { wire.postMessage({ take: m.tabs }); visit(); }
    else {
      keep();                             // 새 탭은 이 탭의 배치를 물려받아 시작한다
      if (!window.open('/terminal', 'labterm')) { tell('브라우저가 새 탭을 막았습니다. 주소창 옆의 팝업 차단을 풀고 다시 눌러 주세요.'); return; }
      away = !!wire;
    }
    let_go();
  }

  window.openTerm = node => {
    if (away) { if (node) wire.postMessage({ open: node }); visit(); return; }
    const had = node && m.tabs.find(t => t.node === node && !live.get(t.s)?.dead);
    if (had) m.on = had.s;
    else if (node) add(node);
    toggle(true);
    if (!node && !m.tabs.length) pickup();
  };

  // ------------------------------------------------------------ 단추
  // 터미널 탭을 닫고 돌아왔으면 그쪽에 있던 접속을 이어받는다.
  async function pickup() {
    try {
      const have = await (await fetch('/term/list')).json();
      if (Array.isArray(have) && !m.tabs.length) await adopt(have.filter(h => h.free));
    } catch (e) { /* 이어받을 것이 없으면 장비를 고르게 둔다 */ }
  }
  if (!page) document.getElementById('termbtn')?.addEventListener('click', () => {
    if (away) return visit();
    toggle(!m.open);
    if (m.open && !m.tabs.length) pickup();
  });
  $('.ttytab').onclick = detach;
  $('.ttynew').onchange = e => { if (e.target.value) add(e.target.value); e.target.value = ''; };
  $('.ttymin').onclick = () => toggle(false);
  box.querySelectorAll('.tsplit button').forEach(b => { b.onclick = () => split(+b.dataset.n); });
  small.addEventListener('change', show);
  $('.ttymax').onclick = () => { m.max = !m.max; show(); };
  const KEYS = { esc: '\x1b', tab: '\t', cc: '\x03', cz: '\x1a', up: '\x1b[A', down: '\x1b[B', left: '\x1b[D', right: '\x1b[C' };
  $('.ttykeys').addEventListener('pointerdown', e => {
    const k = e.target.dataset?.k;
    if (!k) return;
    e.preventDefault();                   // 글쇠판이 접히지 않게 초점을 옮기지 않는다
    if (m.on && !live.get(m.on)?.dead) type(m.on, KEYS[k]);
  });
  $('.ttygrip').addEventListener('pointerdown', e => {
    if (m.max) return;
    const y = e.clientY, h = box.offsetHeight;
    e.target.setPointerCapture(e.pointerId);
    const move = v => height(h + y - v.clientY);
    e.target.addEventListener('pointermove', move);
    e.target.addEventListener('lostpointercapture', () => { e.target.removeEventListener('pointermove', move); m[hkey()] = box.offsetHeight; keep(); fitNow(); }, { once: true });
  });
  let rz = null;
  new ResizeObserver(() => { clearTimeout(rz); rz = setTimeout(fitNow, 80); }).observe($('.ttys'));
  if (window.visualViewport) visualViewport.addEventListener('resize', () => box.style.setProperty('--vvh', `${visualViewport.height}px`));
  document.addEventListener('labchange', draw);

  // ------------------------------------------------------------ 화면을 옮겨 왔을 때 다시 붙기
  (async () => {
    draw();
    let have;
    try { have = await (await fetch('/term/list')).json(); } catch (e) { return; }
    if (!Array.isArray(have)) return;
    const ok = new Set(have.map(h => h.s));
    m.tabs = m.tabs.filter(t => ok.has(t.s));
    // 새 탭에서 열었으면, 아무 탭도 붙어 있지 않은 터미널을 이어받는다.
    if (!m.tabs.length) m.tabs = have.filter(h => h.free).map(h => ({ s: h.s, node: h.node }));
    if (!m.tabs.some(t => t.s === m.on)) m.on = m.tabs[0]?.s || '';
    if (page) m.open = true;
    else if (m.open && small.matches) m.open = false;      // 휴대폰에서는 옮겨 간 화면을 가리지 않는다
    if (m.tabs.length) {
      if (m.open) box.hidden = false;
      await load();
      m.tabs.forEach(t => mount(t.s, t.node, false));
      listen();
    }
    show();
  })();
})();
