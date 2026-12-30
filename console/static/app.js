/* my-network-lab console — 의존성 없는 클라이언트 (CDN 불필요) */
(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const log = $('#log'), jobinfo = $('#jobinfo'), consoleBox = $('#console');
  let es = null;

  const curModule = () => $('.tabs')?.dataset.module || '';

  // ------------------------------------------------------------ 확인 모달
  //  경고 문구 + 영향 범위를 보여주고, 최종 확인 버튼을 따로 누르게 한다.
  const MODAL = {
    reset: {
      title: '랩을 시작 상태로 맞출까요?',
      body: `<p>이 단원의 처음 상태로 맞춥니다.</p>
        <ul><li>장비에서 직접 넣은 설정은 지워집니다</li>
        <li>퀴즈와 통과 기록은 그대로 남습니다</li></ul>`,
      ok: '맞추기'
    },
    end: {
      title: '실습을 끝낼까요?',
      body: `<ul><li>가상 장비와 장비에 직접 넣은 설정이 지워집니다</li>
        <li>퀴즈와 통과 기록, 읽던 자리는 남습니다</li></ul>`,
      ok: '끝내기', danger: true
    }
  };

  function confirmAction(kind) {
    return new Promise(resolve => {
      // 문구는 값일 수도, 랩 상태를 보고 만드는 함수일 수도 있다.
      const m = MODAL[kind], txt = x => typeof x === 'function' ? x() : x;
      $('#modal-title').textContent = txt(m.title);
      $('#modal-body').innerHTML = txt(m.body);
      $('#modal-ok').className = 'btn ' + (m.danger ? 'danger' : 'primary');
      $('#modal-ok').textContent = txt(m.ok);
      $('#modal').hidden = false;
      $('#modal-cancel').focus();
      const close = v => {
        $('#modal').hidden = true;
        $('#modal-ok').onclick = $('#modal-cancel').onclick = null;
        resolve(v);
      };
      $('#modal-ok').onclick = () => close(true);
      $('#modal-cancel').onclick = () => close(false);
      $('#modal').onclick = e => { if (e.target.id === 'modal') close(false); };
    });
  }

  // ------------------------------------------------------------ 단원 전환
  //  본문과 함께 왼쪽 목록·오른쪽 패널도 서버가 그 단원으로 그린 것으로 바꾼다.
  //  하나만 바꾸면 나머지가 앞 단원의 것을 계속 보여 준다.
  async function refreshAround(id) {
    try {
      const r = await fetch(`/learn?m=${encodeURIComponent(id)}`);
      if (!r.ok) return;
      const doc = new DOMParser().parseFromString(await r.text(), 'text/html');
      ['.modules', '.side'].forEach(sel => {
        const n = doc.querySelector(sel);
        if (n && $(sel)) $(sel).innerHTML = n.innerHTML;
      });
      if (es) lockActions(true);
    } catch (e) { /* 다음에 옮길 때 다시 맞춰진다 */ }
  }

  // 교재를 읽던 자리. 퀴즈에 갔다 와도 처음부터 다시 찾지 않게 한다.
  const scroller = () => {
    const c = $('#module');
    return c && c.scrollHeight > c.clientHeight + 1 && getComputedStyle(c).overflowY !== 'visible'
      ? c : $('.layout');
  };
  //   몇 쪽인지는 서버가 계정에 적어 두고, 그 쪽 안에서의 높이만 이 탭에 둔다.
  const placeKey = id => `place:${id}`;
  function savePlace() {
    if (curKind() !== 'README' || !scroller()) return;
    try { sessionStorage.setItem(placeKey(curModule()), `${curPage()}:${scroller().scrollTop}`); } catch (e) {}
  }

  // ------------------------------------------------------------ 쪽 넘기기
  const curKind = () => $('.tab.on')?.dataset.kind || 'README';
  const pages = () => $$('.doc.paged > .page');
  const curPage = () => Math.max(0, pages().findIndex(p => !p.hidden));
  let saving = Promise.resolve();       // 빨리 넘겨도 누른 순서대로 저장한다

  function saveReading() {
    const ps = pages(), i = curPage(), id = curModule();
    if (!ps.length) return;
    const body = new URLSearchParams({ page: ps[i].dataset.id, no: i + 1, total: ps.length });
    saving = saving.then(() => fetch(`/m/${encodeURIComponent(id)}/page`,
      { method: 'POST', body, keepalive: true })).catch(() => {});
  }

  // 브라우저의 [뒤로] 로도 앞 쪽이나 앞 화면으로 돌아갈 수 있게 한다.
  function note(push) {
    const st = { m: curModule(), kind: curKind(), page: curPage() }, was = history.state || {};
    const u = new URL(location);
    u.searchParams.set('m', st.m);
    const same = was.m === st.m && was.kind === st.kind && was.page === st.page;
    history[push && !same && !was.sheet ? 'pushState' : 'replaceState'](st, '', u);
  }

  function drawPager() {
    const ps = pages(), i = curPage(), n = ps.length;
    if (!n) return;
    $('#pageno').textContent = `${n}쪽 중 ${i + 1}쪽`;
    $('#pagefill').style.width = `${(i + 1) * 100 / n}%`;
    $('#pagepick').value = i;
    $('#module').classList.toggle('deep', i > 0);
    const put = (btn, p) => {
      btn.hidden = !p;
      if (p) { btn.dataset.page = ps.indexOf(p); btn.querySelector('small').textContent = p.dataset.title; }
    };
    put($('#prevpage'), ps[i - 1]);
    put($('#nextpage'), ps[i + 1]);
    ['#lastpage', '#gonext'].forEach(s => { if ($(s)) $(s).hidden = i + 1 < n; });
    const at = $('.mod.on:not(.done) .at');
    // 관리자가 보는 목록은 교육생의 진도다. 관리자가 넘긴 쪽으로 바꾸지 않는다.
    if (at && !$('.modules .legend')) { at.textContent = `${n}쪽 중 ${i + 1}쪽`; at.hidden = false; }
    buildToc();
  }

  function showPage(i, opt = {}) {
    const ps = pages();
    if (!ps[i]) return;
    ps.forEach((p, k) => { p.hidden = k !== i; });
    if ($('#resumed')) $('#resumed').hidden = true;
    drawPager();
    saveReading();
    if (!opt.nav) note(true);
    if (!opt.stay && scroller()) scroller().scrollTop = 0;
  }

  // 제목이 다른 쪽에 있으면 그 쪽을 먼저 편다.
  function goHeading(h, smooth) {
    if (!h) return;
    const i = pages().indexOf(h.closest('.page'));
    const turned = i >= 0 && i !== curPage();
    if (turned) showPage(i);
    if (turned && h === $('.page:not([hidden]) > :is(h2,h3,h4)')) return;    // 쪽의 첫 제목이면 맨 위가 그 자리다
    h.scrollIntoView({ behavior: smooth && !turned ? 'smooth' : 'auto', block: 'start' });
  }

  window.addEventListener('popstate', e => {
    const s = e.state;
    if (backing) { backing = false; return; }
    if (sheet) { hideSheet(); return; }
    if (!s?.m || !$('#module')) return;
    if (s.m === curModule() && s.kind === 'README' && curKind() === 'README') {
      turn++;                           // 아직 받고 있던 화면이 이 쪽을 덮지 않게 한다
      showPage(s.page, { nav: true });
    }
    else loadModule(s.m, s.kind, { nav: true, page: s.kind === 'README' ? s.page : undefined });
  });

  // ------------------------------------------------------------ 휴대폰에서 아래에서 올라오는 창
  //  단원 목록(.modules)과 내 랩(.side)이 넓은 화면에서는 양옆 칸이고, 좁은 화면에서는 이 창이다.
  //  휴대폰의 [뒤로] 는 창부터 닫는다.
  let sheet = '', opener = null, backing = false;
  function openSheet(name, from) {
    sheet = name; opener = from;
    document.body.dataset.sheet = name;
    $('#sheetback').hidden = false;
    $('#module').inert = true;
    history.pushState({ ...history.state, sheet: name }, '');
    $(`.${name} .sheet-top button`).focus({ preventScroll: true });
    if (name === 'modules') $('.mod.on')?.scrollIntoView({ block: 'center' });
  }
  function hideSheet() {
    if (!sheet) return;
    sheet = '';
    delete document.body.dataset.sheet;
    $('#sheetback').hidden = true;
    $('#module').inert = false;
    opener?.focus({ preventScroll: true });
  }
  function closeSheet() {
    if (!sheet) return;
    hideSheet();
    backing = true;
    history.back();
  }
  $('#sheetback')?.addEventListener('click', closeSheet);
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && $('#lightbox')?.hidden !== false) closeSheet(); });
  // 열어 둔 채 화면을 돌려 넓어지면 양옆 칸으로 돌아간다.
  matchMedia('(max-width:900px)').addEventListener('change', e => { if (!e.matches) closeSheet(); });

  let turn = 0;                         // 연달아 누르면 마지막에 누른 것만 그린다
  async function loadModule(id, kind = 'README', opt = {}) {
    savePlace();
    const from = curModule(), mine = ++turn;
    await saving;                       // 방금 넘긴 쪽이 저장된 뒤에 받아야 그 쪽이 열린다
    const r = await fetch(`/m/${encodeURIComponent(id)}?kind=${kind}`);
    if (r.redirected) { location.reload(); return; }
    const html = await r.text();
    if (mine !== turn) return;
    $('#module').innerHTML = html;
    if ($('#pickname')) {
      $('#pickno').textContent = $('.tabs').dataset.no;
      $('#pickname').textContent = $('.module-head h2').textContent;
    }
    bind();
    if (opt.page !== undefined) showPage(opt.page, { nav: true });
    else if (kind === 'README') {
      saveReading();
      if ($('#resumed')) $('#resumed').hidden = id === from || !curPage();
    }
    if (!opt.nav) note(true);
    let top = 0;
    if (kind === 'README') {
      try {
        const [p, y] = (sessionStorage.getItem(placeKey(id)) || '').split(':');
        if (+p === curPage()) top = +y || 0;
      } catch (e) {}
    }
    if (scroller()) scroller().scrollTop = top;
    opt.ready?.();
    // 양옆 칸은 본문을 쓸 수 있게 만든 다음에 맞춘다.
    await saving;
    await refreshAround(id);
    if (mine === turn) { if (pages().length) drawPager(); else buildToc(); }
  }

  // 「교재 2.3 다시 보기」. 번호로 시작하는 제목을 찾아 그 자리로 간다.
  function goSection(no, mod) {
    const id = mod || curModule();
    if (id !== curModule() || curKind() !== 'README') {
      loadModule(id, 'README', { ready: () => {
        if ($('#resumed')) $('#resumed').hidden = true;
        goSection(no, id);
      } });
      return;
    }
    const h = $$('.doc h2, .doc h3').find(x => {
      const t = x.textContent.trim();
      return t.startsWith(no + ' ') || t.startsWith(no + '.') && !/^\d/.test(t.slice(no.length + 1));
    });
    if (!h) return;
    goHeading(h);
    h.classList.add('flashed');
    setTimeout(() => h.classList.remove('flashed'), 2400);
  }

  // 명령 블록에 「어느 장비에서 치는지」와 [복사] 를 붙인다.
  //   교재는 첫 줄에 `# pc1` · `# r1` 로 적는다. 그 줄을 이름표로 올리고
  //   복사할 때는 명령만 가져간다.
  //   스위치와 라우터에서 치는 블록은 프롬프트(`r1(config)# `)가 붙어 있다. 복사할 때는 떼고,
  //   함께 적힌 출력은 빼고 가져간다.
  const WHERE = /^#\s*(내 PC|[a-z][a-z-]*\d*)\s*(?:에서)?\s*(?:[-—·:]\s*(.*))?$/;
  const PROMPT = /^[a-z][a-z0-9-]*(?:\([^)]*\))?[#>] ?/;
  function dressCode() {
    $$('.doc pre > code').forEach(code => {
      const pre = code.parentElement;
      if (pre.parentElement.classList.contains('cmdbox')) return;
      const lines = code.textContent.replace(/\n$/, '').split('\n');
      const m = lines[0].match(WHERE);
      // 스위치와 라우터는 접속하면 바로 명령창이라 `# sw1` 다음 줄이 프롬프트로 시작한다.
      const vty = m && PROMPT.test(lines[1] || '');
      if (!code.classList.contains('language-bash') && !vty) return;
      const box = document.createElement('div');
      box.className = 'cmdbox';
      const head = document.createElement('div');
      head.className = 'cmdhead';
      const who = document.createElement('span');
      if (m) {
        const b = document.createElement('b');
        b.textContent = m[1];
        const more = [vty && (/^sw/.test(m[1]) ? '스위치 명령창' : '라우터 명령창'), m[2]].filter(Boolean).join(' · ');
        who.append(b, more ? ` · ${more}` : '');
        lines.shift();
        code.textContent = lines.join('\n');
      }
      const typed = lines.filter(l => PROMPT.test(l)).map(l => l.replace(PROMPT, '')).filter(Boolean);
      const btn = document.createElement('button');
      btn.type = 'button'; btn.className = 'copybtn'; btn.textContent = '복사';
      btn.onclick = () => copyText(vty && typed.length ? typed.join('\n') : lines.join('\n'), btn);
      head.append(who);
      if (m && m[1] !== '내 PC' && window.openTerm) {
        const go = document.createElement('button');
        go.type = 'button'; go.className = 'copybtn'; go.textContent = '터미널';
        go.title = `${m[1]} 터미널을 엽니다`;
        go.onclick = () => window.openTerm(m[1]);
        head.append(go);
      }
      head.append(btn);
      pre.replaceWith(box);
      box.append(head, pre);
    });
  }

  // 오른쪽 차례. 본문 안의 차례는 좁은 화면과 인쇄에서만 쓴다.
  let spy = null;                       // 스크롤할 때 지금 읽는 절을 표시한다
  function buildToc() {
    const toc = $('#toc');
    spy = null;
    if (!toc) return;
    const inline = $$('.doc h2').find(h => h.textContent.trim() === '이 문서의 차례');
    if (inline) {
      inline.classList.add('toc-inline');
      let n = inline.nextElementSibling;
      while (n && n.tagName !== 'H2') { n.classList.add('toc-inline'); n = n.nextElementSibling; }
    }
    // 쪽으로 나뉜 교재는 장을 모두 보여 주고, 지금 있는 장만 절까지 펼친다.
    const paged = pages().length > 0;
    const all = $$('.doc.paged :is(h2,h3,h4)');
    const now = paged && $('.page:not([hidden])');
    let part = null, sec = null, chapter = null, start = null;
    all.forEach(h => {
      if (h.tagName === 'H2') part = h;
      if (h.tagName !== 'H4') sec = h;
      h.chapter = part;
      if (!chapter && now && now.contains(h)) { chapter = part; start = sec; }
    });
    const hs = paged ? all.filter(h => h.tagName === 'H2' || (h.tagName === 'H3' && h.chapter === chapter))
      : $$('.doc h2').filter(h => h !== inline);
    const ol = toc.querySelector('ol');
    ol.innerHTML = '';
    toc.hidden = hs.length < 3;
    if (toc.hidden) return;
    const links = new Map();
    hs.forEach(h => {
      const a = document.createElement('a');
      a.href = '#' + h.id; a.textContent = h.textContent;
      a.onclick = e => { e.preventDefault(); goHeading(h, true); };
      const li = document.createElement('li');
      if (paged && h.tagName === 'H3') li.className = 'sub';
      li.append(a); ol.append(li); links.set(h, a);
    });
    const mark = () => {
      const edge = ($('.tabs')?.getBoundingClientRect().bottom || 0) + 40;
      const here = now ? hs.filter(h => now.contains(h)) : hs;
      let cur = here[0] || start;
      here.forEach(h => { if (h.getBoundingClientRect().top <= edge) cur = h; });
      links.forEach((a, h) => a.toggleAttribute('aria-current', h === cur));
    };
    spy = mark;
    mark();
  }

  document.addEventListener('scroll', () => { if (spy) requestAnimationFrame(() => spy?.()); }, { capture: true, passive: true });

  // 퀴즈에서 몇 문항에 답했는지.
  function countAnswered() {
    const f = $('#quizform'), out = $('#answered');
    if (!f || !out) return;
    const qs = [...f.querySelectorAll('.q')];
    const n = qs.filter(q => q.querySelector('input:checked')
      || q.querySelector('input[type=text]')?.value.trim()).length;
    out.textContent = `${qs.length}문항 중 ${n}문항에 답했습니다`;
  }

  function bind() {
    // 교재 본문의 `#` 링크. #quiz · #verify 는 그 탭으로, 나머지는 그 절로 간다.
    $$('.doc a[href^="#"]').forEach(a => {
      const frag = decodeURIComponent(a.getAttribute('href').slice(1));
      a.onclick = e => {
        e.preventDefault();
        if (['quiz', 'README', 'verify'].includes(frag)) { loadModule(curModule(), frag); return; }
        goHeading(document.getElementById(frag), true);
      };
    });
    const f = $('#quizform');
    if (f) {
      f.onsubmit = submitAssessment;
      // 고친 문항에는 앞 채점의 표시를 남겨 두지 않는다.
      f.oninput = e => { e.target.closest('.q')?.classList.remove('wrong', 'right'); countAnswered(); };
      countAnswered();
    }
    dressCode();
    if (pages().length) drawPager(); else { $('#module')?.classList.remove('deep'); buildToc(); }
    if ($('#pagepick')) $('#pagepick').onchange = e => showPage(+e.target.value);
  }

  // 화면을 갈아 끼워도 다시 묶지 않도록 문서 전체에서 한 번만 듣는다.
  document.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b || b.disabled) return;
    if (b.dataset.sheet !== undefined) b.dataset.sheet ? openSheet(b.dataset.sheet, b) : closeSheet();
    else if (b.dataset.page) showPage(+b.dataset.page);
    else if (b.dataset.see) goSection(b.dataset.see, b.dataset.seeModule);
    else if (b.dataset.goto) loadModule(b.dataset.goto);
    else if (b.dataset.run) { closeSheet(); run(b.dataset.run); }
    else if (b.dataset.kind) loadModule(curModule(), b.dataset.kind);
    else if (b.id === 'firstwrong') $('.q.wrong')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    else if (b.classList.contains('mod')) {
      hideSheet();
      loadModule(b.dataset.module);
    }
  });

  // ------------------------------------------------------ 화이트모드 / 다크모드
  //  값은 이 브라우저에만 남는다. 서버에 저장하지 않는 이유는 _theme.html 에 적어 뒀다.
  //  <head> 의 짧은 스크립트가 이미 표시를 박아 뒀다 — 여기서는 단추만 맡는다.
  //  단추 글자는 CSS 가 고른다(_theme.html 참고). 여기서는 표시를 바꾸고 적어 둘 뿐이다.
  $$('#themebtn, [data-theme-toggle]').forEach(btn => btn.onclick = () => {
    const root = document.documentElement;
    // 기본은 화이트다. 표시가 없으면 화이트로 보고 다크로 넘긴다.
    root.dataset.theme = root.dataset.theme === 'dark' ? 'light' : 'dark';
    $('meta[name=theme-color]').content = root.dataset.theme === 'dark' ? '#0a0a0a' : '#ffffff';
    try { localStorage.setItem('theme', root.dataset.theme); } catch (e) {}
  });

  // ------------------------------------------------------ 배우는 순서 접기
  //  값은 이 브라우저에 남고, <head> 의 짧은 스크립트가 그리기 전에 표시를 박는다.
  //  왼쪽 칸은 단원을 옮길 때 다시 그려지므로 단추가 아니라 문서에서 받는다.
  document.addEventListener('click', e => {
    if (!e.target.closest('.foldbtn')) return;
    const root = document.documentElement, on = root.dataset.fold !== '1';
    if (on) root.dataset.fold = '1'; else delete root.dataset.fold;
    try { localStorage.setItem('fold', on ? '1' : '0'); } catch (err) {}
  });

  // ------------------------------------------------------ 휴대폰인데 PC 화면으로 열렸을 때
  //  「데스크톱 사이트」가 켜지면 브라우저가 폭을 980px 로 잡고 줄여서 보여 준다.
  //  화면 폭은 그대로라, 터치 기기에서 그린 폭이 화면보다 넓으면 그 경우다.
  //  안내도 함께 줄어들므로 줄어든 만큼 키워서 그린다.
  function checkPcView() {
    const box = $('#pcview'), small = Math.min(screen.width, screen.height) < 700;
    const zoom = innerWidth / screen.width;
    const on = navigator.maxTouchPoints > 0 && small && innerWidth >= 900 && zoom > 1.2;
    let closed = false;
    try {
      if (!on && small) localStorage.removeItem('pcview');     // 껐다가 다시 켜지면 또 알려 준다
      closed = localStorage.getItem('pcview') === 'closed';
    } catch (e) {}
    box.hidden = !on || closed;
    box.style.setProperty('--z', zoom.toFixed(2));
    if (/Macintosh|iPhone/.test(navigator.userAgent))
      $('#pcview-how').textContent = '주소창의 페이지 메뉴에서 「모바일 웹사이트 요청」을 눌러 주세요.';
  }
  $('#pcview-close').onclick = () => {
    $('#pcview').hidden = true;
    try { localStorage.setItem('pcview', 'closed'); } catch (e) {}
  };
  addEventListener('resize', checkPcView);
  checkPcView();

  // ------------------------------------------------------------ 움직이는 그림
  //  멈추면 그 자리에 멈춘 그림을 두고, 다시 누르면 처음부터 움직인다.
  const still = matchMedia('(prefers-reduced-motion: reduce)');
  const label = b => { b.textContent = b.dataset.stop ? '처음부터 보기' : '멈추기'; };
  const readyAnim = () => $$('.animbtn').forEach(b => {
    if (!b.dataset.set) { b.dataset.set = '1'; if (still.matches) b.dataset.stop = '1'; label(b); }
  });
  let plays = 0;
  document.addEventListener('click', e => {
    const b = e.target.closest('.animbtn');
    if (!b) return;
    const box = b.closest('.anim'), stop = !b.dataset.stop;
    box.querySelector('source')?.remove();
    box.querySelector('img').src = stop ? box.dataset.still : box.dataset.src + '&n=' + ++plays;
    if (stop) b.dataset.stop = '1'; else delete b.dataset.stop;
    label(b);
  });
  new MutationObserver(readyAnim).observe(document.body, { childList: true, subtree: true });
  readyAnim();

  // ------------------------------------------------------------ 그림 크게 보기
  //  토폴로지 SVG 는 선이 가늘어 작게 나오면 읽을 수 없다. 원본을 복제해 띄운다 —
  //  옮기면 원래 자리가 비고, 닫을 때 되돌려 놓는 일이 남는다.
  const lb = $('#lightbox');
  function zoom(el, href) {
    if (!lb) return;
    const inner = lb.querySelector('.lb-inner');
    inner.innerHTML = '';
    inner.appendChild(el.cloneNode(true));
    // 우리가 그린 그림에만 내려받기를 연다. 교재에 끼워 넣은 일반 그림은 받을 것이 없다.
    const dl = lb.querySelector('.lb-dl');
    if (dl) { if (href) dl.href = href; dl.hidden = !href; }
    lb.hidden = false;
  }
  //  토폴로지는 단계로, 교재 구성도는 '단원:몇 번째' 로 가리킨다.
  function diaHref(el) {
    if (el.dataset.stage) return '/topology.drawio?stage=' + encodeURIComponent(el.dataset.stage);
    if (el.dataset.dia) {
      const [m, n] = el.dataset.dia.split(':');
      return '/diagram.drawio?module=' + encodeURIComponent(m) + '&n=' + encodeURIComponent(n);
    }
    return '';
  }
  function unzoom() { if (lb) { lb.hidden = true; lb.querySelector('.lb-inner').innerHTML = ''; } }
  document.addEventListener('click', e => {
    if (lb && !lb.hidden) {
      // 내려받기는 화면을 닫지 않는다 — 눌렀는데 그림이 사라지면 실패로 보인다.
      if (e.target.closest('.lb-dl')) return;
      // 그림 자체를 누른 것이 아니면 닫는다 (바깥 · [닫기] 둘 다).
      if (!e.target.closest('.lb-inner') || e.target.closest('.lb-close')) unzoom();
      return;
    }
    const pic = e.target.closest('.topo-wrap, .topo-box, .dia-wrap, .doc img');
    if (pic) zoom(pic.matches('img') ? pic : (pic.querySelector('svg') || pic), diaHref(pic));
  });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') unzoom(); });

  // 헤더 묶음 메뉴는 한 번에 하나만 열린다. 하나가 열려 있는 채로 다른 것을
  // 누르면, 열린 메뉴가 깔아 둔 덮개가 그 클릭을 먼저 먹어서 두 번 눌러야 한다.
  document.addEventListener('click', e => {
    const sum = e.target.closest('.menu > summary');
    document.querySelectorAll('.menu[open]').forEach(d => {
      if (!sum || d !== sum.parentElement) d.removeAttribute('open');
    });
  }, true);
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') document.querySelectorAll('.menu[open]').forEach(d => d.removeAttribute('open'));
  });

  // ------------------------------------------------------------ 제출·검증
  async function submitAssessment(ev) {
    ev.preventDefault();
    const form = ev.target, mid = form.dataset.module, phase = form.dataset.phase;
    const btn = form.querySelector('button[type=submit]');
    const busy = on => { btn.disabled = on; form.querySelector('.submitting').hidden = !on; };
    busy(true);
    try {
      const res = await fetch(`/m/${mid}/submit`, { method: 'POST', body: new FormData(form) });
      const j = await res.json();
      if (j.error) {
        fail(j.error);
        if (res.status === 503) window.pveHealth?.show(j.health);
        return;
      }
      if (j.job_id) {
        const d = await stream(j.job_id, '검증');
        if (!d || d.status !== 'ok') return;
        consoleBox.hidden = true;
      }
      // 기다리는 동안 다른 단원으로 옮겨 갔으면 그 화면을 빼앗지 않는다.
      if (curModule() !== mid || $('.tab.on')?.dataset.kind !== phase) return;
      await loadModule(mid, phase);
      $('#assess .verdict')?.scrollIntoView({ block: 'nearest' });
    } catch (e) {
      fail('서버에 연결하지 못했습니다. 잠시 뒤 다시 눌러 주세요.');
    } finally { busy(false); }
  }

  // ------------------------------------------------------------ 작업 실행
  const LOG_MAX = 4000;          // 화면에 남길 줄 수. 넘으면 앞에서 버린다.

  function lineNode(line) {
    const span = document.createElement('span');
    if (line.startsWith('$ ')) span.className = 'cmd';
    else if (line.startsWith('!!')) span.className = 'err';
    else if (line.startsWith('== ')) span.className = line.includes('완료') ? 'ok' : 'err';
    else if (/^\s*\[PASS\]/.test(line)) span.className = 'ok';
    else if (/^\s*\[FAIL\]/.test(line)) span.className = 'err';
    else if (/^(TASK|PLAY)/.test(line)) span.className = 'task';
    else if (/failed=[1-9]|fatal:|ERROR/.test(line)) span.className = 'err';
    span.textContent = line + '\n';
    return span;
  }

  // 여러 줄을 **한 번에** 붙인다.
  //   전에는 줄마다 appendChild 하고 줄마다 scrollHeight 를 읽었다.
  //   scrollHeight 읽기는 그 자리에서 레이아웃을 강제한다 — terraform 이 수천 줄을
  //   쏟으면 그만큼 강제 레이아웃이 일어나 탭이 통째로 굳는다.
  //   이제 조각 하나를 fragment 로 모아 한 번 붙이고, 스크롤도 한 번만 건드린다.
  function paint(lines) {
    if (typeof lines === 'string') lines = [lines];
    if (!lines.length) return;
    const frag = document.createDocumentFragment();
    for (const l of lines) frag.appendChild(lineNode(l));
    log.appendChild(frag);
    while (log.childNodes.length > LOG_MAX) log.removeChild(log.firstChild);
    log.scrollTop = log.scrollHeight;
  }

  // 초 -> "1분 20초". 로그 옆에 계속 붙는 값이라 짧게 읽혀야 한다.
  function fmt(sec) {
    sec = Math.round(sec);
    return sec < 60 ? `${sec}초` : `${Math.floor(sec / 60)}분 ${sec % 60}초`;
  }

  // 경과 시간은 **브라우저가 1초마다 센다.** 서버 값만 쓰면 조용할 때 15초씩
  // 건너뛰고, 로그가 쏟아지는 동안에는 아예 멈춘 것처럼 보인다. 서버가 보내 줄 때는 그 값으로 시계를 맞춘다.
  let clock = null, t0 = 0, lastOut = 0, jobName = '';
  const NAME = { verify: '연결 확인' };

  function openLog(on) {
    consoleBox.hidden = false;
    consoleBox.classList.toggle('collapsed', !on);
    $('#togglelog').textContent = on ? '기록 접기' : '자세한 기록';
  }

  // 아무 작업도 걸리지 않은 채 끝난 경우. 이유를 화면 아래 줄에 그대로 적는다.
  function fail(msg) {
    openLog(false);
    consoleBox.className = 'console collapsed bad';
    jobinfo.textContent = msg;
  }

  function showElapsed() {
    const el = (Date.now() - t0) / 1000;
    const q = (Date.now() - lastOut) / 1000;
    jobinfo.textContent = `${jobName} 진행 중 · ${fmt(el)} 지났습니다`
      + (q > 20 ? ' · 아직 작업하고 있으니 기다려 주세요' : '');
  }

  function startClock() {
    t0 = lastOut = Date.now();
    clearInterval(clock);
    clock = setInterval(showElapsed, 1000);
    showElapsed();
  }

  function stopClock() { clearInterval(clock); clock = null; }

  function stream(jobId, name) {
    return new Promise(resolve => {
      if (es) es.close();
      jobName = name;
      log.textContent = '';
      openLog(false);
      consoleBox.className = 'console collapsed busy';
      startClock();
      es = new EventSource(`/jobs/${jobId}/stream`);
      es.onmessage = ev => { lastOut = Date.now(); paint(JSON.parse(ev.data)); };
      // 서버가 알려 주는 진짜 경과로 시계를 맞춘다. 새로고침해서 도중에 붙었거나
      // 브라우저가 절전으로 멈췄던 경우를 여기서 바로잡는다.
      es.addEventListener('tick', ev => {
        const d = JSON.parse(ev.data);
        t0 = Date.now() - d.elapsed * 1000;
        lastOut = Date.now() - d.quiet * 1000;
        showElapsed();
      });
      es.addEventListener('done', ev => {
        const d = JSON.parse(ev.data);
        stopClock();
        const good = d.status === 'ok';
        consoleBox.classList.remove('busy');
        consoleBox.classList.add(good ? 'good' : 'bad');
        jobinfo.textContent = good ? `${name} 완료 · ${fmt(d.elapsed)}`
          : `${name} 실패 · 아래 기록에서 빨간 줄을 확인하고, 해결되지 않으면 교육 담당자에게 알려 주세요`;
        if (!good) openLog(true);
        es.close(); es = null;
        resolve(d);
      });
      es.onerror = () => {
        stopClock();
        es.close(); es = null;
        fail('진행 상황을 받아 오지 못했습니다. 화면을 새로고침해 주세요.');
        resolve(null);
      };
    });
  }

  function lockActions(on) {
    $$('[data-run]').forEach(x => { x.disabled = on; });
  }

  async function run(action) {
    lockActions(true);
    try {
      const r = await fetch('/action', { method: 'POST', body: new URLSearchParams({ action }) });
      const j = await r.json();
      if (!r.ok) {
        fail(j.error || '시작하지 못했습니다');
        // Proxmox 문제라면 어디가 막혔는지 바로 띄운다.
        if (r.status === 503) window.pveHealth?.show(j.health);
        return;
      }
      const d = await stream(j.job_id, NAME[action] || action);
      if (d) openLog(true);             // 이 작업은 기록이 곧 결과다
    } catch (e) {
      fail('서버에 연결하지 못했습니다. 잠시 뒤 다시 눌러 주세요.');
    } finally { lockActions(false); }
  }

  // 로그 콘솔은 **index.html 에만** 있다. 설치·관리 화면에는 없다.
  //   가드 없이 만지면 그 줄에서 예외가 나고, 이 파일의 **나머지가 통째로 안 돈다** —
  //   아래 window.copyText 대입까지 못 가서 그 화면의 [복사] 가 죽는다.
  //   페이지마다 있는 것이 다르므로 여기서는 늘 있는지부터 본다.
  if (log && consoleBox) {
    $('#togglelog')?.addEventListener('click', () => openLog(consoleBox.classList.contains('collapsed')));
    $('#closelog')?.addEventListener('click', () => { consoleBox.hidden = true; });
  }
  document.addEventListener('keydown', e => {
    const m = $('#modal');
    if (e.key === 'Escape' && m && !m.hidden) $('#modal-cancel')?.click();
  });

  // 클립보드 복사. **HTTP 로 서비스하면 navigator.clipboard 가 아예 없다** —
  // 브라우저가 보안 컨텍스트(HTTPS·localhost)에서만 내주기 때문이다. 이 콘솔은
  // 사내 IP 의 8080 으로 뜨므로 해당되지 않는다. 그래서 [복사] 를 눌러도
  // TypeError 만 나고 화면에는 아무 일도 일어나지 않았다 — 계정 만들고 임시
  // 비밀번호를 복사하려던 관리자가 그걸 만났다.
  //
  // 셋을 차례로 시도한다. 마지막은 "직접 Ctrl+C 하세요" 라고 말하되,
  // 적어도 선택은 해 준다.
  async function copyText(text, el) {
    const say = (m) => {
      if (!el) return;
      const t0 = el.dataset.label || el.textContent;
      el.dataset.label = t0;
      el.textContent = m;
      setTimeout(() => { el.textContent = el.dataset.label; }, 1600);
    };
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        say('복사됨');
        return true;
      }
    } catch (e) { /* 아래로 */ }
    // execCommand 는 지원이 끊겨 가지만 HTTP 에서도 아직 동작한다.
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0';
      document.body.appendChild(ta);
      ta.select();
      ta.setSelectionRange(0, ta.value.length);
      const ok = document.execCommand('copy');
      document.body.removeChild(ta);
      if (ok) { say('복사됨'); return true; }
    } catch (e) { /* 아래로 */ }
    // 둘 다 막혔다. 값을 골라 놓고 사람이 복사하게 한다.
    const src = el && el.closest('.pwbox') ? el.closest('.pwbox').querySelector('[data-pw]') : null;
    if (src) {
      // 가려 둔 상태라면 값을 드러낸다. 안 그러면 점만 선택된다.
      src.textContent = text;
      const r = document.createRange();
      r.selectNodeContents(src);
      const s = window.getSelection();
      s.removeAllRanges(); s.addRange(r);
    }
    say('Ctrl+C 로 복사');
    return false;
  }
  window.copyText = copyText;
  window.confirmAction = confirmAction;
  window.dropSheet = () => { const had = !!sheet; hideSheet(); return had; };

  bind();
  if (pages().length) {
    note(false);
    saveReading();
    if ($('#resumed')) $('#resumed').hidden = !curPage();
  }
})();
