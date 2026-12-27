// 화면 공통 동작: 등장 효과, 숫자 세기, 진행 막대, 모달, 서버 요청
document.documentElement.classList.add('js');
const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;
const won = (value) => Math.round(value).toLocaleString('ko-KR');

if (window.Chart) {
    Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
    Chart.defaults.animation = reduceMotion ? false : { duration: 900, easing: 'easeOutQuart' };
    Chart.defaults.elements.bar.borderRadius = 4;
    Chart.defaults.plugins.legend.labels.usePointStyle = true;
    Chart.defaults.plugins.tooltip.padding = 10;
    Chart.defaults.plugins.tooltip.cornerRadius = 6;
}

/** 숫자를 from에서 to까지 올리며 보여 준다. */
function countTo(element, to, format = won) {
    const from = Number(element.dataset.now ?? 0);
    element.dataset.now = to;
    cancelAnimationFrame(element.frame);
    if (reduceMotion || from === to) { element.textContent = format(to); return; }
    const start = performance.now();
    const step = (now) => {
        const t = Math.min(1, (now - start) / 800);
        element.textContent = format(from + (to - from) * (1 - (1 - t) ** 4));
        if (t < 1) element.frame = requestAnimationFrame(step);
    };
    element.frame = requestAnimationFrame(step);
}

const revealObserver = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        revealObserver.unobserve(entry.target);
        entry.target.classList.add('shown');
        entry.target.querySelectorAll('[data-count]').forEach((el) => countTo(el, Number(el.dataset.count)));
        entry.target.querySelectorAll('[data-width]').forEach((el) => { el.style.width = `${el.dataset.width}%`; });
    });
}, { threshold: 0.08 });
document.querySelectorAll('.reveal').forEach((el) => {
    const order = [...el.parentElement.children].filter((c) => c.classList.contains('reveal')).indexOf(el);
    el.style.setProperty('--delay', `${Math.min(order, 4) * 0.08}s`);
    revealObserver.observe(el);
});

const modal = (() => {
    const root = document.getElementById('detailModal');
    if (!root) return null;
    const title = root.querySelector('h2'), body = root.querySelector('.modal-body');
    let opener = null;
    const close = () => { root.classList.remove('open'); opener?.focus?.(); };
    root.querySelector('.close-button').addEventListener('click', close);
    root.addEventListener('click', (e) => { if (e.target === root) close(); });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });
    const set = (heading, text, loading = false) => {
        title.textContent = heading;
        body.textContent = text;
        body.classList.toggle('skeleton', loading);
    };
    return {
        set,
        open(heading, text, loading) {
            opener = document.activeElement;
            set(heading, text, loading);
            root.classList.add('open');
            root.querySelector('.close-button').focus();
        },
    };
})();

/** JSON을 주고받는다. 실패하면 서버가 보낸 안내 문구로 예외를 낸다. */
async function requestJSON(url, data) {
    const options = data === undefined ? {} : data instanceof FormData
        ? { method: 'POST', body: data }
        : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) };
    const response = await fetch(url, options);
    if (response.redirected || !response.headers.get('content-type')?.includes('json')) throw new Error('로그인이 풀렸거나 서버에 문제가 있습니다. 새로고침해주세요.');
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || body.reply || body.analysis || body.comment || '요청을 처리하지 못했습니다.');
    return body;
}

/** 리포트의 AI 문장을 나중에 채운다. */
async function loadComment(element, data) {
    try {
        element.textContent = (await requestJSON('/api/report_comment', data)).comment;
    } catch (error) {
        element.textContent = error.message;
    }
    element.classList.remove('skeleton');
    element.style.whiteSpace = 'pre-line';
}

function debounce(fn, wait = 250) {
    let timer;
    return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), wait); };
}
