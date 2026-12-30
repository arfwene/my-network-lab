/* 실습 랩의 상태와 남은 시간. 모든 화면에서 돈다.
   만료가 가까우면 화면 위에 띠를 띄우고, 다른 탭을 보고 있으면 탭 제목 · 소리 · 브라우저 알림으로 부른다. */
(() => {
  const box = document.getElementById('labdata');
  if (!box) return;
  const $ = (s, r = document) => r.querySelector(s);
  let S = JSON.parse(box.textContent), deadline = Date.now() + (S.left || 0) * 1000;
  let poll = null, said = null, ending = false;

  const left = () => Math.max(0, deadline - Date.now());
  const human = ms => {
    const m = Math.ceil(ms / 60000), h = Math.floor(m / 60);
    return [h && `${h}시간`, m % 60 && `${m % 60}분`].filter(Boolean).join(' ');
  };
  const live = () => S.status === 'ready';
  const esc = s => { const d = document.createElement('i'); d.textContent = s; return d.innerHTML; };

  // ------------------------------------------------------------ 서버에 묻기
  function take(v) {
    const was = S.status;
    S = v;
    if (v.left !== undefined) deadline = Date.now() + v.left * 1000;
    if (was === 'ready' && ['deleting', 'none'].includes(v.status) && !ending)
      say('실습 시간이 끝나 실습 환경을 지웠습니다. 진도와 퀴즈 기록은 남아 있습니다.', 'warn', true);
    if (was !== 'ready' && v.status === 'ready') {
      ending = false;
      if (was === 'creating') { said = null; call('실습 환경이 준비됐습니다', '이제 터미널을 열 수 있습니다.', 'ready'); }
    }
    draw();
    document.dispatchEvent(new Event('labchange'));
  }
  async function ask() {
    clearTimeout(poll);
    try {
      const r = await fetch('/lab/state');
      if (r.ok) take(await r.json());
    } catch (e) { /* 콘솔이 잠깐 안 떠 있어도 다음에 다시 묻는다 */ }
    next();
  }
  function next() {
    clearTimeout(poll);
    poll = setTimeout(ask, S.status === 'creating' || live() && left() < 3000 ? 2500 : live() ? 20000 : 60000);
  }
  async function send(op, data = {}) {
    try {
      const r = await fetch(`/lab/${op}`, { method: 'POST', body: new URLSearchParams(data) });
      const j = await r.json();
      if (r.ok) { said = null; take(j); } else say(j.error, 'bad');
    } catch (e) { say('콘솔에 연결하지 못했습니다. 잠시 뒤 다시 눌러 주세요.', 'bad'); }
    next();
  }

  // ------------------------------------------------------------ 그리기
  function say(text, level, stay) {
    said = { text, level };
    if (!stay) { const me = said; setTimeout(() => { if (said === me) { said = null; draw(); } }, 9000); }
    draw();
  }
  const soon = () => live() && left() > 0 && left() <= S.warn * 60000;

  function put(el, html, cls) {           // 바뀐 것이 없으면 그대로 둔다. 누르려던 단추가 새로 그려지지 않는다
    if (!el || el._html === html && el._cls === cls) return;
    el._html = html; el._cls = cls;
    el.innerHTML = html;
    el.className = cls;
  }
  function draw() {
    const bar = $('#labbar');
    if (soon()) {
      put(bar, `<p><b>${human(left())} 뒤 실습 환경이 지워집니다.</b> 장비에 직접 넣은 설정이 사라집니다. 진도와 퀴즈 기록은 남습니다.</p>
        <button type="button" class="btn primary" data-lab="extend">${S.hours}시간으로 연장</button>`, left() <= 600000 ? 'labbar bad' : 'labbar warn');
    } else if (said) {
      put(bar, `<p>${esc(said.text)}</p><button type="button" class="btn" data-lab="hush">닫기</button>`, 'labbar ' + said.level);
    }
    bar.hidden = !soon() && !said;

    const btn = $('#termbtn small');
    if (btn) btn.textContent = live() ? human(left()) : S.status === 'creating' ? '준비 중' : '';

    drawCard();
    drawPrep();
    icon(soon());
  }

  const doing = () => {
    if (S.status === 'creating') return { config: '장비에 설정을 올리고 있습니다', power: '이 코스에 필요한 장비를 켜고 있습니다' }[S.step] || '가상 장비를 만들고 있습니다';
    return '';
  };
  const bar = () => S.step !== 'make' ? '<span class="pbar go"><i></i></span>'
    : `<span class="pbar"><i style="width:${S.pct || 3}%"></i></span>`;

  function drawCard() {
    const el = $('#labcard');
    if (!el) return;
    const t = {
      none: '<p class="labline"><span class="dot off"></span>시작하지 않았습니다</p>',
      creating: `<p class="labline busy"><span class="dot"></span>${doing()}</p>`,
      ready: `<p class="labline"><span class="dot ok"></span><b>${human(left())}</b> 남았습니다</p>`,
      failed: `<p class="labline"><span class="dot bad"></span>준비하지 못했습니다</p>`
    }[S.status] || '';
    put(el, t + (S.status === 'ready' ? `
      <button type="button" class="btn block primary" data-lab="term">터미널 열기</button>
      ${S.fw ? '<a class="btn block" href="/firewall" target="fw">방화벽 화면 열기</a>' : ''}
      <button type="button" class="btn block" data-lab="start">시작 상태로 맞추기</button>
      <p class="note">장비를 이 단원의 시작 상태로 맞춥니다. 처음부터 다시 하고 싶을 때도 누르세요.</p>
      <div class="row"><button type="button" class="btn" data-lab="extend">연장</button>
        <button type="button" class="btn danger" data-lab="end">실습 끝내기</button></div>` : ''), '');
  }

  const unit = () => ($('.tabs') || $('#labprep')).dataset;      // 지금 화면이 쓰는 단원
  function drawPrep() {
    const el = $('#labprep');
    if (!el) return;
    const fit = S.status === 'ready' && ('any' in el.dataset || S.stage === unit().stage);
    el.hidden = fit;
    if (fit) return;
    const H = {
      none: ['실습 환경을 시작해 주세요', `이 코스에 필요한 가상 장비를 만듭니다. 몇 분 걸리니 그동안 교재 앞부분을 읽어 두세요. 준비되고 ${S.hours}시간 뒤 자동으로 지워지며, 더 필요하면 연장할 수 있습니다.`, '실습 시작'],
      failed: ['실습 환경을 준비하지 못했습니다', esc(S.note || '') + '. 다시 눌러도 안 되면 교육 담당자에게 알려 주세요.', '다시 시도'],
      ready: ['장비를 이 단원에 맞춰 주세요', '지금은 다른 단원의 상태입니다. 맞추면 장비에 직접 넣은 설정은 지워집니다.', '시작 상태로 맞추기']
    }[S.status];
    if (H) put(el, `<div><b>${H[0]}</b><p>${H[1]}</p></div><button type="button" class="btn primary" data-lab="start">${H[2]}</button>`, 'prep');
    else put(el, `<div class="wide"><b>${doing()}</b><p>${{ config: '1 ~ 3분 걸립니다.', power: '2 ~ 4분 걸립니다.' }[S.step] || '몇 분 걸립니다.'} 다른 페이지로 가도 계속 진행됩니다.</p>${bar()}</div>`, 'prep');
  }

  // ------------------------------------------------------------ 다른 탭을 보고 있을 때 부르기
  let title = document.title, blink = null, audio = null;
  addEventListener('pointerdown', () => { try { audio ||= new AudioContext(); } catch (e) {} }, { once: true });
  function beep() {
    if (!audio) return;
    [0, .22].forEach((at, i) => {
      const o = audio.createOscillator(), g = audio.createGain(), t = audio.currentTime + at;
      o.frequency.value = i ? 880 : 660;
      g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(.12, t + .02); g.gain.exponentialRampToValueAtTime(.001, t + .2);
      o.connect(g).connect(audio.destination); o.start(t); o.stop(t + .21);
    });
  }
  function calm() { if (blink) { clearInterval(blink); blink = null; document.title = title; } }
  function call(head, text, tag) {
    if (!document.hidden) return;
    calm();
    title = document.title;
    let on = false;
    blink = setInterval(() => { on = !on; document.title = on ? `● ${head}` : title; }, 1000);
    // 같은 알림을 탭마다 울리지 않는다.
    const key = 'labcall', stamp = `${tag}:${S.lab}:${Math.round(deadline / 60000)}`;
    try { if (localStorage.getItem(key) === stamp) return; localStorage.setItem(key, stamp); } catch (e) {}
    beep();
    // 브라우저 알림은 HTTPS 로 연 콘솔에서만 쓸 수 있다.
    if (window.isSecureContext && 'Notification' in window && Notification.permission === 'granted') {
      const n = new Notification(head, { body: text, tag: 'my-network-lab' });
      n.onclick = () => { window.focus(); n.close(); };
    }
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) { calm(); ask(); } });

  function icon(on) {
    let l = $('link[rel=icon]');
    if (!l) { l = document.createElement('link'); l.rel = 'icon'; document.head.append(l); }
    const c = on ? '%23ee0000' : '%23171717';
    const href = `data:image/svg+xml,<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="7" fill="${c}"/><path d="M8 11l6 5-6 5M16 22h8" fill="none" stroke="white" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
    if (l.getAttribute('href') !== href) l.href = href;
  }

  let before = left();
  setInterval(() => {
    const now = left();
    if (live()) for (const m of [S.warn, 10, 5]) {
      if (before > m * 60000 && now <= m * 60000)
        call(`${human(m * 60000)} 뒤 실습이 끝납니다`, '더 하려면 콘솔에서 [연장] 을 눌러 주세요.', `left${m}`);
    }
    if (live() && !now && before) ask();
    before = now;
    draw();
  }, 1000);

  // ------------------------------------------------------------ 단추
  document.addEventListener('click', async e => {
    const op = e.target.closest('[data-lab]')?.dataset.lab;
    if (!op) return;
    if (op === 'hush') { said = null; draw(); }
    if (op === 'term') window.openTerm();
    if (op === 'extend') send('extend');
    if (op === 'start') {
      if (S.status === 'ready' && !await window.confirmAction('reset')) return;
      if (window.isSecureContext && 'Notification' in window && Notification.permission === 'default') Notification.requestPermission();
      send('start', { module: unit().module });
    }
    if (op === 'end' && await window.confirmAction('end')) { ending = true; send('end'); }
  });

  window.lab = { get state() { return S; }, draw };
  draw();
  next();
})();
