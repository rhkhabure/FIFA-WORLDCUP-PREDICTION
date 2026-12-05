/* Pre-game court: warm-up and tip-off (NBA replay plan section 12, 2026-12-05).
 *
 * Until 5 minutes before tip-off the players sit on their bench side; then
 * they warm up (wander, sit, take practice shots that go in or miss at
 * random); 30 seconds before, they line up for the jump ball and the
 * referee walks out; at tip-off time the referee tosses the ball up. The
 * page reloads into the live replay when NBA.com reports the game live.
 *
 * All of this is animation, not data (the page says so). Players: NBA.com's
 * confirmed starters, else each team's likely five (/nba/warmup/{id}).
 * Test: ?warmup_in=330 sets tip-off 330 seconds from now.
 */
(function () {
    'use strict';
    const root = document.getElementById('nm-warmup');
    if (!root) return;
    const REDUCED = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const RIM = { away: [5.25, 25], home: [88.75, 25] };
    const override = new URLSearchParams(location.search).get('warmup_in');
    const tip = override != null ? Date.now() + Number(override) * 1000 : Date.parse(root.dataset.tip);
    const layer = root.querySelector('.wu-players'), fx = root.querySelector('.rp-fx');
    let data = null, chips = {}, phase = '', ref = null, muted = true, timer = 0;

    const h = (tag, cls, html) => { const n = document.createElement(tag); if (cls) n.className = cls; if (html != null) n.innerHTML = html; return n; };
    const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    const place = (n, x, y) => { n.style.left = `${x + 3}%`; n.style.top = `${((y + 3) / 56) * 100}%`; };
    const rand = (a, b) => a + Math.random() * (b - a);
    const BALL = `<svg viewBox="0 0 32 32" aria-hidden="true"><circle cx="16" cy="16" r="14.5" fill="#e8691c" stroke="#2b1204" stroke-width="1.6"/>
        <g fill="none" stroke="#2b1204" stroke-width="1.5" stroke-linecap="round"><path d="M16 1.5 V30.5"/><path d="M1.5 16 H30.5"/>
        <path d="M6 4.6 C11 9.5 11 22.5 6 27.4"/><path d="M26 4.6 C21 9.5 21 22.5 26 27.4"/></g></svg>`;

    // ── Sound: off until the user turns it on (as live) ────────────────
    let ctx = null;
    function tone(type, f, peak, len, slide) {
        if (muted) return;
        try {
            ctx = ctx || new (window.AudioContext || window.webkitAudioContext)();
            const o = ctx.createOscillator(), g = ctx.createGain(), t = ctx.currentTime;
            o.type = type; o.frequency.setValueAtTime(f, t); if (slide) o.frequency.exponentialRampToValueAtTime(slide, t + len);
            g.gain.setValueAtTime(peak, t); g.gain.exponentialRampToValueAtTime(0.0001, t + len);
            o.connect(g); g.connect(ctx.destination); o.start(); o.stop(t + len + 0.05);
        } catch (e) { /* no audio */ }
    }
    const sfx = { swish: () => tone('triangle', 1800, 0.05, 0.25, 900), clang: () => tone('square', 620, 0.05, 0.3), whistle: () => tone('sine', 2900, 0.1, 0.45), buzzer: () => tone('sawtooth', 196, 0.1, 0.9) };
    const muteBtn = root.querySelector('[data-wu-mute]');
    const drawMute = () => { muteBtn.innerHTML = muted ? '<i class="ti ti-volume-off" aria-hidden="true"></i>Sound off' : '<i class="ti ti-volume" aria-hidden="true"></i>Sound on'; };
    muteBtn.addEventListener('click', () => { muted = !muted; drawMute(); });
    drawMute();

    // ── Players ─────────────────────────────────────────────────────────
    const colour = side => root.dataset[side === 'home' ? 'hc' : 'ac'] || (data && data.teams[side] && data.teams[side].colour) || '#64748b';   // the page's team colours
    function benchSpot(side, n) { return [side === 'away' ? 24 + n * 4 : 54 + n * 4, 1.2]; }
    function ownHalf(side) {                                   // practice at the basket they attack first
        const depth = rand(4, 26), across = rand(5, 45);
        return side === 'away' ? [depth, across] : [94 - depth, across];
    }
    function build() {
        layer.innerHTML = ''; chips = {};
        for (const side of ['away', 'home']) {
            (data.five[side] || []).forEach((id, n) => {
                const p = data.players[id] || {};
                const node = h('div', 'wu-chip');
                node.style.setProperty('--tc', colour(side));
                node.innerHTML = (p.h ? `<img src="${esc(p.h)}" alt="">` : `<span>${esc(p.j || '')}</span>`) + `<em>${esc(p.n || '')}</em>`;
                node.title = p.f || '';
                const [x, y] = benchSpot(side, n);
                place(node, x, y);
                layer.append(node);
                chips[id] = { node, side, n, x, y, busy: 0, sitting: true };
            });
        }
        ref = h('div', 'wu-ref', '<span>REF</span>');
        place(ref, 47, -2.5);
        layer.append(ref);
        const who = document.querySelector('[data-wu-who]');
        if (who) who.textContent = data.confirmed ? "Confirmed starters (NBA.com)." : "Likely starters: each team's top five by minutes, leaving out injured players. NBA.com usually posts the real starters close to tip-off.";
    }
    function move(c, x, y, ms) {
        c.x = x; c.y = y;
        c.node.style.transition = `left ${ms}ms ease-in-out, top ${ms}ms ease-in-out`;
        place(c.node, x, y);
    }
    function shoot(c) {
        const rim = RIM[c.side];
        const ball = h('div', 'rp-ball wu-ball', BALL);
        ball.classList.add('is-instant');
        place(ball, c.x, c.y);
        fx.append(ball);
        void ball.offsetWidth;
        const ms = REDUCED ? 0 : 750;
        ball.style.setProperty('--arc-ms', `${ms}ms`);
        ball.classList.remove('is-instant'); ball.classList.add('is-arc');
        place(ball, rim[0], rim[1]);
        const made = Math.random() < 0.55;
        setTimeout(() => {
            if (made) {
                const ring = h('div', 'rp-net'); place(ring, rim[0], rim[1]); fx.append(ring);
                setTimeout(() => ring.remove(), 700);
                sfx.swish();
            } else {
                ball.classList.remove('is-arc');
                place(ball, rim[0] + (c.side === 'away' ? 5 : -5), rim[1] + rand(-8, 8));
                sfx.clang();
            }
            setTimeout(() => ball.remove(), 600);
        }, ms);
    }
    function warmTick() {
        const now = performance.now();
        for (const c of Object.values(chips)) {
            if (c.busy > now) continue;
            const r = Math.random();
            if (c.sitting && r < 0.6) {                                  // get up and go to work
                c.sitting = false; c.node.classList.remove('is-sitting');
                const [x, y] = ownHalf(c.side); move(c, x, y, 1400); c.busy = now + 1500;
            } else if (!c.sitting && r < 0.45) {                          // practice shot
                const [x, y] = ownHalf(c.side); move(c, x, y, 700);
                setTimeout(() => shoot(c), 750); c.busy = now + 1900 + rand(0, 800);
            } else if (!c.sitting && r < 0.85) {                          // wander
                const [x, y] = ownHalf(c.side); move(c, x, y, 1600); c.busy = now + 1700 + rand(0, 1200);
            } else if (!c.sitting) {                                      // sit for a bit
                c.sitting = true; c.node.classList.add('is-sitting');
                const [x, y] = benchSpot(c.side, c.n); move(c, x, y, 1500); c.busy = now + rand(3500, 7000);
            }
        }
    }
    function lineUp() {
        const spots = { away: [[41, 17], [41, 33], [36, 25], [50, 9]], home: [[53, 17], [53, 33], [58, 25], [44, 41]] };
        for (const side of ['away', 'home']) {
            const ids = data.five[side] || [];
            const order = ['C', 'F', 'G'];
            const centre = ids.slice().sort((a, b) => order.indexOf((data.players[a] || {}).pos) - order.indexOf((data.players[b] || {}).pos))[0];
            let k = 0;
            for (const id of ids) {
                const c = chips[id]; if (!c) continue;
                c.sitting = false; c.node.classList.remove('is-sitting');
                if (id === centre) move(c, side === 'away' ? 45.6 : 48.4, 25, 1800);
                else { const [x, y] = spots[side][k++]; move(c, x, y, 1800); }
            }
        }
        ref.style.transition = 'left 2.5s ease-in-out, top 2.5s ease-in-out';
        place(ref, 47, 21.5);
    }
    function tipOff() {
        const ball = h('div', 'rp-ball wu-ball', BALL);
        place(ball, 47, 22); fx.append(ball);
        ball.classList.add('wu-toss');
        const pop = h('div', 'rp-pop is-huge', 'TIP-OFF'); place(pop, 47, 10); fx.append(pop);
        sfx.whistle();
    }

    // ── Clock and phases ───────────────────────────────────────────────
    const clockEl = root.querySelector('[data-wu-clock]'), phaseEl = root.querySelector('[data-wu-phase]'), text = root.querySelector('[data-wu-text]');
    function fmt(ms) {
        const s = Math.max(0, Math.round(ms / 1000));
        const hh = Math.floor(s / 3600), mm = Math.floor((s % 3600) / 60), ss = s % 60;
        return hh ? `${hh}:${String(mm).padStart(2, '0')}:${String(ss).padStart(2, '0')}` : `${mm}:${String(ss).padStart(2, '0')}`;
    }
    function frame() {
        const left = tip - Date.now();
        clockEl.textContent = fmt(left);
        let want = left > 300000 ? 'bench' : left > 30000 ? 'warmup' : left > 0 ? 'lineup' : 'tip';
        if (want !== phase && data) {
            phase = want;
            if (phase === 'bench') { phaseEl.textContent = 'Pre-game'; text.textContent = 'Warm-ups start 5 minutes before tip-off.'; }
            if (phase === 'warmup') { phaseEl.textContent = 'Warm-ups'; text.textContent = 'Warm-ups: players loosen up and take practice shots.'; }
            if (phase === 'lineup') { phaseEl.textContent = 'Line-up'; text.textContent = 'Teams take their places for the jump ball; the referee has the ball.'; lineUp(); sfx.buzzer(); }
            if (phase === 'tip') {
                phaseEl.textContent = 'Tip-off'; text.textContent = "Tip-off! The live replay starts with ESPN's first play (10–30 seconds behind TV).";
                clockEl.textContent = '0:00';
                if (Object.keys(chips).length) { if (!REDUCED) tipOff(); }
            }
        }
        if (phase === 'warmup' && !REDUCED) warmTick();
    }

    async function load() {
        try {
            const r = await fetch(`/nba/warmup/${encodeURIComponent(root.dataset.gameId)}`);
            if (!r.ok) throw new Error(r.status);
            const d = await r.json();
            const changed = !data || JSON.stringify(d.five) !== JSON.stringify(data.five);
            data = d;
            if (changed) { build(); phase = ''; }
        } catch (e) {
            const who = document.querySelector('[data-wu-who]');
            if (who && !data) who.textContent = 'Players unavailable right now; retrying.';
        }
    }
    load().then(() => { frame(); timer = setInterval(frame, 700); });
    // Within the last 20 minutes, look for NBA.com's confirmed starters every minute.
    setInterval(() => { if (tip - Date.now() < 1200000 && data && !data.confirmed) load(); }, 60000);
})();
