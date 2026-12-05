/* Court replay for the NBA match page (NBA replay plan R2–R4, 2026-12-05).
 *
 * Data: <script type="application/json" data-nm-replay> from nba_replay.build:
 *   events[] with k (kind), d (detail), q, c (clock left), sc/sa (estimated
 *   shot clock at / after the play), x/y (feet on a 94 x 50 court, away team
 *   attacking the left basket), who/ast/blk/stl/in/out (athlete ids), h/a
 *   (score), tf (team fouls), tl (timeouts left), on (lineups), w (seconds
 *   since tip-off, real time), txt.
 *
 * What is real: the play, its spot, the players, the clocks and the score.
 * What is ours: movement between plays, the assist pass line and the shot
 * clock (estimated; replay only, owner decision D3).
 */
(function () {
    'use strict';
    const root = document.getElementById('nm-replay');
    if (!root) return;

    const REDUCED = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const RIM = { away: [5.25, 25], home: [88.75, 25] };      // the basket each side attacks
    const QUICK = {                                           // seconds per play, "skip the dead time"
        shot: 2.0, three: 2.7, dunk: 2.5, ft: 1.35, reb: 0.85, to: 1.5, foul: 1.5, card: 2.8, timeout: 3.0,
        sub: 0.6, jump: 2.8, review: 2.6, violation: 1.6, qend: 4.5, end: 7, eject: 2.6, other: 1.0,
    };
    const SPEEDS = [['quick', 'Quick'], [1, '1×'], [4, '4×'], [16, '16×']];

    let data = null, events = [], players = {}, teams = {};
    let idx = 0, playing = false, speed = 'quick', slotStart = 0, slotDur = 1, raf = 0;
    let live = root.dataset.live === '1', following = live;
    let muted = localStorage.getItem('nmReplayMute') === '1' || live;
    let built = false;
    let ten = localStorage.getItem('nmReplayTen') === '1';     // All ten (illustrative), owner decision E1: off by default

    // ── Helpers ─────────────────────────────────────────────────────────
    const h = (tag, cls, html) => { const n = document.createElement(tag); if (cls) n.className = cls; if (html != null) n.innerHTML = html; return n; };
    const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    const pct = (x, y) => ({ left: `${(x + 3)}%`, top: `${((y + 3) / 56) * 100}%` });
    const place = (node, x, y) => { const p = pct(x, y); node.style.left = p.left; node.style.top = p.top; };
    // Re-aim a moving marker. Freeze it where it is first: if only one axis gets a new target,
    // browsers keep the old (slow) transition running on the other one.
    // Running speeds, feet a second on average (a sprint peaks a little higher).
    const runSpeed = () => (speed === 'quick' ? 22 : 18);
    const RUN_EASE = 'cubic-bezier(.4, .1, .6, .9)';      // gentle start and finish, no mid-run spike
    const runTime = d => Math.round(250 + d / runSpeed() * 1000);
    // Web Animations: always starts from where the marker really is (CSS transitions could
    // skip to the end when re-aimed mid-flight, which made players teleport).
    const halt = node => {
        const cs = getComputedStyle(node);
        const from = { left: cs.left, top: cs.top };
        node.getAnimations().forEach(a => a.cancel());
        node.style.transition = 'none';
        return from;
    };
    const retarget = (node, x, y, ms, easing) => {
        const from = halt(node);
        place(node, x, y);
        if (!ms || REDUCED) return;
        node.animate([from, { left: node.style.left, top: node.style.top }], { duration: ms, easing: easing || RUN_EASE });
    };
    const fmtClock = s => {
        s = Math.max(0, s);
        if (s < 60) return s.toFixed(1);
        const m = Math.floor(s / 60), r = Math.floor(s % 60);
        return `${m}:${String(r).padStart(2, '0')}`;
    };
    const qLabel = q => (q <= 4 ? `Q${q}` : (q === 5 ? 'OT' : `OT${q - 4}`));
    const qName = q => (q <= 4 ? ['1st', '2nd', '3rd', '4th'][q - 1] + ' quarter' : (q === 5 ? 'overtime' : `overtime ${q - 4}`));
    const colour = side => (teams[side] && teams[side].colour) || (side === 'home' ? '#1d428a' : '#c8102e');
    const other = side => (side === 'home' ? 'away' : 'home');
    const player = id => players[id] || null;
    const shortName = id => (player(id) ? player(id).n : '');
    const ordinal = n => n + (['th', 'st', 'nd', 'rd'][(n % 100 - 20) % 10] || ['th', 'st', 'nd', 'rd'][n % 100] || 'th');

    // ── Sound (Web Audio, no files; owner decision D5) ─────────────────
    const sfx = (() => {
        let ctx = null;
        const on = () => {
            if (muted) return null;
            if (!ctx) { try { ctx = new (window.AudioContext || window.webkitAudioContext)(); } catch (e) { return null; } }
            if (ctx.state === 'suspended') ctx.resume();
            return ctx;
        };
        const noise = (c, secs) => {
            const buf = c.createBuffer(1, Math.floor(c.sampleRate * secs), c.sampleRate);
            const d = buf.getChannelData(0);
            for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
            const src = c.createBufferSource(); src.buffer = buf; return src;
        };
        const env = (c, node, peak, attack, hold, release) => {
            const g = c.createGain(), t = c.currentTime;
            g.gain.setValueAtTime(0.0001, t);
            g.gain.exponentialRampToValueAtTime(peak, t + attack);
            g.gain.setValueAtTime(peak, t + attack + hold);
            g.gain.exponentialRampToValueAtTime(0.0001, t + attack + hold + release);
            node.connect(g); g.connect(c.destination);
            return t + attack + hold + release;
        };
        const tone = (c, type, freq, peak, attack, hold, release, slideTo) => {
            const o = c.createOscillator(); o.type = type; o.frequency.setValueAtTime(freq, c.currentTime);
            if (slideTo) o.frequency.exponentialRampToValueAtTime(slideTo, c.currentTime + attack + hold + release);
            const end = env(c, o, peak, attack, hold, release); o.start(); o.stop(end + 0.05); return o;
        };
        return {
            swish() { const c = on(); if (!c) return; const n = noise(c, 0.5), f = c.createBiquadFilter(); f.type = 'bandpass'; f.frequency.value = 3200; f.Q.value = 0.8; n.connect(f); env(c, f, 0.35, 0.02, 0.06, 0.3); n.start(); },
            clang() { const c = on(); if (!c) return; tone(c, 'square', 620, 0.08, 0.005, 0.02, 0.35); tone(c, 'triangle', 933, 0.1, 0.005, 0.02, 0.45); },
            whistle() { const c = on(); if (!c) return; const o = tone(c, 'sine', 2900, 0.12, 0.02, 0.32, 0.08); const lfo = c.createOscillator(), g = c.createGain(); lfo.frequency.value = 38; g.gain.value = 90; lfo.connect(g); g.connect(o.frequency); lfo.start(); lfo.stop(c.currentTime + 0.5); },
            horn() {            // the end-of-quarter horn: a loud, slightly rough chord
                const c = on(); if (!c) return;
                [[233, 'sawtooth', 0.1], [294, 'square', 0.05], [349, 'sawtooth', 0.06], [117, 'square', 0.05]].forEach(([f, type, peak]) => tone(c, type, f, peak, 0.03, 1.5, 0.3));
            },
            buzzer() { const c = on(); if (!c) return; tone(c, 'sawtooth', 196, 0.12, 0.01, 0.9, 0.15); tone(c, 'sawtooth', 199, 0.08, 0.01, 0.9, 0.15); },
            roar() { const c = on(); if (!c) return; const n = noise(c, 1.8), f = c.createBiquadFilter(); f.type = 'bandpass'; f.frequency.value = 900; f.Q.value = 0.6; n.connect(f); env(c, f, 0.22, 0.25, 0.6, 0.9); n.start(); },
            thud() { const c = on(); if (!c) return; tone(c, 'sine', 120, 0.3, 0.005, 0.04, 0.25, 60); },
            pop() { const c = on(); if (!c) return; tone(c, 'triangle', 880, 0.06, 0.005, 0.03, 0.12, 1320); },
        };
    })();

    // ── Build the stage once ───────────────────────────────────────────
    function build() {
        if (built) return;
        built = true;
        root.innerHTML = '';
        const board = h('div', 'rp-board');
        board.innerHTML = `
          <div class="rp-team rp-team-away"><img alt="" class="rp-crest" data-crest="away"><b data-code="away"></b><strong data-score="away">0</strong></div>
          <div class="rp-mid"><span class="rp-q" data-q>Q1</span><span class="rp-clock" data-clock>12:00</span><span class="rp-live" hidden>LIVE</span></div>
          <div class="rp-team rp-team-home"><strong data-score="home">0</strong><b data-code="home"></b><img alt="" class="rp-crest" data-crest="home"></div>
          <div class="rp-meta rp-meta-away"><span data-fouls="away"></span><span class="rp-tos" data-tos="away"></span></div>
          <div class="rp-meta rp-meta-home"><span class="rp-tos" data-tos="home"></span><span data-fouls="home"></span></div>`;
        root.append(board);

        const benches = h('div', 'rp-benches');
        benches.innerHTML = '<div class="rp-bench" data-bench="away"></div><div class="rp-bench" data-bench="home"></div>';
        root.append(benches);

        const stage = h('div', 'rp-stage');
        const courtSvg = document.querySelector('.nm-court svg');
        if (courtSvg) {
            const svg = courtSvg.cloneNode(true);
            svg.querySelectorAll('.nm-shot-layer, title').forEach(n => n.remove());
            svg.removeAttribute('aria-label'); svg.setAttribute('aria-hidden', 'true'); svg.classList.add('rp-court');
            svg.querySelectorAll('[id]').forEach(n => { n.id = 'rp-' + n.id; });
            svg.innerHTML = svg.innerHTML.replace(/url\(#/g, 'url(#rp-');
            const lines = document.createElementNS('http://www.w3.org/2000/svg', 'g');
            lines.setAttribute('class', 'rp-lines');
            svg.append(lines);
            stage.append(svg);
        }
        stage.append(h('div', 'rp-ten'));
        stage.append(h('div', 'rp-layer'));
        const ball = h('div', 'rp-ball', `<svg viewBox="0 0 32 32" aria-hidden="true">
            <defs><radialGradient id="rp-ball-g" cx=".35" cy=".3" r=".8"><stop offset="0" stop-color="#ffb35c"/><stop offset=".55" stop-color="#e8691c"/><stop offset="1" stop-color="#a5400c"/></radialGradient></defs>
            <circle cx="16" cy="16" r="14.5" fill="url(#rp-ball-g)" stroke="#2b1204" stroke-width="1.6"/>
            <g fill="none" stroke="#2b1204" stroke-width="1.5" stroke-linecap="round">
              <path d="M16 1.5 V30.5"/><path d="M1.5 16 H30.5"/>
              <path d="M6 4.6 C11 9.5 11 22.5 6 27.4"/><path d="M26 4.6 C21 9.5 21 22.5 26 27.4"/>
            </g></svg>`);
        stage.append(ball);
        stage.append(h('div', 'rp-outro'));
        stage.append(h('div', 'rp-fx'));
        stage.append(h('div', 'rp-card', ''));
        const big = h('button', 'rp-bigplay', '<i class="ti ti-player-play" aria-hidden="true"></i><span>Play the game</span>');
        big.type = 'button';
        big.addEventListener('click', () => { big.hidden = true; play(); });
        stage.append(big);
        root.append(stage);

        const cap = h('div', 'rp-caption');
        cap.setAttribute('aria-live', 'polite');
        cap.innerHTML = '<span class="rp-cap-face"></span><p class="rp-cap-text"></p><span class="rp-cap-score"></span>';
        root.append(cap);

        // The shot clock is the player (owner decision D3).
        const deck = h('div', 'rp-deck');
        deck.innerHTML = `
          <div class="rp-shotclock" role="group" aria-label="Replay controls">
            <button type="button" data-act="prevq" aria-label="Previous quarter"><i class="ti ti-player-skip-back" aria-hidden="true"></i></button>
            <button type="button" data-act="back" aria-label="Back one play"><i class="ti ti-player-track-prev" aria-hidden="true"></i></button>
            <div class="rp-sc"><span class="rp-sc-n" data-sc>24</span><small>shot clock · est.</small></div>
            <button type="button" data-act="play" class="rp-pp" aria-label="Play"><i class="ti ti-player-play" aria-hidden="true"></i></button>
            <button type="button" data-act="fwd" aria-label="Forward one play"><i class="ti ti-player-track-next" aria-hidden="true"></i></button>
            <button type="button" data-act="nextq" aria-label="Next quarter"><i class="ti ti-player-skip-forward" aria-hidden="true"></i></button>
          </div>
          <div class="rp-opts">
            <div class="rp-speed rp-mode" role="group" aria-label="Who is on the court"><button type="button" data-ten="0"${ten ? '' : ' class="is-on"'}>Players in the play</button><button type="button" data-ten="1"${ten ? ' class="is-on"' : ''}>All ten <small>(illustrative)</small></button></div>
            <div class="rp-speed" role="group" aria-label="Speed">${SPEEDS.map(([v, l]) => `<button type="button" data-speed="${v}"${v === speed ? ' class="is-on"' : ''}>${l}</button>`).join('')}</div>
            <button type="button" class="rp-mute" data-act="mute"></button>
            <button type="button" class="rp-golive" data-act="golive" hidden><span class="hb-pulse" aria-hidden="true"></span>Back to live</button>
          </div>
          <div class="rp-scrub"><div class="rp-qmarks"></div><input type="range" min="0" max="0" value="0" step="1" aria-label="Replay position"></div>`;
        root.append(deck);
        root.append(h('div', 'rp-breaks'));

        deck.addEventListener('click', ev => {
            const b = ev.target.closest('button');
            if (!b) return;
            if (b.dataset.ten) {
                ten = b.dataset.ten === '1';
                localStorage.setItem('nmReplayTen', ten ? '1' : '0');
                deck.querySelectorAll('[data-ten]').forEach(x => x.classList.toggle('is-on', x === b));
                root.classList.toggle('is-ten', ten);
                drawNote();
                show(idx, false);
                return;
            }
            if (b.dataset.speed) {
                speed = b.dataset.speed === 'quick' ? 'quick' : Number(b.dataset.speed);
                deck.querySelectorAll('[data-speed]').forEach(x => x.classList.toggle('is-on', x === b));
                if (playing) startSlot();
                return;
            }
            const act = b.dataset.act;
            if (act === 'play') toggle();
            else if (act === 'back') { pause(); seek(idx - 1, true); }
            else if (act === 'fwd') { pause(); seek(idx + 1, true); }
            else if (act === 'prevq') { pause(); seek(quarterStart(idx, -1), false); }
            else if (act === 'nextq') { pause(); seek(quarterStart(idx, +1), false); }
            else if (act === 'mute') { muted = !muted; localStorage.setItem('nmReplayMute', muted ? '1' : '0'); drawMute(); }
            else if (act === 'golive') { following = true; seek(events.length - 1, true); b.hidden = true; }
        });
        const range = deck.querySelector('input[type=range]');
        range.addEventListener('input', () => { pause(); following = false; seek(Number(range.value), false); });
        root.addEventListener('keydown', ev => {
            if (ev.target.closest('input, select, textarea')) return;
            if (ev.key === ' ') { ev.preventDefault(); toggle(); }
            else if (ev.key === 'ArrowRight') { pause(); seek(idx + 1, true); }
            else if (ev.key === 'ArrowLeft') { pause(); seek(idx - 1, true); }
        });
        root.tabIndex = 0;
        root.classList.toggle('is-ten', ten);
        drawNote();
        root.classList.toggle('is-live', live);   // no shot clock live (owner decision D3)
        drawMute();
    }

    function drawMute() {
        const b = root.querySelector('.rp-mute');
        if (b) {
            b.innerHTML = muted ? '<i class="ti ti-volume-off" aria-hidden="true"></i>Sound off' : '<i class="ti ti-volume" aria-hidden="true"></i>Sound on';
            b.setAttribute('aria-pressed', muted ? 'false' : 'true');
        }
    }

    // ── Data in ────────────────────────────────────────────────────────
    function read() {
        const node = document.querySelector('[data-nm-replay]');
        if (!node) return null;
        try { return JSON.parse(node.textContent); } catch (e) { return null; }
    }

    function load(d) {
        data = d; events = d.events || []; players = d.players || {}; teams = d.teams || {};
        for (const side of ['away', 'home']) {
            root.style.setProperty(side === 'away' ? '--ac' : '--hc', colour(side));
            const code = root.querySelector(`[data-code="${side}"]`);
            if (code) code.textContent = (teams[side] || {}).code || '';
        }
        crests();
        const range = root.querySelector('.rp-scrub input');
        range.max = Math.max(0, events.length - 1);
        marks();
        breaks();
    }

    function crests() {
        // NBA.com team ids are what our logo files use; read them from the shot section's crest images.
        for (const side of ['away', 'home']) {
            const img = root.querySelector(`[data-crest="${side}"]`);
            const src = document.querySelector(`.nm-zone-team:nth-child(${side === 'away' ? 1 : 2}) img`);
            if (img && src) img.src = src.src; else if (img) img.remove();
        }
    }

    function marks() {
        const box = root.querySelector('.rp-qmarks');
        if (!box || !events.length) return;
        box.innerHTML = '';
        let lastQ = null;
        events.forEach((e, i) => {
            if (e.q !== lastQ) {
                lastQ = e.q;
                const m = h('span', 'rp-qmark', qLabel(e.q));
                m.style.left = `${(i / Math.max(1, events.length - 1)) * 100}%`;
                box.append(m);
            }
            if (e.k === 'shot' && e.m && e.th) {
                const dot = h('span', 'rp-tick');
                dot.style.left = `${(i / Math.max(1, events.length - 1)) * 100}%`;
                dot.style.background = colour(e.sd);
                box.append(dot);
            }
        });
    }

    // Quarter-break replay buttons (owner decision D4): one per finished quarter.
    function breaks() {
        const box = root.querySelector('.rp-breaks');
        if (!box) return;
        box.innerHTML = '';
        const ends = events.map((e, i) => [e, i]).filter(([e]) => e.k === 'qend');
        if (!ends.length) return;
        box.append(h('span', 'rp-breaks-label', 'Watch a quarter back'));
        ends.forEach(([e]) => {
            const b = h('button', 'rp-qbtn', `<i class="ti ti-player-play" aria-hidden="true"></i>${qLabel(e.q)}`);
            b.type = 'button';
            b.addEventListener('click', () => { following = false; seek(quarterIndex(e.q), false); play(); });
            box.append(b);
        });
    }

    const quarterIndex = q => Math.max(0, events.findIndex(e => e.q === q));
    function quarterStart(i, dir) {
        const q = (events[i] || events[0]).q;
        if (dir < 0) {
            const start = quarterIndex(q);
            return i > start + 2 ? start : quarterIndex(Math.max(1, q - 1));
        }
        const next = events.findIndex(e => e.q === q + 1);
        return next < 0 ? events.length - 1 : next;
    }

    // ── State at one play (stateless, so seeking is free) ──────────────
    function lineupAt(i) {
        for (let j = i; j >= 0; j--) if (events[j].on) return events[j].on;
        return { away: [], home: [] };
    }
    function pointsUpTo(i) {
        const pts = {};
        for (let j = 0; j <= i; j++) {
            const e = events[j];
            if ((e.k === 'shot' || e.k === 'ft') && e.m && e.who && e.who[0]) pts[e.who[0]] = (pts[e.who[0]] || 0) + (e.v || 0);
        }
        return pts;
    }
    function topScorer(pts, side) {
        let best = null;
        for (const [id, n] of Object.entries(pts)) if (player(id) && player(id).sd === side && (!best || n > best[1])) best = [id, n];
        return best;
    }

    function drawBoard(e, clockLeft, shotLeft) {
        root.querySelector('[data-score="away"]').textContent = e.a;
        root.querySelector('[data-score="home"]').textContent = e.h;
        root.querySelector('[data-q]').textContent = qLabel(e.q);
        root.querySelector('[data-clock]').textContent = fmtClock(clockLeft);
        ['away', 'home'].forEach((side, k) => {
            const f = e.tf[k];
            const fouls = root.querySelector(`[data-fouls="${side}"]`);
            fouls.textContent = f >= 5 ? `BONUS · ${f} fouls` : `${f} team foul${f === 1 ? '' : 's'}`;
            fouls.classList.toggle('is-bonus', f >= 5);
            const tos = root.querySelector(`[data-tos="${side}"]`);
            tos.innerHTML = Array.from({ length: 7 }, (_, n) => `<i class="${n < e.tl[k] ? 'is-left' : ''}"></i>`).join('');
            tos.title = `${e.tl[k]} timeouts left`;
        });
        const sc = root.querySelector('[data-sc]');
        const off = shotLeft == null || shotLeft > clockLeft + 0.05;
        sc.textContent = off ? '—' : (shotLeft < 5 ? shotLeft.toFixed(1) : Math.ceil(shotLeft - 0.001));
        sc.classList.toggle('is-low', !off && shotLeft < 5);
    }

    function drawBenches(i, involved) {
        const on = lineupAt(i);
        for (const side of ['away', 'home']) {
            const bench = root.querySelector(`[data-bench="${side}"]`);
            const ids = on[side] || [];
            const key = ids.join(',');
            if (bench.dataset.key !== key) {
                const before = (bench.dataset.key || '').split(',');
                bench.dataset.key = key;
                bench.innerHTML = ids.map(id => chipHtml(id, side, !before.includes(id) && before.length > 1 ? ' is-new' : '')).join('');
            }
            bench.querySelectorAll('.rp-chip').forEach(c => c.classList.toggle('is-in-play', involved.has(c.dataset.id)));
        }
    }

    function chipHtml(id, side, extra) {
        const p = player(id) || {};
        const face = p.h ? `<img src="${esc(p.h)}" alt="" loading="lazy">` : `<span class="rp-jersey">${esc(p.j || '')}</span>`;
        return `<span class="rp-chip${extra || ''}" data-id="${esc(id)}" style="--tc:${colour(side || p.sd)}" title="${esc(p.f || '')}">${face}<em>${esc(p.n || '')}</em></span>`;
    }

    function drawCaption(e, prev) {
        const cap = root.querySelector('.rp-caption');
        const main = (e.who && e.who[0]) || e.in || '';
        cap.querySelector('.rp-cap-face').innerHTML = main ? chipHtml(main, player(main) ? player(main).sd : e.sd, ' is-cap') : '';
        cap.querySelector('.rp-cap-text').textContent = e.txt || '';
        const gained = prev ? (e.h - prev.h) + (e.a - prev.a) : 0;
        cap.querySelector('.rp-cap-score').innerHTML = gained > 0 ? `<b style="background:${colour(e.h > (prev ? prev.h : 0) ? 'home' : 'away')}">+${gained}</b>` : '';
        cap.style.setProperty('--tc', e.sd ? colour(e.sd) : '#64748b');
    }

    function highlightFeed(e) {
        document.querySelectorAll('.nm-play.is-replay').forEach(x => x.classList.remove('is-replay'));
        const row = document.querySelector(`.nm-play[data-play="${CSS.escape(String(e.id))}"]`);
        if (!row) return;
        row.classList.add('is-replay');
        const box = document.querySelector('.nm-feed-box');
        if (box && !box.matches(':hover')) {
            const top = row.offsetTop - box.offsetTop - box.clientHeight / 2 + row.clientHeight / 2;
            box.scrollTo({ top, behavior: REDUCED ? 'auto' : 'smooth' });
        }
    }

    // ── Animation of one play (R3) ─────────────────────────────────────
    // All ten (illustrative): persistent see-through chips that move between plays (plan 11, E2).
    function drawTen(e, dur) {
        const box = root.querySelector('.rp-ten');
        if (!box) return;
        if (!ten || !e.tp) { box.innerHTML = ''; return; }
        const keep = new Set(Object.keys(e.tp));
        box.querySelectorAll('.rp-tchip').forEach(n => { if (!keep.has(n.dataset.id)) n.remove(); });
        box.querySelectorAll('.rp-tchip').forEach(n => { n.classList.remove('is-lit', 'has-ball'); delete n.dataset.goal; n.querySelectorAll('.rp-tlabel').forEach(x => x.remove()); });
        const moveMs = Math.max(200, dur);
        const prevScene = (events[events.indexOf(e) - 1] || {}).tp || {};
        const topSpeed = runSpeed();                              // feet a second: nobody outruns that
        root.querySelector('.rp-outro') && (root.querySelector('.rp-outro').innerHTML = '');
        for (const [id, xy] of Object.entries(e.tp)) {
            let n = box.querySelector(`.rp-tchip[data-id="${CSS.escape(id)}"]`);
            const p = player(id) || {};
            if (!n) {
                n = h('div', 'rp-tchip');
                n.dataset.id = id;
                n.style.setProperty('--tc', colour(p.sd));
                n.innerHTML = p.h ? `<img src="${esc(p.h)}" alt="" loading="lazy">` : `<span>${esc(p.j || '')}</span>`;
                n.title = `${p.f || ''} (position illustrative)`;
                n.style.setProperty('--sd', `${(-Math.random() * 2.6).toFixed(2)}s`);   // idle sway, out of step
                n.style.transition = 'none';
                place(n, xy[0] / 2, xy[1] / 2);
                box.append(n);
                void n.offsetWidth;
            }
            let ms = moveMs;
            if (box.clientWidth) {                       // from where he really is on screen
                const cs = getComputedStyle(n);
                const wx = parseFloat(cs.left) / box.clientWidth * 100 - 3, wy = parseFloat(cs.top) / box.clientHeight * 56 - 3;
                ms = Math.max(moveMs, Math.round(Math.hypot(xy[0] / 2 - wx, xy[1] / 2 - wy) / topSpeed * 1000));
            }
            retarget(n, xy[0] / 2, xy[1] / 2, dur ? ms : 0);
        }
    }
    function drawNote() {
        const note = document.querySelector('.nm-replay-note');
        if (!note) return;
        note.textContent = ten
            ? "All ten: only the player in each play is at a real spot (ESPN's). The other nine, the passes and the runs are our illustration, not tracking data; rebound spots and the shot clock are our estimates."
            : "Replay of ESPN's play-by-play: where each play happened, who was involved and the clock are real. Movement between plays is our animation, rebound spots and the shot clock are our estimates (no feed publishes them). Tap a play in the list to jump to it.";
    }

    function clearFx() {
        dribbler = null;
        const outroLayer = root.querySelector('.rp-outro'); if (outroLayer) outroLayer.innerHTML = '';
        const b = root.querySelector('.rp-ball'); if (b) b.classList.remove('is-dribble');
        root.querySelector('.rp-layer').innerHTML = '';
        root.querySelector('.rp-fx').innerHTML = '';
        root.querySelector('.rp-lines').innerHTML = '';
        const card = root.querySelector('.rp-card');
        card.className = 'rp-card'; card.innerHTML = '';
        root.querySelector('.rp-stage').classList.remove('is-dim', 'is-shake');
    }
    function courtChip(id, x, y, side, tag) {
        const own = ten && root.querySelector(`.rp-tchip[data-id="${CSS.escape(String(id))}"]`);
        if (own) {
            const p = player(id) || {};
            own.classList.add('is-lit');
            own.querySelectorAll('.rp-tlabel').forEach(n => n.remove());
            own.insertAdjacentHTML('beforeend', `<span class="rp-tlabel"><em>${esc(p.n || '')}</em>${tag ? `<b>${esc(tag)}</b>` : ''}</span>`);
            return own;
        }
        const layer = root.querySelector('.rp-layer');
        const node = h('div', 'rp-onchip');
        node.innerHTML = chipHtml(id, side) + (tag ? `<span class="rp-tag">${esc(tag)}</span>` : '');
        place(node, x, y);
        layer.append(node);
        return node;
    }
    function pop(text, x, y, cls) {
        const fx = root.querySelector('.rp-fx');
        const n = h('div', 'rp-pop ' + (cls || ''), esc(text));
        place(n, x, y);
        fx.append(n);
        return n;
    }
    function moveBall(x, y, instant, ms, kind) {
        const ball = root.querySelector('.rp-ball');
        ball.classList.toggle('is-instant', !!instant || REDUCED);
        ball.classList.remove('is-dribble', 'is-pass', 'is-arc');
        if (kind) { void ball.offsetWidth; ball.style.setProperty('--arc-ms', `${ms}ms`); ball.classList.add(kind === 'pass' ? 'is-pass' : 'is-dribble'); }
        if (ms && !instant) retarget(ball, x, y, ms, kind === 'pass' ? 'linear' : 'ease-in-out');
        else { ball.getAnimations().forEach(a => a.cancel()); ball.style.transition = ''; place(ball, x, y); }
    }
    // A dribbled ball is glued to its dribbler, frame by frame, so it can't drift away from him.
    let dribbler = null;
    let showTicket = 0;
    let shownWay = null;
    function follow() {
        const ball = root.querySelector('.rp-ball');
        if (dribbler && dribbler.isConnected && ball && !ball.classList.contains('is-arc')) {
            if (ball.getAnimations().length) ball.getAnimations().forEach(a => a.cancel());
            const cs = getComputedStyle(dribbler);
            ball.style.transition = 'none';
            ball.style.left = cs.left; ball.style.top = cs.top;
        }
        requestAnimationFrame(follow);
    }
    requestAnimationFrame(follow);
    // The ball's way into a play as legs: a pass when the carrier changes, a dribble when he keeps it.
    function legsOf(e) {
        if (!ten || !e.bp || e.bp.length < 2 || REDUCED) return { legs: [], ms: 0 };
        const pace = speed === 'quick' ? 0.8 : 1;
        const prevScene = (events[events.indexOf(e) - 1] || {}).tp || {};
        const at = {};                                   // where each carrier is before his leg
        // Where a player really is on screen right now (he may still be finishing his last run).
        const box = root.querySelector('.rp-ten');
        const onScreen = pid => {
            const n = box && box.querySelector(`.rp-tchip[data-id="${CSS.escape(pid)}"]`);
            if (!n || !box.clientWidth) return null;
            const cs = getComputedStyle(n);
            return [parseFloat(cs.left) / box.clientWidth * 100 - 3, parseFloat(cs.top) / box.clientHeight * 56 - 3];
        };
        const where = pid => at[pid] || onScreen(pid) || (prevScene[pid] ? [prevScene[pid][0] / 2, prevScene[pid][1] / 2] : null);
        const runMs = (from, to) => from ? runTime(Math.hypot(to[0] - from[0], to[1] - from[1])) : 0;
        const legs = [];
        let total = 0;
        for (let k = 1; k < e.bp.length; k++) {
            const a = e.bp[k - 1], b = e.bp[k];
            const to = [b[0] / 2, b[1] / 2];
            const d = Math.hypot(to[0] - a[0] / 2, to[1] - a[1] / 2);
            // pickup: a loose ball (off the rim, under the net) that a player runs to and grabs;
            // pass: the ball waits for its receiver; dribble: the ball stays with its carrier.
            const type = !a[2] ? 'pickup' : (b[2] !== a[2] ? 'pass' : 'dribble');
            let ms, wait = 0, run;
            if (type === 'pickup') {
                ms = d < 1.5 ? 0 : Math.round((320 + d * 12) * pace);           // the bounce, if it moves
                run = Math.max(ms + 200, runMs(where(b[2]), to));
            } else if (type === 'pass') {
                ms = Math.round((260 + d * 14) * pace);
                wait = Math.max(0, runMs(where(b[2]), to) - ms);
                run = ms + wait;
            } else {
                ms = runTime(d / 0.85);                                         // dribbling is a bit slower than running
                run = ms;
            }
            legs.push({ to, pid: b[2], type, ms, wait, run, start: total });
            if (b[2]) at[b[2]] = to;
            total += type === 'pickup' ? run : ms + wait;
        }
        return { legs, ms: total };
    }
    function arcBall(fromX, fromY, toX, toY, ms, after) {
        dribbler = null;                                   // a ball in the air belongs to nobody
        const ball = root.querySelector('.rp-ball');
        moveBall(fromX, fromY, true);
        void ball.offsetWidth;
        ball.style.setProperty('--arc-ms', `${ms}ms`);
        ball.classList.remove('is-instant');
        ball.classList.add('is-arc');
        place(ball, toX, toY);
        setTimeout(() => { ball.classList.remove('is-arc'); if (after) after(); }, REDUCED ? 0 : ms);
    }
    function card(html, cls) {
        const c = root.querySelector('.rp-card');
        c.className = 'rp-card is-on ' + (cls || '');
        c.innerHTML = html;
    }
    function passFrom(e) {
        if (ten && e.tp && e.ast && e.tp[e.ast]) return [e.tp[e.ast][0] / 2, e.tp[e.ast][1] / 2];
        // We know who passed, not from where: a sensible spot, drawn faded (plan section 2).
        const left = e.sd === 'away';
        const depth = e.th ? 30 : 26;
        const corner = e.y < 9 || e.y > 41;
        const across = corner ? (e.y < 25 ? 18 : 32) : 25;
        return [left ? depth : 94 - depth, across];
    }
    function confetti(side) {
        if (REDUCED) return;
        const fx = root.querySelector('.rp-fx');
        for (let n = 0; n < 60; n++) {
            const p = h('i', 'rp-confetti');
            p.style.left = `${Math.random() * 100}%`;
            p.style.background = n % 3 === 0 ? '#fde047' : colour(side);
            p.style.animationDelay = `${Math.random() * 0.9}s`;
            p.style.setProperty('--dx', `${(Math.random() - 0.5) * 120}px`);
            fx.append(p);
        }
    }

    // After the final: handshakes, a minute of mingling, then both teams walk off to the tunnel
    // until the court is empty (owner, 2026-12-05). Pure animation.
    function outro(e) {
        const layer = root.querySelector('.rp-outro');
        if (!layer || REDUCED) return;
        const ticket = showTicket;
        const alive = () => ticket === showTicket;
        layer.innerHTML = '';
        const on = lineupAt(events.indexOf(e));
        const tenBox = root.querySelector('.rp-ten');
        const scale = speed === 'quick' ? 0.4 : 1;               // about a minute at 1x, ~25 s on Quick
        const chips = {};
        ['away', 'home'].forEach(side => (on[side] || []).forEach((id, n) => {
            const p = player(id) || {};
            const node = h('div', 'rp-tchip is-outro');
            node.style.setProperty('--tc', colour(side));
            node.style.setProperty('--sd', `${(-Math.random() * 2.6).toFixed(2)}s`);
            node.innerHTML = p.h ? `<img src="${esc(p.h)}" alt="">` : `<span>${esc(p.j || '')}</span>`;
            const old = tenBox && tenBox.querySelector(`.rp-tchip[data-id="${CSS.escape(id)}"]`);
            const startAt = old ? [parseFloat(old.style.left) - 3, (parseFloat(old.style.top) / 100) * 56 - 3] : [side === 'away' ? 30 + n * 3 : 64 - n * 3, 46];
            place(node, startAt[0], startAt[1]);
            layer.append(node);
            chips[id] = { node, side, n, at: startAt };
        }));
        if (tenBox) tenBox.innerHTML = '';
        setTimeout(() => {                      // the final card moves out of the way of the court
            if (!alive()) return;
            root.querySelector('.rp-card').classList.add('is-docked');
            root.querySelector('.rp-stage').classList.remove('is-dim');
        }, 4500 * scale);
        const go = (c, x, y, ms) => { c.at = [x, y]; retarget(c.node, x, y, ms * scale); };
        // 1. Handshake line at half court: each player meets his opposite number.
        (on.away || []).forEach((a, k) => {
            const b = (on.home || [])[k];
            const y = 11 + k * 7;
            if (chips[a]) go(chips[a], 45.6, y, 3500);
            if (chips[b]) go(chips[b], 48.4, y, 3500);
        });
        setTimeout(() => { if (alive()) for (let k = 0; k < 5; k++) pop('🤝', 47, 11 + k * 7, 'is-shake-hands'); }, 3600 * scale);
        // 2. Mingle: small groups drift around, a few hugs and chats.
        for (let round = 0; round < 6; round++) {
            setTimeout(() => {
                if (!alive()) return;
                Object.values(chips).forEach(c => {
                    const x = Math.min(80, Math.max(14, c.at[0] + (Math.random() - 0.5) * 16));
                    const y = Math.min(46, Math.max(4, c.at[1] + (Math.random() - 0.5) * 12));
                    go(c, x, y, 3800 + Math.random() * 1500);
                });
            }, (5500 + round * 5200) * scale);
        }
        // 3. Walk off to the tunnel, a few at a time, and fade out.
        const tunnel = { away: [-2, 2], home: [96, 2] };
        Object.values(chips).forEach((c, k) => {
            setTimeout(() => {
                if (!alive()) return;
                go(c, tunnel[c.side][0], tunnel[c.side][1] + (k % 3), 7000);
                setTimeout(() => { if (alive()) c.node.classList.add('is-gone'); }, 6400 * scale);
            }, (37000 + k * 1600) * scale);
        });
    }

    function animate(e, prev, dur) {
        clearFx();
        const ms = Math.max(350, dur * 1000);
        const side = e.sd;
        const who = e.who && e.who[0];
        const k = e.k;
        if (k === 'jump') {
            const [a, b] = e.who || [];
            if (a) courtChip(a, 44.5, 25, player(a) ? player(a).sd : 'home');
            if (b) courtChip(b, 49.5, 25, player(b) ? player(b).sd : 'away');
            arcBall(47, 25, 47, 25, ms * 0.5);
            pop(e.d === 'tip' ? 'TIP-OFF' : 'JUMP BALL', 47, 12, 'is-huge');
            if (e.d === 'tip') { sfx.whistle(); sfx.roar(); } else sfx.whistle();
            if (e.gain) setTimeout(() => card(`<b>${esc(shortName(e.gain))}</b> wins it for ${esc((teams[player(e.gain) ? player(e.gain).sd : side] || {}).code || '')}`, 'is-mini'), ms * 0.5);
            return;
        }
        if (k === 'shot' || k === 'ft') {
            const x = e.x != null ? e.x : 47, y = e.y != null ? e.y : 25;
            const rim = RIM[side] || [47, 25];
            if (who) courtChip(who, x, y, side, k === 'ft' ? `FT ${e.ftn || ''}` : null);
            if (e.ast && e.m) {
                const [px, py] = passFrom(e);
                courtChip(e.ast, px, py, side, 'AST');
                const line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
                line.setAttribute('x1', px); line.setAttribute('y1', py); line.setAttribute('x2', x); line.setAttribute('y2', y);
                line.setAttribute('class', 'rp-pass');
                root.querySelector('.rp-lines').append(line);
            }
            if (e.blk) courtChip(e.blk, (x + rim[0]) / 2, (y + rim[1]) / 2, other(side), 'BLOCK');
            const flight = k === 'ft' ? ms * 0.5 : Math.min(ms * 0.5, 900);
            const dunk = e.d === 'dunk' || e.d === 'oop_dunk';
            arcBall(x, y, rim[0], rim[1], dunk ? flight * 0.6 : flight, () => {
                if (e.m) {
                    const fxRim = h('div', 'rp-net'); place(fxRim, rim[0], rim[1]); root.querySelector('.rp-fx').append(fxRim);
                    if (dunk) {
                        root.querySelector('.rp-stage').classList.add('is-shake');
                        pop(e.d === 'oop_dunk' ? 'ALLEY-OOP!' : 'SLAM!', side === 'away' ? 20 : 74, 12, 'is-huge is-slam');
                        sfx.thud(); sfx.roar();
                    } else if (e.th) {
                        pop('3', side === 'away' ? 24 : 70, 25, 'is-three');
                        sfx.swish(); sfx.roar();
                    } else {
                        pop(k === 'ft' ? '+1' : '+2', rim[0] + (side === 'away' ? 7 : -7), rim[1] - 9, 'is-plus');
                        sfx.swish();
                    }
                } else {
                    const back = side === 'away' ? 4 : -4;
                    arcBall(rim[0], rim[1], rim[0] + back, rim[1] + (Math.random() > 0.5 ? 6 : -6), 380);
                    pop(e.blk ? 'BLOCKED' : '✗', x + (side === 'away' ? 4 : -4), y - 6, e.blk ? 'is-stamp is-bad' : 'is-miss');
                    if (e.blk) sfx.thud(); else sfx.clang();
                }
            });
            return;
        }
        if (k === 'reb') {
            const x = e.x != null ? e.x : 47, y = e.y != null ? e.y : 25;
            if (who) courtChip(who, x, y, side, e.d === 'off' ? 'OREB' : 'DREB');
            else pop(e.d === 'off' ? 'TEAM OREB' : 'TEAM REB', x, y, 'is-stamp');
            moveBall(x, y);
            sfx.pop();
            return;
        }
        if (k === 'to') {
            if (e.d === 'quiet') return;
            const x = e.x != null ? e.x : 47, y = e.y != null ? e.y : 25;
            if (who) courtChip(who, x, y, side);
            if (e.stl) courtChip(e.stl, x + (side === 'away' ? 3 : -3), y + 3, other(side), 'STEAL');
            moveBall(x + (side === 'away' ? 6 : -6), y + 4);
            pop(e.d === 'shotclock' ? 'SHOT CLOCK' : (e.d === 'travel' ? 'TRAVEL' : (e.stl ? 'STOLEN' : 'TURNOVER')), x, y - 7, 'is-stamp is-bad');
            if (e.d === 'shotclock') sfx.buzzer(); else if (e.d === 'travel') sfx.whistle(); else sfx.pop();
            return;
        }
        if (k === 'foul') {
            const x = e.x != null ? e.x : 47, y = e.y != null ? e.y : 25;
            if (e.d === 'tech' || e.d === 'flagrant') {
                const names = (e.who || []).map(shortName).filter(Boolean).join(' & ');
                card(`<span class="rp-card-flag">${e.d === 'tech' ? 'TECHNICAL' : 'FLAGRANT'}</span><b>${esc(names)}</b><small>${esc(e.txt)}</small>`, e.d === 'tech' ? 'is-tech' : 'is-flagrant');
                sfx.whistle();
                return;
            }
            if (who) courtChip(who, x, y, side, e.pf ? `${ordinal(e.pf)} foul` : 'FOUL');
            pop('FOUL', x, y - 8, 'is-whistle');
            if (e.pf >= 5) pop(e.pf >= 6 ? 'FOULED OUT' : 'FOUL TROUBLE', x, y + 8, 'is-stamp is-bad');
            sfx.whistle();
            return;
        }
        if (k === 'violation') {
            const x = e.x != null ? e.x : 47, y = e.y != null ? e.y : 25;
            if (who) courtChip(who, x, y, side);
            pop(e.d === 'goaltending' ? 'GOALTENDING' : (e.d === 'kicked' ? 'KICKED BALL' : 'VIOLATION'), x, y - 7, 'is-stamp');
            sfx.whistle();
            return;
        }
        if (k === 'timeout') {
            root.querySelector('.rp-stage').classList.add('is-dim');
            const t = teams[side] || {};
            const left = side ? e.tl[side === 'away' ? 0 : 1] : null;
            card(e.d === 'official' || !side ? '<span class="rp-card-flag">TIMEOUT</span><b>Official timeout</b>'
                : `<span class="rp-card-flag" style="background:${colour(side)}">TIMEOUT</span><b>${esc(t.code || '')}</b><small>${left} left</small>`, 'is-timeout');
            sfx.whistle();
            return;
        }
        if (k === 'sub') {
            const bench = root.querySelector(`[data-bench="${e.sd}"]`);
            if (bench) { bench.classList.remove('is-swap'); void bench.offsetWidth; bench.classList.add('is-swap'); }
            return;
        }
        if (k === 'review') {
            card(`<span class="rp-card-flag"><i class="ti ti-video" aria-hidden="true"></i>UNDER REVIEW</span><b class="rp-verdict">${e.d === 'overturned' ? 'OVERTURNED' : 'CALL STANDS'}</b>`, 'is-review');
            sfx.whistle();
            return;
        }
        if (k === 'eject') {
            card(`<span class="rp-card-flag">EJECTED</span><b>${esc(shortName(who))}</b>`, 'is-flagrant');
            return;
        }
        if (k === 'qend' || k === 'end') {
            root.querySelector('.rp-stage').classList.add('is-dim');
            const at = events.indexOf(e);
            const quarters = [];
            let ph = 0, pa = 0;
            for (let j = 0; j <= at; j++) {
                if (events[j].k !== 'qend') continue;
                quarters.push([events[j].a - pa, events[j].h - ph]); pa = events[j].a; ph = events[j].h;
            }
            const pts = pointsUpTo(events.indexOf(e));
            const tops = ['away', 'home'].map(s => topScorer(pts, s));
            const rows = ['away', 'home'].map((s, k2) => `<tr><th style="--tc:${colour(s)}">${esc((teams[s] || {}).code || '')}</th>${quarters.map(q => `<td>${q[k2]}</td>`).join('')}<td class="rp-tot">${k2 ? e.h : e.a}</td></tr>`).join('');
            const head = `<tr><th></th>${quarters.map((_, n) => `<th>${qLabel(n + 1)}</th>`).join('')}<th>T</th></tr>`;
            const leaders = tops.map((t, k2) => t ? `<span style="--tc:${colour(k2 ? 'home' : 'away')}">${chipHtml(t[0], k2 ? 'home' : 'away')}<b>${esc(shortName(t[0]))}</b> ${t[1]} pts</span>` : '').join('');
            if (k === 'end') {
                const win = e.h > e.a ? 'home' : 'away';
                const pick = root.dataset.pick;
                const pickLine = pick ? `<p class="rp-pick ${pick === (teams[win] || {}).code ? 'is-right' : 'is-wrong'}">Our pick: ${esc(pick)} ${esc(root.dataset.pickP)}% · ${pick === (teams[win] || {}).code ? 'right' : 'wrong'}</p>` : '';
                card(`<span class="rp-card-flag" style="background:${colour(win)}">FINAL</span><b>${esc((teams[win] || {}).code || '')} win ${Math.max(e.h, e.a)}–${Math.min(e.h, e.a)}</b><table class="rp-qtable">${head}${rows}</table><div class="rp-leaders">${leaders}</div>${pickLine}`, 'is-final');
                confetti(win);
                sfx.horn(); setTimeout(() => sfx.roar(), 500);
                outro(e);
            } else {
                card(`<span class="rp-card-flag">END OF ${esc(qName(e.q).toUpperCase())}</span><table class="rp-qtable">${head}${rows}</table><div class="rp-leaders">${leaders}</div>`, 'is-qend');
                sfx.horn();
            }
            return;
        }
        if (e.x != null) moveBall(e.x, e.y);
    }

    // ── Playback ───────────────────────────────────────────────────────
    function quickDur(e) {
        if (e.k === 'shot') return e.d === 'dunk' || e.d === 'oop_dunk' ? QUICK.dunk : (e.m && e.th ? QUICK.three : QUICK.shot);
        if (e.k === 'foul' && (e.d === 'tech' || e.d === 'flagrant')) return QUICK.card;
        if (e.k === 'to' && e.d === 'quiet') return 0.3;
        return QUICK[e.k] || QUICK.other;
    }
    function slotFor(i) {
        const e = events[i], next = events[i + 1];
        let quick = quickDur(e);
        if (ten) quick += (shownWay && shownWay.e === e ? shownWay.way : legsOf(e)).ms / 1000;   // the ball's way into the play
        if (ten && next && next.o && e.o && next.o !== e.o && !next.bp) quick += 1.0;   // time to run to the other end
        if (speed === 'quick' || !next) return quick;
        let gap = (next.w != null && e.w != null) ? next.w - e.w : (next.q === e.q ? e.c - next.c : 30);
        gap = Math.min(Math.max(gap, 0), 240) / speed;
        return Math.max(gap, Math.min(quick, 0.6));
    }
    function show(i, animateIt) {
        const ticket = ++showTicket;        // timers from an earlier start of a play stand down
        if (!events.length) return;
        idx = Math.max(0, Math.min(events.length - 1, i));
        const e = events[idx], prev = events[idx - 1];
        const involved = new Set([...(e.who || []), e.ast, e.blk, e.stl, e.in].filter(Boolean));
        drawBoard(e, e.c, live ? null : e.sc);
        drawBenches(idx, involved);
        drawCaption(e, prev);
        highlightFeed(e);
        root.querySelector('.rp-scrub input').value = idx;
        const way = legsOf(e);
        shownWay = { e, way };
        const dur = slotFor(idx);
        drawTen(e, animateIt ? Math.max(way.ms, Math.min(dur * 1000 * 0.5, 1400)) : 0);
        if (!animateIt) { clearFx(); if (e.x != null) moveBall(e.x, e.y, true); return; }
        if (ten && !way.legs.length && e.bl && ['sub', 'timeout', 'review', 'other', 'eject', 'qend'].includes(e.k)) {
            moveBall(e.bl[0] / 2, e.bl[1] / 2, false, 500);           // dead ball: where play will restart
        }
        if (way.legs.length) {
            clearFx();
            moveBall(e.bp[0][0] / 2, e.bp[0][1] / 2, true);
            const pace = speed === 'quick' ? 0.8 : 1;
            const key = p => `${p[0]},${p[1]}`;
            way.legs.forEach((leg, n) => setTimeout(() => {
                if (ticket !== showTicket) return;
                const chip = leg.pid && root.querySelector(`.rp-tchip[data-id="${CSS.escape(leg.pid)}"]`);
                if (leg.type === 'pass' || (leg.type === 'pickup' && leg.ms > 0) || !chip) {
                    setTimeout(() => {
                        if (ticket !== showTicket) return;
                        dribbler = null;                                   // the ball leaves his hands (or bounces)
                        moveBall(leg.to[0], leg.to[1], false, leg.ms, 'pass');
                    }, leg.wait);
                } else if (leg.type === 'dribble') {
                    const ball = root.querySelector('.rp-ball');
                    ball.classList.remove('is-pass', 'is-arc', 'is-instant');
                    ball.classList.add('is-dribble');
                    dribbler = chip;
                }
                if (!chip) return;
                if (leg.type === 'dribble' || chip.dataset.goal !== key(leg.to)) retarget(chip, leg.to[0], leg.to[1], leg.run);
                chip.dataset.goal = key(leg.to);
                const catchAndShoot = e.k === 'shot' && n === way.legs.length - 1;
                if (leg.type === 'dribble') chip.classList.add('has-ball');
                else if (!catchAndShoot) setTimeout(() => { if (ticket === showTicket) { dribbler = chip; chip.classList.add('has-ball'); } }, leg.run);
                // Once he gives the ball up he heads straight for where he's needed next.
                const next = way.legs[n + 1];
                if (next && next.pid !== leg.pid) {
                    const release = next.start + next.wait;
                    const later = way.legs.findIndex((l, m) => m > n + 1 && l.pid === leg.pid);
                    setTimeout(() => {
                        if (ticket !== showTicket) return;
                        chip.classList.remove('has-ball');
                        if (later >= 0) {
                            const L = way.legs[later];
                            retarget(chip, L.to[0], L.to[1], Math.max(400, L.start + L.run - release));
                            chip.dataset.goal = key(L.to);
                        } else if (e.tp && e.tp[leg.pid]) {
                            const t = [e.tp[leg.pid][0] / 2, e.tp[leg.pid][1] / 2];
                            retarget(chip, t[0], t[1], Math.max(700, runTime(Math.hypot(t[0] - leg.to[0], t[1] - leg.to[1]))));
                            chip.dataset.goal = key(t);
                        }
                    }, release - leg.start);
                }
            }, leg.start));
            setTimeout(() => { if (ticket === showTicket) { dribbler = null; animate(e, prev, Math.max(0.6, dur - way.ms / 1000)); } }, way.ms);
        } else animate(e, prev, dur);
    }
    function seek(i, animateIt) {
        const big = root.querySelector('.rp-bigplay'); if (big) big.hidden = true;
        show(i, animateIt); if (playing) startSlot();
    }
    function startSlot() { slotStart = performance.now(); slotDur = slotFor(idx); }
    function tick(now) {
        if (!playing) return;
        const e = events[idx], next = events[idx + 1];
        const f = Math.min(1, (now - slotStart) / (slotDur * 1000));
        if (next && next.q === e.q) {
            const clock = e.c - f * (e.c - next.c);
            const shot = live ? null : Math.max(0, (e.sa != null ? e.sa : e.sc) - f * (e.c - next.c));
            drawBoard(e, clock, shot);
        }
        if (f >= 1) {
            if (!next) {
                if (live) { following = true; }
                pause();
                return;
            }
            show(idx + 1, true);
            startSlot();
        }
        raf = requestAnimationFrame(tick);
    }
    function play() {
        if (!events.length) return;
        if (idx >= events.length - 1 && !live) idx = 0;
        playing = true;
        root.classList.add('is-playing');
        const pp = root.querySelector('.rp-pp');
        pp.innerHTML = '<i class="ti ti-player-pause" aria-hidden="true"></i>'; pp.setAttribute('aria-label', 'Pause');
        const big = root.querySelector('.rp-bigplay'); if (big) big.hidden = true;
        show(idx, true);                 // the ball's way in, then the play (same as during playback)
        startSlot();
        cancelAnimationFrame(raf);
        raf = requestAnimationFrame(tick);
    }
    function pause() {
        playing = false;
        root.classList.remove('is-playing');
        cancelAnimationFrame(raf);
        const pp = root.querySelector('.rp-pp');
        if (pp) { pp.innerHTML = '<i class="ti ti-player-play" aria-hidden="true"></i>'; pp.setAttribute('aria-label', 'Play'); }
    }
    function toggle() { if (playing) pause(); else { following = false; play(); } }

    // ── Live (R4): new plays animate as they arrive ────────────────────
    function update(d) {
        if (!d || !d.events) return;
        const before = events.length;
        load(d);
        if (!live) return;
        root.querySelector('.rp-live').hidden = false;
        if (following && !playing && events.length > before) {
            // Play the new plays in order, then wait for the next refresh.
            idx = before;
            show(idx, false);
            play();
        } else if (!following) {
            const b = root.querySelector('.rp-golive'); if (b) b.hidden = false;
        }
    }

    // ── View switch: Shot map / Replay (owner decision D1) ─────────────
    function setView(view) {
        const replay = view === 'replay';
        document.querySelectorAll('.nm-view-switch button').forEach(b => b.classList.toggle('is-on', b.dataset.view === view));
        const shots = document.querySelector('[data-nm-slot="shots"]');
        if (shots) shots.hidden = replay;
        const filters = document.querySelector('.nm-shots-col .nm-filters');
        if (filters) filters.hidden = replay;
        document.querySelectorAll('.nm-shots-note').forEach(n => { n.hidden = replay; });
        document.querySelectorAll('.nm-replay-note').forEach(n => { n.hidden = !replay; });
        root.hidden = !replay;
        document.body.classList.toggle('nm-replay-mode', replay);
        if (replay) {
            build();
            const d = read();
            if (d && d !== data) { load(d); }
            if (live) { following = true; root.querySelector('.rp-live').hidden = false; show(events.length - 1, false); }
            else show(idx, false);
        } else {
            pause();
            document.querySelectorAll('.nm-play.is-replay').forEach(x => x.classList.remove('is-replay'));
        }
    }
    document.querySelectorAll('.nm-view-switch button').forEach(b => b.addEventListener('click', () => setView(b.dataset.view)));

    // Tap a play in the list to jump the replay there.
    const feed = document.querySelector('.nm-feed-box');
    if (feed) feed.addEventListener('click', ev => {
        if (root.hidden) return;
        const li = ev.target.closest('.nm-play');
        if (!li) return;
        const i = events.findIndex(e => String(e.id) === li.dataset.play);
        if (i < 0) return;
        ev.stopPropagation();
        following = false;
        pause();
        seek(i, true);
    }, true);

    // Live refreshes replace the data slot: pick the new plays up.
    const slot = document.querySelector('[data-nm-slot="replay"]');
    if (slot && 'MutationObserver' in window) {
        new MutationObserver(() => { if (built) update(read()); }).observe(slot, { childList: true, subtree: true });
    }

    const start = document.querySelector('.nm-view-switch .is-on');
    if (start && start.dataset.view === 'replay') setView('replay');
    window.NMReplay = { setView, update, seek: i => seek(i, true), play, pause };
})();
