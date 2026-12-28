"""Look and feel shared by the PC app and the phone page: one stylesheet with light and dark colours,
type (Inter), motion and the logo. To rename the app, change APP_NAME."""
from __future__ import annotations

from htmltools import HTML, tags

APP_NAME = "OddSea"

# whale fluke over a wave, drawn white on the gradient tile
LOGO_SVG = (
    '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true">'
    '<path fill="#fff" d="M10.7 17.3C10.9 14.9 10.9 12.9 10.5 11.5C9.3 10 6.9 9.2 4.7 8.4C3.2 7.8 2.3 6.7 1.9 5.1'
    'C4 5.9 6.7 6 9 6.7C10.4 7.2 11.4 8.1 12 9.2C12.6 8.1 13.6 7.2 15 6.7C17.3 6 20 5.9 22.1 5.1'
    'C21.7 6.7 20.8 7.8 19.3 8.4C17.1 9.2 14.7 10 13.5 11.5C13.1 12.9 13.1 14.9 13.3 17.3Z"/>'
    '<path stroke="#fff" stroke-opacity=".75" stroke-width="1.6" stroke-linecap="round" '
    'd="M3 20.2c1.5 0 1.5-.9 3-.9s1.5.9 3 .9 1.5-.9 3-.9 1.5.9 3 .9 1.5-.9 3-.9 1.5.9 3 .9"/></svg>')

ICONS = (
    '<svg class="i-moon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>'
    '<svg class="i-sun" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/>'
    '<path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>')

FONTS = ('<link rel="preconnect" href="https://fonts.googleapis.com">'
         '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
         '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap">')


def brand():
    return tags.span(tags.span(HTML(LOGO_SVG), class_="brand-mark"), tags.span(APP_NAME, class_="brand-name"),
                     class_="brand")


def theme_button():
    return tags.button(HTML(ICONS), type="button", class_="theme-btn", title="Light / dark mode",
                       onclick="bmToggleTheme()", **{"aria-label": "Switch between light and dark mode"})


# Runs in <head>: picks light/dark before anything is drawn (your saved choice, else the device setting).
PAGE_JS = """
(function () {
  var KEY = 'bm-theme', root = document.documentElement;
  function sys() { return window.matchMedia && matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'; }
  function saved() { try { return localStorage.getItem(KEY); } catch (e) { return null; } }
  function apply(t) { root.setAttribute('data-theme', t); root.setAttribute('data-bs-theme', t); }
  apply(saved() || sys());
  try { matchMedia('(prefers-color-scheme: dark)').addEventListener('change', function () { if (!saved()) apply(sys()); }); } catch (e) {}
  window.bmToggleTheme = function () {
    var t = root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    root.classList.add('theme-anim'); apply(t);
    try { localStorage.setItem(KEY, t); } catch (e) {}
    setTimeout(function () { root.classList.remove('theme-anim'); }, 450);
  };
  // highlight the tapped game card straight away (the server fills in the game page)
  window.bmActive = function (i) {
    document.querySelectorAll('.gcard.active').forEach(function (c) { c.classList.remove('active'); });
    var c = document.getElementById('c' + i); if (c) c.classList.add('active');
  };
  // a new tab starts at the top (the app's tabs; the phone page does this in tab())
  document.addEventListener('shown.bs.tab', function () {
    if (window.scrollY > 0) window.scrollTo({top: 0, behavior: 'auto'});
  });
  // a soccer game's player-props board: its team and stat chips pick which table shows
  window.bmProps = function (b, kind) {
    var box = b.closest('.pboard'); if (!box) return;
    box.setAttribute('data-' + kind, b.getAttribute('data-v'));
    var t = box.getAttribute('data-team'), s = box.getAttribute('data-stat');
    box.querySelectorAll('.pteam').forEach(function (x) {
      x.style.display = x.getAttribute('data-team') === t && x.getAttribute('data-stat') === s ? '' : 'none';
    });
    b.parentNode.querySelectorAll('button').forEach(function (x) { x.classList.toggle('on', x === b); });
  };

  // ---- bet sheets (app.py "bet sheets"): tap a bet for the numbers behind it. A sheet is copied from its
  // <template>; a props-board line has none (bmProp builds it from the line). A player prop also gets his season
  // against the line (hist), drawn from the page's player data (<script id="bmph">).
  var bsLast = null, PH = {t: null, d: {}}, NS = 'http://www.w3.org/2000/svg';
  var STAT = {pass_yds: 'passing yards', pass_att: 'pass attempts', pass_cmp: 'completions', pass_tds: 'passing TDs',
    pass_int: 'interceptions', rush_yds: 'rushing yards', rush_att: 'carries', rec: 'receptions',
    rec_yds: 'receiving yards', rr_yds: 'rushing + receiving yards', td: 'touchdowns', tgt: 'targets',
    goal: 'goals', assist: 'assists', soa: 'goals + assists', shots: 'shots', sot: 'shots on target', min: 'minutes'};
  var SHORT = {pass_yds: 'Pass yds', pass_att: 'Att', pass_cmp: 'Cmp', pass_tds: 'Pass TD', pass_int: 'INT',
    rush_yds: 'Rush yds', rush_att: 'Car', rec: 'Rec', rec_yds: 'Rec yds', rr_yds: 'Rush+rec', td: 'TD', tgt: 'Tgt',
    goal: 'G', assist: 'A', soa: 'G+A', shots: 'Sh', sot: 'SoT', min: 'Min'};
  // soccer (props_soccer.player_seasons): position groups, the columns a match log shows for each stat, dates
  var POS_S = {FWD: 'Forward', AM: 'Attacking midfielder', MID: 'Midfielder', DEF: 'Defender', GK: 'Goalkeeper'};
  var SOC_COLS = {goal: ['goal', 'shots', 'min'], assist: ['assist', 'goal', 'min'], soa: ['soa', 'goal', 'assist', 'min'],
    shots: ['shots', 'sot', 'min'], sot: ['sot', 'shots', 'min']};
  var MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  function day(x, short) {  // '2026-12-20' -> 'Dec 20' (short: '12/20')
    var d = /^[0-9]{4}-([0-9][0-9])-([0-9][0-9])/.exec(String(x));  // (no backslashes: this is a Python string)
    if (!d) return String(x);
    var mo = parseInt(d[1], 10), dd = parseInt(d[2], 10);
    return short ? mo + '/' + dd : MON[mo - 1] + ' ' + dd;
  }
  // a soccer milestone (k+) in words: [the bet, its hit, its miss]
  function socWords(s, k) {
    if (s === 'goal' && k === 1) return ['to score', 'Scored', 'No goal'];
    if (s === 'soa' && k === 1) return ['to score or assist', 'Goal or assist', 'Neither'];
    return [k + '+ ' + (STAT[s] || s), k + '+ ' + (STAT[s] || s), 'Under ' + k];
  }
  function mk(tag, cls, txt) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (txt != null) e.textContent = txt;
    return e;
  }
  function sv(tag, at, txt) {
    var e = document.createElementNS(NS, tag);
    for (var k in at) e.setAttribute(k, at[k]);
    if (txt != null) e.textContent = txt;
    return e;
  }
  function sheetBox() {
    var box = document.getElementById('bmsheet');
    if (box) return box;
    box = mk('div', 'bsheet'); box.id = 'bmsheet'; box.hidden = true;
    var bg = mk('div', 'bs-bg'), p = mk('div', 'bs-panel'), x = mk('button', 'bs-x', '×');
    bg.addEventListener('click', function () { window.bmSheetClose(); });
    p.setAttribute('role', 'dialog'); p.setAttribute('aria-modal', 'true'); p.tabIndex = -1;
    x.type = 'button'; x.setAttribute('aria-label', 'Close');
    x.addEventListener('click', function () { window.bmSheetClose(); });
    p.appendChild(x); p.appendChild(mk('div', 'bs-body'));
    box.appendChild(bg); box.appendChild(p); document.body.appendChild(box);
    return box;
  }
  function showSheet(frag) {
    var box = sheetBox(), p = box.querySelector('.bs-panel'), body = box.querySelector('.bs-body');
    if (box.hidden) bsLast = document.activeElement;
    body.innerHTML = ''; body.appendChild(frag);
    var t = body.querySelector('.bs-title');
    if (t) { t.id = 'bs-title'; p.setAttribute('aria-labelledby', 'bs-title'); } else p.removeAttribute('aria-labelledby');
    box.hidden = false; root.classList.add('bs-lock');
    body.querySelectorAll('.phist').forEach(function (m) {
      try { hist(m); } catch (e) { m.textContent = ''; }
    });
    p.scrollTop = 0;
    try { p.focus({preventScroll: true}); } catch (e) { p.focus(); }
  }
  // go: what the sheet's "Open game page" button does, when the sheet has none of its own
  window.bmSheet = function (id, ev, go) {
    var t = document.getElementById(id);
    if (!t) {  // on a game page the phone page hasn't loaded yet: load it, then open the sheet
      if (window.bmSheetWait && window.bmSheetWait(id, function () { window.bmSheet(id, null, go); })) {
        if (ev) ev.stopPropagation();
        return true;
      }
      return false;  // not on this page: the tap carries on to whatever is under it (the game card)
    }
    if (ev) ev.stopPropagation();
    var f = t.content ? t.content.cloneNode(true) : document.createRange().createContextualFragment(t.innerHTML);
    if (typeof go === 'function' && !f.querySelector('.bs-foot')) {
      var ft = mk('div', 'bs-foot'), b = mk('button', 'bs-go', 'Open game page ›');
      b.type = 'button';
      b.addEventListener('click', function () { window.bmSheetClose(); go(); });
      ft.appendChild(b);
      (f.querySelector('.bs-in') || f).appendChild(ft);
    }
    showSheet(f);
    return true;
  };
  window.bmSheetClose = function () {
    var box = document.getElementById('bmsheet');
    if (!box || box.hidden) return;
    box.hidden = true; root.classList.remove('bs-lock');
    if (bsLast && bsLast.focus && document.contains(bsLast)) { try { bsLast.focus({preventScroll: true}); } catch (e) {} }
    bsLast = null;
  };
  // a props-board line, price check or sim pick: its cells as the table shows them, then his season.
  // o: what a soccer board row says instead of data attributes (bmSoc): data-p, data-s, data-l, data-side, k, ms
  window.bmProp = function (row, o) {
    o = o || {};
    var box = row.closest('[data-g]');
    function at(k) { return o[k] != null ? String(o[k]) : row.getAttribute(k) || (box && box.getAttribute(k)) || ''; }
    var p = at('data-p'), s = at('data-s'), l = at('data-l'), side = at('data-side'), gt = at('data-gt');
    var w = mk('div', 'bs-in'), head = mk('div', 'bs-head'), top = mk('div', 'bs-top');
    var rec = (o.ms || row).querySelector('.kchip.rec');
    top.appendChild(mk('span', 'kchip ' + (rec ? 'rec' : 'lean'), rec ? rec.textContent : 'PLAYER PROP'));
    if (gt) top.appendChild(mk('span', 'bs-game', gt));
    head.appendChild(top);
    head.appendChild(mk('h5', 'bs-title', o.k ? p + ' ' + socWords(s, o.k)[0] : s === 'td' ? p + ' anytime TD' :
      p + ' ' + (side === 'UNDER' ? 'under ' : 'over ') + l + ' ' + (STAT[s] || s)));
    w.appendChild(head);
    var tbl = row.closest('table'), hs = tbl ? tbl.querySelectorAll('thead th') : [];
    var sec = mk('div', 'bs-sec'), dl = mk('dl', 'bs-dl');
    sec.appendChild(mk('h6', null, o.k ? 'His prices' : 'This line'));
    if (o.ms) o.ms.classList.add('bs-on');  // the price tapped stands out in the sheet's copy
    row.querySelectorAll('td').forEach(function (td, i) {
      dl.appendChild(mk('dt', null, hs[i] ? hs[i].textContent : ''));
      var dd = mk('dd');
      td.childNodes.forEach(function (n) { dd.appendChild(n.cloneNode(true)); });
      dl.appendChild(dd);
    });
    if (o.ms) o.ms.classList.remove('bs-on');
    sec.appendChild(dl); w.appendChild(sec);
    if (o.k)
      sec.appendChild(mk('p', 'note', "The model's chance is if he plays. Only prices tagged BET are bets."));
    else if (row.closest('.pboard') && !rec)
      sec.appendChild(mk('p', 'note', "The sim pick is the side the simulation favours, not a bet: only lines tagged BET are."));
    var m = mk('div', 'bs-sec phist');
    [['data-g', at('data-g')], ['data-p', p], ['data-s', s], ['data-l', l], ['data-side', side]].forEach(function (a) {
      m.setAttribute(a[0], a[1]);
    });
    w.appendChild(m);
    var f = document.createDocumentFragment(); f.appendChild(w);
    showSheet(f);
  };
  // a soccer board row (one player's prices for one stat): his sheet against the price tapped, else his first.
  // The player is the row's <b>, the stat its table's data-stat, the milestone the price's label ('2+'; else 1)
  function bmSoc(tr, ms) {
    var t = tr.closest('[data-stat]'), b = tr.querySelector('td b');
    ms = ms || tr.querySelector('.ms');
    var lab = ms && ms.querySelector('.k'), d = lab ? /^([0-9]+)[+]/.exec(lab.textContent) : null, k = d ? parseInt(d[1], 10) : 1;
    window.bmProp(tr, {'data-p': b ? b.textContent : '', 'data-s': t ? t.getAttribute('data-stat') : 'goal',
      'data-l': k - 0.5, 'data-side': 'OVER', k: k, ms: ms});
  }
  function phData() {
    var s = document.getElementById('bmph'), t = s ? s.textContent : '';
    if (t !== PH.t) { PH.t = t; try { PH.d = t ? JSON.parse(t) : {}; } catch (e) { PH.d = {}; } }
    return PH.d;
  }
  var SUMS = {rr_yds: ['rush_yds', 'rec_yds'], soa: ['goal', 'assist']};  // stats that add two columns
  function val(h, r, c) {
    if (SUMS[c]) {
      var a = val(h, r, SUMS[c][0]), b = val(h, r, SUMS[c][1]);
      return a == null && b == null ? null : (a || 0) + (b || 0);
    }
    var i = h.cols.indexOf(c);
    return i < 0 ? null : r[i + 2];
  }
  function lastSeason(h, c) {
    var y = h.ly || {};
    if (SUMS[c]) {
      var a = y[SUMS[c][0]], b = y[SUMS[c][1]];
      return a == null && b == null ? null : (a || 0) + (b || 0);
    }
    return y[c] == null ? null : y[c];
  }
  function mean(a) { return a.length ? a.reduce(function (x, y) { return x + y; }, 0) / a.length : null; }
  function num(x) { return x == null ? '-' : Math.abs(x) >= 10 ? String(Math.round(x)) : String(Math.round(x * 10) / 10); }
  function step(x) {  // a round gridline step for whole-number stats: 1, 2, 5, 10, 20, 25, 50, ...
    var p = Math.pow(10, Math.floor(Math.log(x) / Math.LN10)), r = x / p;
    return Math.max(1, (r <= 1 ? 1 : r <= 2 ? 2 : r <= 2.5 && p >= 10 ? 2.5 : r <= 5 ? 5 : 10) * p);
  }
  // his season against the line: hit rate, averages, usage, injury status (soccer: starts, minutes and ESPN's
  // lineup), a bar a game and the game log
  function hist(m) {
    var gid = m.getAttribute('data-g') || '', p = m.getAttribute('data-p'), s = m.getAttribute('data-s');
    var l = m.getAttribute('data-l'), line = parseFloat(l), under = m.getAttribute('data-side') === 'UNDER';
    var game = phData()[gid], h = (game || {})[p], name = STAT[s] || s, td = s === 'td';
    var soc = gid.indexOf('soccer|') === 0, k = Math.round(line + 0.5), sw = soc ? socWords(s, k) : null;
    var G = soc ? 'match' : 'game', Gs = soc ? 'matches' : 'games';
    m.textContent = '';
    m.appendChild(mk('h6', null, soc ? 'His matches this season' : 'His season against this line'));
    if (!game) { m.appendChild(mk('p', 'note', "This run didn't save the players' seasons for this game.")); return; }
    if (!h || !h.rows || !h.rows.length) {
      var ly0 = h ? lastSeason(h, s) : null;
      m.appendChild(mk('p', 'note', (soc ? "No matches for him this season in ESPN's Premier League, La Liga, Serie A, " +
        'Champions League and Europa League box scores.' : 'No game log for him this season.') +
        (ly0 != null && h.ly_n ? ' Last season: ' + num(ly0) + ' ' + name + ' a ' + G + ' (' + h.ly_n + ' ' + Gs + ').' : '')));
      return;
    }
    var gs = [];
    h.rows.forEach(function (r) {
      var v = val(h, r, s);
      if (v != null) gs.push({wk: r[0], opp: r[1], v: v, r: r, hit: under ? v < line : v > line});
    });
    if (!gs.length) { m.appendChild(mk('p', 'note', 'His ' + G + ' log has no ' + name + '.')); return; }
    var n = gs.length, nh = gs.filter(function (g) { return g.hit; }).length;
    var l5 = gs.slice(-5), nh5 = l5.filter(function (g) { return g.hit; }).length;
    var what = soc ? sw[1] : td ? 'Scored' : (under ? 'Under ' : 'Over ') + l + ' ' + name;
    var sum = mk('p', 'ph-sum');
    sum.appendChild(mk('b', null, what + ' in ' + nh + ' of ' + n + ' ' + Gs));
    sum.appendChild(document.createTextNode(' this season (' + Math.round(100 * nh / n) + '%) · last ' + l5.length + ': ' +
      nh5 + ' of ' + l5.length));
    m.appendChild(sum);
    function col(c, a) { return a.map(function (g) { return val(h, g.r, c); }).filter(function (v) { return v != null; }); }
    function tot(a) { return a.reduce(function (x, y) { return x + y; }, 0); }
    var avg = ['Average ' + num(mean(gs.map(function (g) { return g.v; }))) + ' a ' + G + ' this season',
      num(mean(l5.map(function (g) { return g.v; }))) + ' in his last ' + l5.length];
    var mins = soc ? tot(col('min', gs)) : 0;
    if (mins > 0) avg.push(num(90 * tot(gs.map(function (g) { return g.v; })) / mins) + ' per 90 minutes');
    var ly = lastSeason(h, s);
    if (ly != null && h.ly_n) avg.push(num(ly) + ' last season (' + h.ly_n + ' ' + Gs + ')');
    m.appendChild(mk('p', 'ph-line', avg.join(' · ')));
    var pos = soc ? '' : {FB: 'RB', HB: 'RB'}[h.pos] || h.pos, use = [], who = mk('p', 'ph-line');
    function u(c, lab, pc) {
      var a = col(c, gs), b = a.slice(-5);
      if (a.length) use.push(lab + ' ' + num(mean(a)) + (pc ? '%' : ' a game') + ' (last ' + b.length + ': ' +
        num(mean(b)) + (pc ? '%' : '') + ')');
    }
    if (soc) {
      var bits = [POS_S[h.pos] || h.pos, h.team].filter(Boolean);
      var st = h.role === 'start' ? 'in the starting lineup (ESPN)' : h.role === 'bench' ? 'on the bench (ESPN lineup)' :
        h.role === 'out' ? 'not in the squad (ESPN lineup)' :
        h.xmin != null ? 'expected to play about ' + h.xmin + ' minutes (lineups not out yet)' : '';
      who.appendChild(document.createTextNode(bits.join(' · ') + (bits.length && st ? ' · ' : '')));
      if (st) who.appendChild(h.role === 'out' ? mk('span', 'ph-inj', st) : document.createTextNode(st));
      var mn = col('min', gs), mn5 = col('min', l5), ns = col('st', gs).filter(function (v) { return v === 1; }).length;
      who.appendChild(document.createTextNode(' · started ' + ns + ' of ' + n + ' · ' + num(mean(mn)) +
        ' minutes a match (last ' + mn5.length + ': ' + num(mean(mn5)) + ')'));
    } else {
      if (pos === 'QB') { u('pass_att', 'Pass attempts'); u('rush_att', 'carries'); }
      else if (pos === 'RB') { u('rush_att', 'Carries'); u('tgt', 'targets'); }
      else { u('tgt', 'Targets'); u('tshare', 'target share', true); }
      who.appendChild(document.createTextNode([pos, h.team].filter(Boolean).join(' · ') + ' · '));
      var ok = !h.inj || /^(active|probable)$/i.test(h.inj);
      who.appendChild(ok ? document.createTextNode('not on the injury report') :
        mk('span', 'ph-inj', h.inj + ' on the injury report' + (h.snap != null ? ' · ' + h.snap + '% of snaps' : '')));
      if (use.length) who.appendChild(document.createTextNode(' · ' + use.join(' · ')));
    }
    m.appendChild(who);
    var lg = mk('div', 'ph-lg');
    [['hit', soc ? sw[1] : td ? 'Scored' : (under ? 'Under ' : 'Over ') + l],
      ['miss', soc ? sw[2] : td ? 'No TD' : (under ? 'Not under' : 'Not over')]]
      .forEach(function (a) { var x = mk('span'); x.appendChild(mk('i', 'sw ' + a[0])); x.appendChild(document.createTextNode(a[1])); lg.appendChild(x); });
    m.appendChild(lg);
    m.appendChild(chart(m, gs, line, l, under, s, soc ? {k: k, sw: sw, h: h} : null));
    // the same numbers as a table (screen readers, and exact values)
    var cols = (soc ? SOC_COLS[s] || [s, 'min'] :
      [s].concat(pos === 'QB' ? ['pass_att', 'pass_cmp'] : pos === 'RB' ? ['rush_att', 'tgt'] : ['tgt', 'rec']))
      .filter(function (c, i, a) { return a.indexOf(c) === i && (c === s || h.cols.indexOf(c) >= 0); });
    var det = mk('details', 'ph-log'), tb = mk('table', 'bk'), hr = mk('tr'), body = mk('tbody');
    det.appendChild(mk('summary', null, (soc ? 'Match by match (' : 'Game by game (') + n + ')'));
    [soc ? 'Date' : 'Wk', 'Opp'].concat(cols.map(function (c) { return SHORT[c] || c; }), ['']).forEach(function (t) { hr.appendChild(mk('th', null, t)); });
    var th = mk('thead'); th.appendChild(hr); tb.appendChild(th);
    gs.slice().reverse().forEach(function (g) {
      var tr = mk('tr'), oc = mk('td', null, g.opp);
      oc.title = g.opp;
      tr.appendChild(mk('td', null, soc ? day(g.wk) : String(g.wk))); tr.appendChild(oc);
      cols.forEach(function (c) {
        var v = val(h, g.r, c);
        tr.appendChild(mk('td', null, v == null ? '-' : String(v) + (c === 'min' && val(h, g.r, 'st') === 0 ? ' sub' : '')));
      });
      var rc = mk('td', g.hit ? 'ok' : 'no');
      rc.appendChild(mk('span', null, g.hit ? '✓' : '✗')); rc.firstChild.setAttribute('aria-hidden', 'true');
      rc.appendChild(mk('span', 'sr', g.hit ? 'hit' : 'missed'));
      tr.appendChild(rc); body.appendChild(tr);
    });
    tb.appendChild(body); det.appendChild(tb); m.appendChild(det);
  }
  // one bar a game (newest right) against the line: the bet's side hit (green) or not (grey).
  // o: a soccer milestone ({k, sw: socWords, h: his season}): dates under the bars, minutes in the tooltips
  function chart(m, gs, line, l, under, s, o) {
    var wrap = mk('div', 'ph-chart'), tip = mk('div', 'ph-tip'), td = s === 'td', soc = !!o;
    tip.hidden = true;
    var W = Math.max(260, Math.round(m.clientWidth || 320)), H = 164, L = 30, R = 6, T = 18, B = 22;
    var pw = W - L - R, ph = H - T - B, n = gs.length;
    var hi = Math.max(line, Math.max.apply(null, gs.map(function (g) { return g.v; })), 1);
    var st = step(hi / 3), top = Math.ceil(hi * 1.08 / st) * st;
    function y(v) { return T + ph - ph * v / top; }
    var svg = sv('svg', {viewBox: '0 0 ' + W + ' ' + H, width: W, height: H, 'class': 'ph-svg', role: 'group',
      'aria-label': 'His ' + (STAT[s] || s) + (soc ? ' each match this season, against ' + o.k + '+' :
        ' each game this season, against the line ' + l)});
    for (var t = 0; t <= top + 1e-9; t += st) {
      svg.appendChild(sv('line', {x1: L, x2: W - R, y1: y(t), y2: y(t), 'class': t === 0 ? 'base' : 'grid'}));
      svg.appendChild(sv('text', {x: L - 6, y: y(t) + 3.5, 'text-anchor': 'end', 'class': 'tick'}, num(t)));
    }
    var band = pw / n, bw = Math.min(24, Math.max(3, band * 0.66)), bars = [];
    // the labels under the bars (weeks, or soccer dates): every one that fits, counted back from the newest
    var caps = gs.map(function (g) { return soc ? day(g.wk, true) : String(g.wk); });
    var every = Math.max(1, Math.ceil((6 * Math.max.apply(null, caps.map(function (c) { return c.length; })) + 2) / band));
    gs.forEach(function (g, i) {
      var cx = L + band * (i + 0.5), x0 = cx - bw / 2, x1 = cx + bw / 2, yb = y(0);
      var yt = Math.min(y(g.v), yb - 2), r = Math.min(4, bw / 2, yb - yt);
      var b = sv('path', {'class': 'bar ' + (g.hit ? 'hit' : 'miss'), d: 'M' + x0 + ',' + yb + 'L' + x0 + ',' + (yt + r) +
        'Q' + x0 + ',' + yt + ' ' + (x0 + r) + ',' + yt + 'L' + (x1 - r) + ',' + yt + 'Q' + x1 + ',' + yt + ' ' + x1 + ',' +
        (yt + r) + 'L' + x1 + ',' + yb + 'Z'});
      svg.appendChild(b); bars.push(b);
      if ((n - 1 - i) % every === 0)
        svg.appendChild(sv('text', {x: cx, y: H - 6, 'text-anchor': 'middle', 'class': 'cap'}, caps[i]));
    });
    var yl = y(line), last = gs[n - 1], vy = Math.max(11, Math.min(y(last.v), y(0) - 2) - 5);
    svg.appendChild(sv('line', {x1: L, x2: W - R, y1: yl, y2: yl, 'class': 'ref'}));
    var clash = Math.abs(vy - (yl - 4)) < 13;  // the newest bar's label sits at the right end too
    svg.appendChild(sv('text', {x: clash ? L + 4 : W - R, y: yl - 4, 'text-anchor': clash ? 'start' : 'end', 'class': 'reflab'},
      td ? '1+ TD' : soc ? o.k + '+' : 'Line ' + l));
    svg.appendChild(sv('text', {x: L + band * (n - 0.5), y: vy, 'text-anchor': 'middle', 'class': 'vlab'}, String(last.v)));
    gs.forEach(function (g, i) {
      var said = td ? (g.v >= 1 ? 'scored' : 'no TD') : soc ? (g.hit ? o.sw[1] : o.sw[2]).toLowerCase() :
        g.v > line ? 'over' : g.v < line ? 'under' : 'on the line';
      var mn = soc ? val(o.h, g.r, 'min') : null, sub = soc && val(o.h, g.r, 'st') === 0;
      var when = soc ? day(g.wk) : 'Week ' + g.wk, vs = g.opp ? ' vs ' + g.opp : '';
      var hb = sv('rect', {x: L + band * i, y: T, width: band, height: ph, 'class': 'hitbox', tabindex: '0', role: 'img',
        'aria-label': when + vs + ': ' + g.v + ' ' + (STAT[s] || s) + ', ' + said +
          (soc && mn != null ? ', ' + mn + ' minutes' + (sub ? ' off the bench' : '') : '')});
      function on() {
        bars.forEach(function (b, j) { b.classList.toggle('on', j === i); });
        tip.textContent = '';
        tip.appendChild(mk('b', null, String(g.v)));
        tip.appendChild(document.createTextNode((soc ? when : 'Wk ' + g.wk) + vs + ' · ' + said + (g.hit ? ' ✓' : '') +
          (soc && mn != null ? ' · ' + mn + ' min' + (sub ? ' off the bench' : '') : '')));
        tip.hidden = false;
        var sc = (svg.getBoundingClientRect().width || W) / W, cw = wrap.clientWidth, tw = tip.offsetWidth;
        tip.style.left = Math.max(0, Math.min(cw - tw, (L + band * (i + 0.5)) * sc - tw / 2)) + 'px';
        tip.style.top = Math.max(0, Math.min(y(g.v), y(0) - 2) * sc - tip.offsetHeight - 8) + 'px';
      }
      function off() { tip.hidden = true; bars[i].classList.remove('on'); }
      hb.addEventListener('mouseenter', on); hb.addEventListener('focus', on); hb.addEventListener('click', on);
      hb.addEventListener('mouseleave', off); hb.addEventListener('blur', off);
      svg.appendChild(hb);
    });
    wrap.appendChild(svg); wrap.appendChild(tip);
    return wrap;
  }
  // tapping (or Enter on) a prop line opens its sheet; Esc or the backdrop closes a sheet; Tab stays inside it
  document.addEventListener('click', function (e) {
    if (!e.target.closest || e.target.closest('a, button, summary')) return;
    var r = e.target.closest('[data-bp]');
    if (r) { window.bmProp(r); return; }
    var t = e.target.closest('.spboard tbody tr');  // a soccer board row: the price tapped, if one was
    if (t) bmSoc(t, e.target.closest('.ms'));
  });
  document.addEventListener('keydown', function (e) {
    var box = document.getElementById('bmsheet'), open = box && !box.hidden;
    if (open && e.key === 'Escape') { window.bmSheetClose(); return; }
    if (open && e.key === 'Tab') {
      var f = box.querySelectorAll('button, [href], summary, [tabindex="0"]');
      if (!f.length) return;
      var a = f[0], z = f[f.length - 1], cur = document.activeElement;
      if (e.shiftKey && (cur === a || cur === box.querySelector('.bs-panel'))) { z.focus(); e.preventDefault(); }
      else if (!e.shiftKey && cur === z) { a.focus(); e.preventDefault(); }
      return;
    }
    if (!open && (e.key === 'Enter' || e.key === ' ') && e.target.matches &&
        e.target.matches('[data-bp], [data-tap], .spboard tbody tr')) {
      e.preventDefault();
      if (e.target.matches('[data-bp]')) window.bmProp(e.target);
      else if (e.target.matches('.spboard tbody tr')) bmSoc(e.target, null);
      else e.target.click();
    }
  });
})();
"""

CSS = r"""
/* ================================================================== tokens
   Navy, graphite and slate with warm-white text and one teal accent (audit/design/DESIGN_PLAN.md). Text colours
   are 4.5:1 or better on every surface; the chart colours (home/model, away/market) pass the dataviz validator in
   both themes; draw is a neutral. */
:root {
  color-scheme: light;
  --font: 'Inter', system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;
  --bg: #f6f5f1;
  --surface: #ffffff; --surface-2: #f9f8f5; --surface-3: #efede7;
  --ink: #142033; --ink-2: #3a4658; --muted: #626c7d;
  --line: #e4e1d9; --line-2: #d3cfc4;
  --brand: #0c6f66; --brand-2: #0c6f66; --brand-soft: rgba(12,111,102,.08); --ring: rgba(12,111,102,.30);
  --on: #0c6f66; --on-ink: #ffffff;
  --good: #15803d; --good-ink: #166534; --good-soft: #eef6f0; --good-line: #c5e3ce; --good-row: #f4f9f5; --good-row-h: #e9f3ec;
  --bad: #b42318; --bad-ink: #9b1c1c; --bad-soft: #fbf1ef; --bad-line: #f0ccc7; --bad-row: #fcf5f3; --bad-row-h: #f8e9e6;
  --hit: #15803d; --miss: #b42318;
  --warn: #b45309; --warn-ink: #8a4b08; --warn-soft: #fdf6e9; --warn-line: #f0d9ae;
  --orange-ink: #9a3412; --orange-soft: #fcefe6;
  --lean: #4f52c9; --lean-ink: #3b3fa8; --lean-soft: #f1f1fb; --lean-line: #d3d4f2;
  --live: #c8102e;
  --c-home: #2f6bd8; --c-draw: #7c8596; --c-away: #c2570c;      /* validated pair + neutral draw */
  --c-model: #2f6bd8; --c-books: #c2570c;                        /* validated pair (charts) */
  --hero-ink: var(--ink); --hero-muted: var(--muted); --hero-sub: var(--ink-2);
  --appbar: #0b1220; --appbar-ink: #ece7de; --appbar-muted: #a7b1c2; --appbar-line: rgba(236,231,222,.10);
  --appbar-accent: #2fb5a5;
  --shadow-1: none;
  --shadow-2: 0 10px 28px -14px rgba(20,32,51,.22);
  --shadow-3: 0 24px 48px -20px rgba(20,32,51,.38);
  --r: 10px; --r-lg: 12px;
  --ease: cubic-bezier(.2,.8,.2,1);
  --sticky-top: 84px;
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --bg: #0b1220;
  --surface: #111a2b; --surface-2: #16213a; --surface-3: #1c2944;
  --ink: #ece7de; --ink-2: #b8c0cc; --muted: #8d97a8;
  --line: #22304a; --line-2: #2e3e5c;
  --brand: #2fb5a5; --brand-2: #2fb5a5; --brand-soft: rgba(47,181,165,.12); --ring: rgba(47,181,165,.38);
  --on: #2fb5a5; --on-ink: #062a26;
  --good: #3fb37f; --good-ink: #7fd3a8; --good-soft: rgba(63,179,127,.12); --good-line: rgba(63,179,127,.30);
  --good-row: rgba(63,179,127,.07); --good-row-h: rgba(63,179,127,.12);
  --bad: #e5675c; --bad-ink: #f29c94; --bad-soft: rgba(229,103,92,.12); --bad-line: rgba(229,103,92,.30);
  --bad-row: rgba(229,103,92,.07); --bad-row-h: rgba(229,103,92,.12);
  --hit: #3fb37f; --miss: #e5675c;
  --warn: #e0a43a; --warn-ink: #ebc277; --warn-soft: rgba(224,164,58,.10); --warn-line: rgba(224,164,58,.28);
  --orange-ink: #f4b387; --orange-soft: rgba(234,120,50,.13);
  --lean: #8f95ee; --lean-ink: #b9bef7; --lean-soft: rgba(143,149,238,.12); --lean-line: rgba(143,149,238,.30);
  --live: #ff7a8a;
  --c-home: #4c8df0; --c-draw: #7d899c; --c-away: #d9822f;      /* dark steps, validated on #111a2b and #0b1220 */
  --c-model: #4c8df0; --c-books: #d9822f;
  --shadow-1: none;
  --shadow-2: 0 12px 28px -14px rgba(0,0,0,.6);
  --shadow-3: 0 26px 52px -18px rgba(0,0,0,.75);
}
:root, :root[data-bs-theme] {
  --bs-body-font-family: var(--font); --bs-body-bg: var(--bg); --bs-body-color: var(--ink);
  --bs-emphasis-color: var(--ink); --bs-secondary-color: var(--muted); --bs-border-color: var(--line);
  --bs-tertiary-bg: var(--surface-2); --bs-secondary-bg: var(--surface-3); --bs-heading-color: var(--ink);
  --bs-link-color: var(--brand); --bs-link-hover-color: var(--brand); --bs-link-color-rgb: 12,111,102;
}
:root[data-theme="dark"] { --bs-link-color-rgb: 47,181,165; }
:root:root { --shiny-spinner-color: var(--brand); --shiny-pulse-height: 3px;
  --shiny-pulse-background: linear-gradient(90deg, rgba(47,181,165,0), #2fb5a5, rgba(47,181,165,0)); }

/* ================================================================== base */
html { scroll-behavior: smooth; -webkit-text-size-adjust: 100%; }
body {
  font-family: var(--font); color: var(--ink); background-color: var(--bg);
  -webkit-font-smoothing: antialiased; -moz-osx-font-smoothing: grayscale; letter-spacing: -0.004em;
}
h1, h2, h3, h4, h5, h6 { color: var(--ink); letter-spacing: -0.015em; font-weight: 650; }
.num, .sc, .score, td, .v, .t { font-variant-numeric: tabular-nums; }
a { color: var(--brand); }
::selection { background: var(--brand-soft); }
:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
* { scrollbar-width: thin; scrollbar-color: var(--line-2) transparent; }
::-webkit-scrollbar { width: 10px; height: 10px; }
::-webkit-scrollbar-thumb { background: var(--line-2); border-radius: 999px; border: 3px solid transparent; background-clip: content-box; }
::-webkit-scrollbar-track { background: transparent; }
.muted { color: var(--muted) !important; }
html.theme-anim *, html.theme-anim *::before, html.theme-anim *::after {
  transition: background-color .35s var(--ease), border-color .35s var(--ease), color .35s var(--ease),
              fill .35s var(--ease), stroke .35s var(--ease), box-shadow .35s var(--ease) !important; }

/* ================================================================== motion */
@keyframes bm-in { from { opacity: 0; transform: translateY(8px); } to { opacity: 1; transform: none; } }
@keyframes bm-slide { from { opacity: 0; transform: translateX(36px); } to { opacity: 1; transform: none; } }
@keyframes bm-reveal { from { clip-path: inset(0 100% 0 0); } to { clip-path: inset(0 0 0 0); } }
@keyframes bm-grow { from { transform: scaleX(0); } to { transform: scaleX(1); } }
@keyframes bm-pulse { 0% { box-shadow: 0 0 0 0 rgba(200,16,46,.5); } 70% { box-shadow: 0 0 0 6px rgba(200,16,46,0); }
                      100% { box-shadow: 0 0 0 0 rgba(200,16,46,0); } }
@keyframes bm-bump { 0% { transform: scale(1); } 35% { transform: scale(1.35); color: var(--brand); } 100% { transform: scale(1); } }
@keyframes bm-toast { from { opacity: 0; transform: translateY(16px) scale(.98); } to { opacity: 1; transform: none; } }
@keyframes bm-spin { to { transform: rotate(360deg); } }
/* fill-mode backwards, not both: a transform left in place would trap the phone's full-screen game page */
.tab-content > .tab-pane.active, .sec.on { animation: bm-in .36s var(--ease) backwards; }
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after { animation-duration: .01ms !important; animation-iteration-count: 1 !important;
                           transition-duration: .01ms !important; scroll-behavior: auto !important; } }

/* ================================================================== PC app: navbar */
.navbar {
  position: sticky; top: 0; z-index: 1030; min-height: 60px; padding: 8px 0;
  background: var(--appbar) !important; border-bottom: 1px solid var(--appbar-line);
}
.navbar > .container-fluid { max-width: 1480px; gap: 6px; }
.navbar .navbar-brand { display: flex; align-items: center; padding: 0; margin-right: 18px; color: var(--appbar-ink) !important; }
.brand { display: inline-flex; align-items: center; gap: 9px; }
.brand-mark { width: 30px; height: 30px; border-radius: 8px; display: grid; place-items: center; flex: none;
  background: linear-gradient(150deg, #2fb5a5 0%, #0e7a70 100%); }
.brand-mark svg { width: 20px; height: 20px; display: block; }
.brand-name { font-weight: 700; font-size: 1.06rem; letter-spacing: -.02em; color: var(--appbar-ink); }
.navbar .navbar-nav { align-items: center; gap: 2px; }
.navbar .nav-link { color: var(--appbar-muted) !important; font-weight: 550; font-size: .9rem; padding: 8px 12px !important;
  border-radius: 0; border: 0 !important; transition: color .15s var(--ease), box-shadow .15s var(--ease); }
.navbar .nav-link:hover { color: var(--appbar-ink) !important; }
.navbar .nav-link.active { color: var(--appbar-ink) !important; box-shadow: inset 0 -2px 0 var(--appbar-accent); }
.navbar .nav-link::after { display: none !important; }
.navbar-toggler { border: 1px solid rgba(236,231,222,.22) !important; border-radius: 8px; }
.navbar-toggler-icon { filter: invert(1); }
@media (max-width: 991px) {
  .navbar .navbar-collapse { padding: 8px 0 4px; }
  .navbar .navbar-nav { align-items: stretch; }
  .navbar .btn-run, .navbar .btn-upd { display: none !important; }
}

/* buttons */
.btn-run, .btn-run-m {
  display: inline-flex; align-items: center; justify-content: center; gap: 8px;
  background: #2fb5a5 !important; color: #062a26 !important; border: 0 !important;
  font-weight: 650; letter-spacing: -.01em; border-radius: 8px; padding: 7px 16px;
  transition: filter .15s, transform .15s var(--ease); }
.btn-run:hover, .btn-run-m:hover { filter: brightness(1.07); }
.btn-upd { display: inline-flex; align-items: center; gap: 8px; margin-right: 6px; border-radius: 8px; padding: 7px 14px;
  background: transparent !important; border: 1px solid rgba(236,231,222,.22) !important; color: var(--appbar-ink) !important;
  font-weight: 550; transition: background-color .15s, transform .15s var(--ease); }
.btn-upd:hover { background: rgba(236,231,222,.08) !important; }
.btn-upd-m { display: inline-flex; align-items: center; justify-content: center; gap: 8px; border-radius: 8px;
  background: var(--surface) !important; border: 1px solid var(--line-2) !important; color: var(--ink) !important;
  font-weight: 600; transition: transform .15s var(--ease), border-color .15s; }
.btn-upd-m:hover { border-color: var(--brand) !important; }
.btn-run:active, .btn-run-m:active, .btn-upd:active, .btn-upd-m:active { transform: scale(.97); }
.btn-run:disabled, .btn-run-m:disabled, .btn-upd:disabled, .btn-upd-m:disabled { opacity: .72; }
.btn-run:disabled::before, .btn-run-m:disabled::before, .btn-upd:disabled::before, .btn-upd-m:disabled::before {
  content: ""; width: 13px; height: 13px; border-radius: 50%; border: 2px solid currentColor; border-right-color: transparent;
  animation: bm-spin .7s linear infinite; }
.btn-primary, .btn-default, .btn-secondary, .btn-outline-secondary {
  border-radius: 8px; font-weight: 600; padding: 7px 16px; transition: background-color .15s, border-color .15s, transform .15s var(--ease); }
.btn-default { background: var(--surface); border: 1px solid var(--line-2); color: var(--ink); }
.btn-default:hover { border-color: var(--brand); color: var(--ink); background: var(--surface); }
.btn.btn-primary { background: var(--on); border-color: var(--on); color: var(--on-ink); }
.btn.btn-primary:hover { background: var(--on); border-color: var(--on); color: var(--on-ink); filter: brightness(1.08); }
.btn:active { transform: scale(.98); }
.run-m-wrap { display: flex; gap: 10px; margin: 0 0 12px; }
.run-m-wrap .btn { flex: 1; padding: 10px 12px; font-size: .92rem; }
@media (min-width: 992px) { .run-m-wrap { display: none; } }

.theme-btn { width: 36px; height: 36px; padding: 0; border-radius: 8px; display: inline-grid; place-items: center; flex: none;
  border: 1px solid rgba(236,231,222,.18); background: transparent; color: var(--appbar-ink); cursor: pointer;
  transition: background-color .15s; }
.theme-btn:hover { background: rgba(236,231,222,.08); }
.theme-btn:active { transform: scale(.94); }
.theme-btn svg { width: 18px; height: 18px; }
.theme-btn .i-sun { display: none; }
:root[data-theme="dark"] .theme-btn .i-sun { display: block; }
:root[data-theme="dark"] .theme-btn .i-moon { display: none; }

/* page frame */
.bslib-page-navbar > .container-fluid, body > .container-fluid { max-width: 1480px; margin: 0 auto; padding: 18px 20px 56px; }
.statusline { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 2px 0 16px; }
.schip { display: inline-flex; align-items: center; gap: 6px; min-height: 28px; padding: 3px 10px; border-radius: 8px;
  background: var(--surface); border: 1px solid var(--line); color: var(--muted); font-size: .8rem; font-weight: 500; }
.schip b { color: var(--ink); font-weight: 650; }
.schip .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--good); box-shadow: 0 0 0 3px var(--good-soft); flex: none; }
.schip .dot.old { background: var(--warn); box-shadow: 0 0 0 3px var(--warn-soft); }
.schip.hl { background: var(--good-soft); border-color: var(--good-line); color: var(--good-ink); }
.schip.hl b { color: var(--good-ink); }
.pagehint, .hintro { color: var(--muted); font-size: .88rem; margin: 2px 2px 12px; line-height: 1.55; max-width: 920px; }

/* chips: leagues, sports */
#league .shiny-options-group, #kind .shiny-options-group, #h_sport .shiny-options-group { display: flex; flex-wrap: wrap; gap: 8px; }
#league label.radio-inline, #kind label.radio-inline, #h_sport label.radio-inline { padding: 0; margin: 0; cursor: pointer; }
#league input[type=radio], #kind input[type=radio], #h_sport input[type=radio] { position: absolute; opacity: 0; pointer-events: none; }
#league label.radio-inline span, #kind label.radio-inline span, #h_sport label.radio-inline span, .chips button {
  display: inline-flex; align-items: center; height: 32px; padding: 0 12px; border-radius: 8px; cursor: pointer;
  border: 1px solid var(--line); background: var(--surface); color: var(--ink-2); font-weight: 550; font-size: .84rem;
  font-family: inherit; transition: background-color .15s var(--ease), color .15s var(--ease), border-color .15s; }
#league label.radio-inline span:hover, #kind label.radio-inline span:hover, #h_sport label.radio-inline span:hover,
.chips button:hover {
  border-color: var(--line-2); color: var(--ink); }
#league input[type=radio]:checked + span, #kind input[type=radio]:checked + span, #h_sport input[type=radio]:checked + span,
.chips button.on {
  background: var(--on); border-color: var(--on); color: var(--on-ink); }
#league input[type=radio]:focus-visible + span, #kind input[type=radio]:focus-visible + span,
#h_sport input[type=radio]:focus-visible + span { outline: 2px solid var(--brand); outline-offset: 2px; }
#league, #kind { margin-bottom: 4px; }
.chips button .n { margin-left: 6px; opacity: .72; font-variant-numeric: tabular-nums; }
.kchips { margin-top: 2px; }
.hfilt { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin: 6px 0; }
.hfilt .form-group, .hfilt .shiny-input-container { margin: 0; width: auto; }
.hfilt > div, #h_filters > div { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
#h_status { color: var(--muted); font-size: .84rem; margin: 6px 2px; }

/* ================================================================== game list */
.daygroup { display: flex; align-items: center; gap: 10px; font-size: .7rem; font-weight: 650; letter-spacing: .08em;
  text-transform: uppercase; color: var(--muted); margin: 20px 2px 8px; }
.daygroup::after { content: ""; flex: 1; height: 1px; background: var(--line); }
.daygroup:first-child { margin-top: 6px; }
.gcard { position: relative; background: var(--surface); border: 1px solid var(--line); border-radius: var(--r-lg);
  padding: 11px 14px 11px; margin-bottom: 8px; cursor: pointer; transition: border-color .15s var(--ease), background-color .15s; }
.gcard:hover { border-color: var(--line-2); }
.gcard:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.gcard.active { border-color: var(--brand); box-shadow: inset 3px 0 0 var(--brand); }
.gtop { display: flex; justify-content: space-between; align-items: center; gap: 8px; font-size: .76rem; color: var(--muted); }
.gtop > span:first-child { display: inline-flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.compchip { background: var(--surface-3); color: var(--ink-2); border-radius: 5px; padding: 1px 7px; font-weight: 600;
  font-size: .68rem; letter-spacing: .02em; }
.gstat { font-weight: 550; }
.live { color: var(--live) !important; font-weight: 700; display: inline-flex; align-items: center; gap: 6px; }
.live::before { content: ""; width: 7px; height: 7px; border-radius: 50%; background: var(--live); flex: none;
  animation: bm-pulse 1.6s ease-out infinite; }
.trow { display: flex; align-items: center; gap: 10px; margin-top: 8px; }
.trow img, .trow .nologo { width: 26px; height: 26px; object-fit: contain; flex: none; }
.trow .nm { font-weight: 600; flex: 1; min-width: 0; font-size: .95rem; color: var(--ink); white-space: nowrap;
  overflow: hidden; text-overflow: ellipsis; }
.trow .rec { color: var(--muted); font-size: .74rem; font-variant-numeric: tabular-nums; }
.trow .sc { display: inline-block; font-weight: 700; font-size: 1.1rem; min-width: 24px; text-align: right;
  font-variant-numeric: tabular-nums; }
.trow.lose .nm, .trow.lose .sc { color: var(--muted); font-weight: 550; }
.trow.lose img { opacity: .5; filter: grayscale(.5); }
.nologo { display: inline-grid; place-items: center; border-radius: 50%; background: var(--surface-3); color: var(--muted);
  font-size: .56rem; font-weight: 700; letter-spacing: .02em; }
.bump { animation: bm-bump .7s var(--ease); }
/* the card's chances: a thin bar split home / (draw) / away, its numbers labelled underneath */
.pstrip { margin-top: 10px; }
.pbar { display: flex; gap: 2px; height: 6px; border-radius: 3px; overflow: hidden; background: var(--surface-3); }
.pbar i { display: block; height: 100%; min-width: 2px; }
.pbar i.h, .seg.h { background: var(--c-home); } .pbar i.d, .seg.d { background: var(--c-draw); }
.pbar i.a, .seg.a { background: var(--c-away); }
.plab { display: flex; justify-content: space-between; gap: 8px; margin-top: 5px; font-size: .76rem; color: var(--ink-2);
  font-variant-numeric: tabular-nums; }
.plab span { display: inline-flex; align-items: center; gap: 5px; min-width: 0; white-space: nowrap; }
.plab span b { color: var(--ink); font-weight: 650; }
.plab .sw { width: 8px; height: 8px; border-radius: 2px; flex: none; }
.plab .src { color: var(--muted); }
.gline { margin-top: 8px; padding-top: 8px; border-top: 1px solid var(--line); font-size: .8rem; color: var(--ink-2);
  display: flex; justify-content: space-between; gap: 2px 12px; flex-wrap: wrap; }
.gline b { color: var(--ink); font-weight: 600; }
.gline > span:last-child { color: var(--muted); }
.gmeta { display: flex; flex-wrap: wrap; gap: 2px 10px; margin-top: 6px; font-size: .74rem; color: var(--muted); }
.qdot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-right: 5px; vertical-align: 1px;
  background: var(--good); }
.qdot.part { background: var(--warn); } .qdot.none { background: var(--line-2); }
.bline { margin-top: 8px; display: flex; align-items: center; gap: 6px 8px; flex-wrap: wrap; font-size: .82rem;
  color: var(--ink-2); background: var(--surface-2); border: 1px solid var(--line); border-radius: 8px; padding: 6px 9px; }
.bline .bb { font-weight: 650; color: var(--ink); }
.bline .bm { color: var(--muted); }
.bline .bres { margin-left: auto; }
.vbadge { background: var(--good-soft); color: var(--good-ink); border: 1px solid var(--good-line); border-radius: 5px;
  padding: 0 7px; font-weight: 700; font-size: .66rem; letter-spacing: .03em; white-space: nowrap; }
.kchip { display: inline-flex; align-items: center; border-radius: 5px; padding: 1px 7px; font-weight: 700; font-size: .63rem;
  letter-spacing: .05em; white-space: nowrap; border: 1px solid transparent; line-height: 1.5; }
.kchip.rec { background: var(--good-soft); color: var(--good-ink); border-color: var(--good-line); }
.kchip.lean { background: var(--lean-soft); color: var(--lean-ink); border-color: var(--lean-line); }
.kchip.neg { background: var(--surface-3); color: var(--ink-2); border-color: var(--line); }
.kchip.away { background: var(--bad-soft); color: var(--bad-ink); border-color: var(--bad-line); }
.pmark { margin-left: 2px; }

/* ================================================================== game page */
.detail { background: var(--surface); border: 1px solid var(--line); border-radius: var(--r-lg); padding: 20px 20px 16px;
  animation: bm-in .2s var(--ease) backwards; }
@media (min-width: 992px) {
  .detail { position: sticky; top: var(--sticky-top); max-height: calc(100vh - var(--sticky-top) - 16px);
    overflow-y: auto; overscroll-behavior: contain; }
  .mobile-only { display: none !important; }
}
.backlink { display: inline-flex; align-items: center; gap: 6px; color: var(--brand); font-weight: 600; cursor: pointer;
  font-size: .94rem; margin-bottom: 14px; padding: 6px 12px 6px 9px; border-radius: 8px; background: var(--brand-soft);
  border: 0; font-family: inherit; }
@media (max-width: 991px) {
  #game_detail { display: none; }
  body.show-detail #game_detail { display: block; position: fixed; inset: 0; z-index: 1040; overflow-y: auto;
    overscroll-behavior: contain; background: var(--bg); padding: 10px 10px 40px; animation: bm-slide .32s var(--ease) backwards; }
  .gcard.active { border-color: var(--line); box-shadow: var(--shadow-1); }  /* no side-by-side page on phones */
  body.show-detail { overflow: hidden; }
  body.show-detail .backlink { position: sticky; top: 0; z-index: 5; background: var(--surface); border: 1px solid var(--line);
    box-shadow: var(--shadow-2); }
}
.dhead { display: grid; grid-template-columns: 1fr auto 1fr; align-items: center; gap: 12px; }
.hteam { text-align: center; min-width: 0; }
.hteam img, .hteam .nologo { width: 56px; height: 56px; object-fit: contain; }
.hteam .nologo { font-size: .85rem; }
.hteam .big { font-weight: 650; font-size: 1.06rem; margin-top: 6px; letter-spacing: -.01em;
  overflow-wrap: anywhere; -webkit-hyphens: auto; hyphens: auto; }
@media (max-width: 420px) { .hteam .big { font-size: .96rem; } }
.hteam .rec { color: var(--muted); font-size: .8rem; }
.hmid { text-align: center; min-width: 120px; }
.hmid .score { font-size: 2rem; font-weight: 700; letter-spacing: -.02em; line-height: 1.1; font-variant-numeric: tabular-nums; }
.hmid .when { color: var(--muted); font-size: .78rem; margin-top: 3px; }
.headline { position: relative; margin: 16px 0 12px; padding: 14px 16px; border-radius: var(--r);
  background: var(--surface-2); border: 1px solid var(--line); color: var(--ink); }
.headline .row2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 12px 18px; }
.headline .k { color: var(--muted); font-size: .66rem; font-weight: 650; text-transform: uppercase; letter-spacing: .08em; }
.headline .v { font-size: 1.12rem; font-weight: 650; margin-top: 3px; letter-spacing: -.01em; font-variant-numeric: tabular-nums; }
.headline .vp { display: inline-block; margin-left: 7px; padding: 0 7px; border-radius: 5px; vertical-align: 2px;
  background: var(--surface-3); color: var(--ink-2); font-size: .7rem; font-weight: 600; letter-spacing: 0; }
.headline .vsub { color: var(--muted); font-size: .74rem; font-weight: 500; margin-top: 2px; }
.headline .sub { color: var(--ink-2); margin-top: 10px; font-size: .86rem; line-height: 1.5; }
.verdict { background: var(--surface); border: 1px solid var(--line); border-radius: 8px;
  padding: 8px 11px; margin-top: 10px; font-size: .86rem; }
.reco { position: relative; overflow: hidden; margin-top: 12px; padding: 12px 14px 11px 17px; border-radius: var(--r);
  background: var(--good-soft); border: 1px solid var(--good-line); }
.reco::before { content: ""; position: absolute; left: 0; top: 0; bottom: 0; width: 3px; background: var(--good); }
.reco .b { font-size: 1.2rem; font-weight: 700; letter-spacing: -.01em; margin: 3px 0 4px; color: var(--ink); }
.reco.lean-box.lean { background: var(--lean-soft); border-color: var(--lean-line); }
.reco.lean-box.lean::before { background: var(--lean); }
.reco.lean-box.neg { background: var(--surface-2); border-color: var(--line); }
.reco.lean-box.neg::before { background: var(--line-2); }
.reco.lean-box.away { background: var(--bad-soft); border-color: var(--bad-line); }
.reco.lean-box.away::before { background: var(--bad); }
.sect { margin-top: 20px; overflow-x: auto; }
.sect h6, .hcard h6 { font-weight: 650; text-transform: uppercase; letter-spacing: .08em; font-size: .68rem; color: var(--muted);
  margin-bottom: 10px; }
.barlabel { font-size: .75rem; color: var(--ink-2); font-weight: 550; margin: 10px 0 5px; }
/* the game page's chance bars: one thin bar per stream, the numbers written beside it (never inside the colour) */
.bar { display: flex; gap: 2px; height: 10px; border-radius: 4px; overflow: hidden; background: var(--surface-3); }
.bar div { min-width: 2px; }
.bar div span { display: none; }
.prow { display: grid; grid-template-columns: 112px 1fr; align-items: center; gap: 4px 12px; margin: 8px 0; }
.prow .who { font-size: .78rem; color: var(--ink-2); font-weight: 550; }
.prow .who small { display: block; color: var(--muted); font-weight: 400; font-size: .7rem; }
.prow .nums { grid-column: 2; display: flex; justify-content: space-between; gap: 8px; font-size: .78rem;
  color: var(--ink-2); font-variant-numeric: tabular-nums; }
.prow .nums b { color: var(--ink); font-weight: 650; }
.plegend { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: .76rem; color: var(--ink-2); margin: 2px 0 4px; }
.plegend span { display: inline-flex; align-items: center; gap: 6px; }
.plegend i { width: 10px; height: 10px; border-radius: 2px; display: inline-block; }
.mbar { display: flex; align-items: center; gap: 10px; font-size: .82rem; margin: 5px 0; font-variant-numeric: tabular-nums; }
.mbar .lbl { width: 120px; color: var(--ink-2); flex: none; }
.mbar .fill { height: 8px; border-radius: 0 4px 4px 0; background: var(--c-home); }
.mbar .fill.a { background: var(--c-away); } .mbar .fill.d { background: var(--c-draw); }
table.bk { width: 100%; border-collapse: separate; border-spacing: 0; font-size: .85rem; font-variant-numeric: tabular-nums; }
table.bk th { text-align: left; color: var(--muted); font-weight: 650; font-size: .66rem; text-transform: uppercase;
  letter-spacing: .07em; background: var(--surface-2); border-bottom: 1px solid var(--line); padding: 7px 10px; white-space: nowrap; }
table.bk th:first-child { border-top-left-radius: 6px; }
table.bk th:last-child { border-top-right-radius: 6px; }
table.bk td { border-bottom: 1px solid var(--line); padding: 9px 10px; vertical-align: top; color: var(--ink); background: transparent;
  transition: background-color .15s; }
table.bk tbody tr:last-child td { border-bottom: 0; }
table.bk tbody tr:hover td { background: var(--surface-2); }
table.bk td small { color: var(--muted); display: block; font-size: .76rem; margin-top: 1px; }
table.props tr.pgroup td { background: var(--surface-2); padding-top: 11px; }
table.props tr.pgroup td small { display: inline; margin-left: 8px; }
table.props td .kchip { margin-right: 2px; }
table.props td small.pctx { margin-top: 3px; line-height: 1.4; white-space: normal; }
table.props td .ms, .bs-dl .ms { display: flex; flex-wrap: wrap; align-items: baseline; column-gap: 8px; row-gap: 2px; }
table.props td .ms + .ms, .bs-dl .ms + .ms { margin-top: 4px; }
table.props td .ms .k, .bs-dl .ms .k { color: var(--muted); font-weight: 700; min-width: 3.2em; }
table.props td .ms i, .bs-dl .ms i { font-style: normal; color: var(--muted); font-size: .78rem; white-space: nowrap; }
table.props td .ms i.v, .bs-dl .ms i.v { color: var(--good-ink); font-weight: 700; }
.bs-dl .ms.bs-on { background: var(--brand-soft); border-radius: 6px; margin-left: -6px; margin-right: -6px; padding: 2px 6px; }
.pboard .pstats { margin-top: 6px; }
.ev-pos { color: var(--good-ink); font-weight: 800; }
.ev-neg { color: var(--muted); }
.inj { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.inj > div { background: var(--surface-2); border: 1px solid var(--line); border-radius: var(--r); padding: 11px 13px; min-width: 0; }
.injrow { font-size: .83rem; padding: 5px 0; border-bottom: 1px solid var(--line); color: var(--ink-2); }
.inj > div > .injrow:last-child { border-bottom: 0; }
.chip { display: inline-block; border-radius: 5px; padding: 0 6px; font-size: .63rem; font-weight: 700; margin-right: 6px;
  letter-spacing: .04em; text-transform: uppercase; vertical-align: 1px; }
.chip.Out, .chip.out { background: var(--bad-soft); color: var(--bad-ink); }
.chip.Doubtful { background: var(--orange-soft); color: var(--orange-ink); }
.chip.Questionable, .chip.DNP, .chip.Limited, .chip.doubt { background: var(--warn-soft); color: var(--warn-ink); }
.note { color: var(--muted); font-size: .8rem; margin-top: 12px; line-height: 1.5; }
.why { margin-top: 8px; font-size: .86rem; color: var(--ink-2); line-height: 1.5; }
.scores { display: flex; flex-wrap: wrap; gap: 6px; }
.scores span { background: var(--surface-2); border: 1px solid var(--line); border-radius: 6px; padding: 3px 9px;
  font-size: .8rem; font-variant-numeric: tabular-nums; }
/* exact scores / margins as a ranked bar list (the chance of that exact score, not of the result) */
.dist { display: grid; grid-template-columns: max-content 1fr max-content; gap: 5px 10px; align-items: center;
  font-size: .8rem; font-variant-numeric: tabular-nums; max-width: 520px; }
.dist .l { color: var(--ink-2); white-space: nowrap; }
.dist .t { height: 8px; background: var(--surface-3); border-radius: 0 4px 4px 0; overflow: hidden; }
.dist .t i { display: block; height: 100%; border-radius: 0 4px 4px 0; background: var(--c-draw); }
.dist .t i.h { background: var(--c-home); } .dist .t i.a { background: var(--c-away); }
.dist .p { color: var(--ink); font-weight: 600; text-align: right; }
.empty { background: var(--surface); border: 1px dashed var(--line-2); border-radius: var(--r-lg); padding: 32px 22px;
  text-align: center; color: var(--muted); }
.empty h4 { color: var(--ink); font-weight: 650; }
.empty .btn { margin-top: 10px; }

.panel { background: var(--surface); border: 1px solid var(--line); border-radius: var(--r-lg); padding: 14px 16px 12px; }
.earlier:not(.all) tr.more { display: none; }
.morebtn { display: block; width: 100%; margin: 8px 0 2px; padding: 8px 12px; border: 1px solid var(--line-2);
  border-radius: 8px; background: transparent; color: var(--ink); font-weight: 600; font-size: .82rem; cursor: pointer;
  font-family: inherit; }
.morebtn:hover { border-color: var(--brand); }
/* where each number came from and when (game page), and the forecast's history (ledger) */
.srcs { display: grid; grid-template-columns: max-content 1fr; gap: 5px 14px; font-size: .82rem; margin: 0; }
.srcs dt { color: var(--muted); font-weight: 550; }
.srcs dd { margin: 0; color: var(--ink-2); min-width: 0; }
.srcs .st { display: inline-flex; align-items: center; margin-right: 6px; font-weight: 600; color: var(--good-ink); }
.srcs .st.no { color: var(--muted); font-weight: 500; }
table.fhist td.up { color: var(--good-ink); } table.fhist td.down { color: var(--bad-ink); }
table.fhist td small { color: var(--muted); display: block; font-size: .72rem; }
@media (max-width: 575px) {   /* a phone: each version as a small block instead of a five-column row */
  table.fhist thead { display: none; }
  table.fhist, table.fhist tbody { display: block; }
  table.fhist tr { display: grid; grid-template-columns: 1fr auto; gap: 3px 12px; padding: 9px 0;
    border-bottom: 1px solid var(--line); }
  table.fhist tr:last-child { border-bottom: 0; }
  table.fhist td { display: block; padding: 0; border: 0; background: none; }
  /* the time and the change share the first line; chances, call and bet each get a full line below */
  table.fhist td:nth-child(1) { grid-column: 1; grid-row: 1; font-weight: 600; color: var(--ink); }
  table.fhist td:nth-child(1) small { display: inline; margin-left: 6px; font-weight: 400; }
  table.fhist td:nth-child(3) { grid-column: 2; grid-row: 1; text-align: right; white-space: nowrap; }
  table.fhist td:nth-child(2), table.fhist td:nth-child(4), table.fhist td:nth-child(5) { grid-column: 1 / -1; }
  table.fhist td[data-l]::before { content: attr(data-l) ": "; color: var(--muted); font-size: .74rem; }
  table.fhist td:nth-child(4) small, table.fhist td:nth-child(5) small { display: inline; margin-left: 6px; }
}

/* ================================================================== bets */
.bm-cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 12px; margin-bottom: 6px; }
.bm-card { position: relative; overflow: hidden; background: var(--surface); border: 1px solid var(--line);
  border-top: 3px solid var(--good); border-radius: var(--r-lg); padding: 14px 16px 14px; cursor: pointer;
  transition: border-color .15s var(--ease); }
.bm-card:hover { border-color: var(--line-2); border-top-color: var(--good); }
.bm-card:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.bm-card .bet { font-size: 1.28rem; font-weight: 700; margin: 6px 0 2px; letter-spacing: -.015em; }
.bm-card .stake { display: inline-flex; margin-top: 10px; background: var(--surface-3); color: var(--ink); border-radius: 6px;
  padding: 3px 10px; font-weight: 650; font-size: .84rem; font-variant-numeric: tabular-nums; }
/* the box over the bets: how many, the total stake, the closing-price record */
.bm-sum { background: var(--surface); border: 1px solid var(--line); border-radius: var(--r-lg); padding: 12px 14px;
  margin: 14px 0; }
.bm-sum .t { font-weight: 650; font-size: 1rem; letter-spacing: -.01em; font-variant-numeric: tabular-nums; }
.bm-sum .s { color: var(--muted); font-size: .84rem; line-height: 1.5; margin-top: 3px; }
.badge-new { background: var(--warn-soft); color: var(--warn-ink); border: 1px solid var(--warn-line); border-radius: 5px;
  padding: 0 7px; font-weight: 700; font-size: .66rem; letter-spacing: .04em; }
.badge-old { background: var(--surface-3); color: var(--ink-2); border-radius: 5px; padding: 0 7px; font-size: .66rem; font-weight: 600; }
table.allbets tr { cursor: pointer; }
table.allbets td .kchip { white-space: nowrap; }
table.allbets td small.whys { display: block; color: var(--muted); max-width: 440px; white-space: normal; line-height: 1.45; margin-top: 3px; }
.nowcell { white-space: nowrap; }

/* ================================================================== results */
.rhead h4 { font-weight: 700; letter-spacing: -.015em; margin: 4px 0 4px; }
.rhead details.rmore { margin: 4px 0 10px; }
.rhead details.rmore summary { cursor: pointer; font-size: .82rem; font-weight: 600; color: var(--brand); width: max-content; }
.rhead details.rmore summary:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; border-radius: 3px; }
.rhead details.rmore .note { margin-top: 6px; max-width: 920px; }
.rkpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; margin: 14px 0 8px; }
.rkpi, .kpi { background: var(--surface); border: 1px solid var(--line); border-radius: var(--r-lg); padding: 12px 14px; }
.rkpi .k, .kpi .k { color: var(--muted); font-size: .66rem; font-weight: 650; text-transform: uppercase; letter-spacing: .08em; }
.rkpi .v, .kpi .v { font-size: 1.3rem; font-weight: 700; letter-spacing: -.015em; margin-top: 4px; font-variant-numeric: tabular-nums; }
.rkpi .s, .kpi .s { color: var(--muted); font-size: .78rem; margin-top: 2px; }
.rkpi.pos .v { color: var(--good-ink); } .rkpi.neg .v { color: var(--bad-ink); }
.rsec { background: var(--surface); border: 1px solid var(--line); border-radius: var(--r-lg); padding: 14px 16px; margin-top: 14px; }
.shead { display: flex; justify-content: space-between; align-items: baseline; flex-wrap: wrap; gap: 8px;
  border-bottom: 1px solid var(--line); padding-bottom: 10px; }
.shead h4 { font-weight: 700; margin: 0; letter-spacing: -.015em; }
.srec { display: flex; gap: 14px; align-items: baseline; flex-wrap: wrap; color: var(--ink-2); font-size: .88rem; }
.srec .big { font-size: 1.25rem; font-weight: 700; color: var(--ink); font-variant-numeric: tabular-nums; }
.srec .pos { color: var(--good-ink); font-weight: 700; } .srec .neg { color: var(--bad-ink); font-weight: 700; }
.kinds { display: flex; gap: 10px 18px; flex-wrap: wrap; margin: 12px 0 4px; font-size: .86rem; }
.kindrow { display: inline-flex; align-items: center; gap: 6px; }
.kindrow .ku { color: var(--muted); }
table.rtable tr.won td { background: var(--good-row); }
table.rtable tr.lost td { background: var(--bad-row); }
table.rtable tbody tr.won:hover td { background: var(--good-row-h); }
table.rtable tbody tr.lost:hover td { background: var(--bad-row-h); }
table.rtable tr.won td:first-child { box-shadow: inset 3px 0 0 var(--good); }
table.rtable tr.lost td:first-child { box-shadow: inset 3px 0 0 var(--bad); }
table.rtable tr.push td:first-child { box-shadow: inset 3px 0 0 var(--line-2); }
table.rtable tr.skipped td:first-child { box-shadow: inset 3px 0 0 var(--bad-line); }  /* stay away: not bet */
table.rtable td small { display: block; color: var(--muted); }
/* pick tracker: on a phone each bet is a card with labelled lines instead of a wide table row */
@media (max-width: 600px) {
  table.trk thead { display: none; }
  table.trk.rtable, table.trk, table.trk tbody, table.trk tr { display: block; width: 100%; min-width: 0 !important; }
  table.trk td { white-space: normal !important; }
  table.trk tr { border: 1px solid var(--line); border-radius: 14px; margin: 0 0 10px; padding: 6px 12px;
    background: var(--surface-2); }
  table.trk tr.won { background: var(--good-row); border-left: 4px solid var(--good); }
  table.trk tr.lost { background: var(--bad-row); border-left: 4px solid var(--bad); }
  table.trk tr.push { border-left: 4px solid var(--line-2); }
  table.trk tr td, table.trk tbody tr:hover td { display: flex; justify-content: space-between; align-items: baseline;
    gap: 14px; padding: 5px 0 !important; border: 0 !important; background: transparent !important; box-shadow: none !important; }
  table.trk td::before { content: attr(data-label); flex: none; color: var(--muted); font-size: .68rem; font-weight: 700;
    text-transform: uppercase; letter-spacing: .07em; }
  table.trk td .cv { text-align: right; min-width: 0; }
}
.res { display: inline-block; font-weight: 700; font-size: .66rem; letter-spacing: .05em; border-radius: 5px; padding: 1px 7px;
  line-height: 1.5; border: 1px solid transparent; }
.res.won { background: var(--good-soft); color: var(--good-ink); border-color: var(--good-line); }
.res.lost { background: var(--bad-soft); color: var(--bad-ink); border-color: var(--bad-line); }
.res.push, .res.skip { background: var(--surface-3); color: var(--ink-2); border-color: var(--line); }
.pok { color: var(--good-ink); font-weight: 700; } .pbad { color: var(--bad-ink); font-weight: 700; }

/* ================================================================== model history */
.hkpis { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin: 14px 0; }
@media (max-width: 800px) { .hkpis { grid-template-columns: repeat(2, 1fr); } }
@media (max-width: 480px) { .hkpis { grid-template-columns: 1fr; } }
.hkpis .kpi .v { font-size: 1.18rem; }
.hcharts { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
@media (max-width: 900px) { .hcharts { grid-template-columns: 1fr; } }
.hcard { background: var(--surface); border: 1px solid var(--line); border-radius: var(--r-lg); padding: 14px 16px; margin-bottom: 12px; }
.hcard table.bk small { display: block; color: var(--muted); }
.lgd { display: flex; gap: 14px; font-size: .8rem; color: var(--ink-2); margin-bottom: 4px; }
.lgd i { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 5px; }
.lgd i.m { background: var(--c-model) !important; } .lgd i.b { background: var(--c-books) !important; }
.hcard svg .gl { stroke: var(--line); } .hcard svg .ax { fill: var(--muted); } .hcard svg .axl { fill: var(--ink-2); }
.hcard svg .ref, .hcard svg .zero { stroke: var(--line-2); }
.hcard svg .s-model { stroke: var(--c-model); } .hcard svg .f-model { fill: var(--c-model); }
.hcard svg .s-books { stroke: var(--c-books); } .hcard svg .f-books { fill: var(--c-books); }
.hcard svg .halo { stroke: var(--surface); }

/* ================================================================== tracker + settings (bslib / Bootstrap pieces) */
.bslib-value-box, .card { --bs-card-bg: var(--surface); --bs-card-border-color: var(--line); --bs-card-cap-bg: transparent;
  --bs-card-border-radius: 12px; --bs-card-inner-border-radius: 11px; background: var(--surface); border: 1px solid var(--line);
  border-radius: 12px; box-shadow: none; color: var(--ink); }
.bslib-value-box .value-box-title { color: var(--muted); font-size: .7rem !important; font-weight: 700; text-transform: uppercase; letter-spacing: .08em; }
.bslib-value-box .value-box-value { font-size: 1.5rem !important; font-weight: 800; letter-spacing: -.02em; font-variant-numeric: tabular-nums; color: var(--ink); }
.card-header { font-weight: 700; border-bottom: 1px solid var(--line); background: transparent; }
.form-control, .form-select { border-radius: 10px; border-color: var(--line-2); background-color: var(--surface); color: var(--ink);
  transition: border-color .15s, box-shadow .15s; }
.form-control:focus, .form-select:focus { border-color: var(--brand); box-shadow: 0 0 0 3px var(--ring); background-color: var(--surface); color: var(--ink); }
.form-check-input:checked { background-color: var(--on); border-color: var(--on); }
.control-label, .form-label { font-weight: 600; font-size: .86rem; color: var(--ink-2); }
.shiny-data-grid { border: 1px solid var(--line); border-radius: 14px; overflow: hidden; background: var(--surface); }
.shiny-data-grid > table, .shiny-data-grid table { color: var(--ink); }
.shiny-data-grid thead th { background: var(--surface-2) !important; color: var(--muted) !important; font-size: .72rem;
  text-transform: uppercase; letter-spacing: .05em; }
.shiny-data-grid tbody td { border-color: var(--line) !important; }

/* notifications + progress */
#shiny-notification-panel { width: 380px; max-width: calc(100vw - 24px); bottom: 16px; right: 16px; }
.shiny-notification { background: var(--surface) !important; color: var(--ink) !important; border: 1px solid var(--line) !important;
  border-radius: 16px !important; box-shadow: var(--shadow-3) !important; padding: 14px 16px !important; opacity: 1 !important;
  font-size: .9rem; animation: bm-toast .38s var(--ease) both; }
.shiny-notification-error { border-color: var(--bad-line) !important; }
.shiny-notification-error::before { content: ""; position: absolute; left: 0; top: 12px; bottom: 12px; width: 3px; border-radius: 3px; background: var(--bad); }
.shiny-notification .progress { height: 8px; border-radius: 999px; background: var(--surface-3); margin: 4px 0 8px; overflow: hidden; }
.shiny-notification .progress-bar { background: var(--brand) !important; border-radius: 999px;
  transition: width .45s var(--ease); }
.shiny-notification .progress-message { font-weight: 600; }
.shiny-notification-close { color: var(--muted) !important; }

/* ================================================================== phone page (static snapshot) */
.appbar { position: sticky; top: 0; z-index: 1030; background: var(--appbar); border-bottom: 1px solid var(--appbar-line); }
.topbar { max-width: 1280px; margin: 0 auto; padding: 9px 14px 0; display: flex; align-items: center;
  gap: 6px 12px; flex-wrap: wrap; }
.topbar .runinfo { margin-left: auto; color: var(--appbar-muted); font-size: .76rem; text-align: right; line-height: 1.4;
  font-variant-numeric: tabular-nums; }
@media (max-width: 600px) {
  .topbar .theme-btn { margin-left: auto; }
  .topbar .runinfo { order: 3; flex-basis: 100%; margin-left: 0; text-align: left; font-size: .72rem; }
  .topbar .runinfo div { display: inline; }
  .topbar .runinfo div + div::before { content: " · "; }
}
.tabs { max-width: 1280px; margin: 0 auto; display: flex; gap: 2px; padding: 4px 28px 0 6px; overflow-x: auto;
  scrollbar-width: none; -webkit-overflow-scrolling: touch;
  -webkit-mask-image: linear-gradient(90deg, #000 calc(100% - 28px), transparent);
  mask-image: linear-gradient(90deg, #000 calc(100% - 28px), transparent); }
.tabs::-webkit-scrollbar { display: none; }
.tabs button { flex: none; border: 0; background: transparent; color: var(--appbar-muted); font-weight: 550; font-size: .88rem;
  padding: 9px 10px 10px; border-radius: 0; cursor: pointer; white-space: nowrap; font-family: inherit;
  transition: color .15s var(--ease), box-shadow .15s var(--ease); }
.tabs button:hover { color: var(--appbar-ink); }
.tabs button.on { color: var(--appbar-ink); box-shadow: inset 0 -2px 0 var(--appbar-accent); }
.tabs button:focus-visible { outline: 2px solid var(--appbar-accent); outline-offset: -2px; }
.tabs .count { display: inline-grid; place-items: center; min-width: 18px; height: 18px; margin-left: 6px; padding: 0 5px;
  border-radius: 5px; background: var(--appbar-accent); color: #062a26; font-size: .7rem; font-weight: 700; }
.wrap { max-width: 1280px; margin: 0 auto; padding: 0 14px 48px; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; margin: 10px 0 4px; }
.layout { display: grid; grid-template-columns: 5fr 7fr; gap: 18px; align-items: stretch; }
.layout > * { min-width: 0; }
@media (min-width: 992px) { .snap #game_detail .dsnap { height: 100%; } }
@media (max-width: 991px) { .layout { grid-template-columns: 1fr; } }
.sec { display: none; }
.sec.on { display: block; }
.stale { display: flex; gap: 10px; align-items: flex-start; background: var(--warn-soft); border: 1px solid var(--warn-line);
  color: var(--warn-ink); border-radius: var(--r); padding: 8px 12px; font-size: .82rem; margin-top: 12px; line-height: 1.5; }
.kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin: 14px 0; }
@media (max-width: 600px) { .kpis { grid-template-columns: repeat(2, 1fr); } }
body.snap { --sticky-top: 104px; }

/* phone page: the status strip (price age, live scores, data health) and its source list */
.statusbar { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 14px; margin: 12px 0 0; font-size: .8rem;
  color: var(--ink-2); font-variant-numeric: tabular-nums; }
.statusbar .it { display: inline-flex; align-items: center; gap: 6px; white-space: nowrap; }
.statusbar .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--good); flex: none; }
.statusbar .dot.old { background: var(--warn); } .statusbar .dot.bad { background: var(--bad); }
.statusbar b { color: var(--ink); font-weight: 600; }
.statusbar .warn { color: var(--warn-ink); }
.statusbar button { font: inherit; font-size: .8rem; color: var(--brand); background: none; border: 0; padding: 2px 0;
  cursor: pointer; font-weight: 600; }
.statusbar button:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; border-radius: 4px; }
.health { margin: 8px 0 0; background: var(--surface); border: 1px solid var(--line); border-radius: var(--r-lg);
  padding: 12px 14px; }
.health[hidden] { display: none; }
.health table { width: 100%; font-size: .82rem; border-collapse: collapse; }
.health td { padding: 5px 8px 5px 0; border-bottom: 1px solid var(--line); vertical-align: top; color: var(--ink-2); }
.health tr:last-child td { border-bottom: 0; }
.health td:first-child { color: var(--ink); font-weight: 600; white-space: nowrap; }
.health .q { white-space: nowrap; }
.health .note { margin-top: 8px; }
/* search, sort and filters over the game list */
.findbar { display: flex; gap: 8px; align-items: center; margin: 12px 0 0; flex-wrap: wrap; }
.findbar input[type=search] { flex: 1 1 200px; min-width: 0; height: 34px; padding: 0 11px; border-radius: 8px;
  border: 1px solid var(--line-2); background: var(--surface); color: var(--ink); font: inherit; font-size: .88rem; }
.findbar input[type=search]:focus { outline: 2px solid var(--brand); outline-offset: 1px; border-color: var(--brand); }
.seg2 { display: inline-flex; border: 1px solid var(--line-2); border-radius: 8px; overflow: hidden; flex: none; }
.seg2 button { border: 0; background: var(--surface); color: var(--ink-2); font: inherit; font-size: .8rem; font-weight: 550;
  height: 32px; padding: 0 11px; cursor: pointer; }
.seg2 button + button { border-left: 1px solid var(--line-2); }
.seg2 button.on { background: var(--on); color: var(--on-ink); }
.seg2 button:focus-visible { outline: 2px solid var(--brand); outline-offset: -2px; }
.donebox { margin-top: 6px; }
.donebtn { display: flex; width: 100%; align-items: center; justify-content: space-between; gap: 8px; margin: 14px 0 8px;
  padding: 9px 12px; border-radius: 8px; border: 1px solid var(--line); background: var(--surface-2); color: var(--ink-2);
  font: inherit; font-size: .82rem; font-weight: 600; cursor: pointer; }
.donebtn:hover { border-color: var(--line-2); color: var(--ink); }
.donebtn:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.donebtn .chev { transition: transform .15s var(--ease); }
.donebox.open .donebtn .chev { transform: rotate(90deg); }
.donebox:not(.open) .gcard, .donebox:not(.open) .daygroup { display: none !important; }
/* a game page or tab still loading, or that couldn't load */
.lazy-wait { padding: 28px 16px; text-align: center; color: var(--muted); font-size: .86rem; }
.lazy-wait .spin { display: inline-block; width: 14px; height: 14px; margin-right: 8px; vertical-align: -2px; border-radius: 50%;
  border: 2px solid var(--line-2); border-right-color: var(--brand); animation: bm-spin .8s linear infinite; }
.lazy-wait .btn { margin-top: 10px; }
.ggroup { margin: 0; padding: 0; }
#upnext.bytime .ggroup:not(.flatg) { display: none !important; }
#upnext:not(.bytime) .flatg { display: none !important; }
.health .hdot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 6px; vertical-align: 0;
  background: var(--good); }
.health .hdot.warn { background: var(--warn); } .health .hdot.info { background: var(--line-2); }
.health details { margin-top: 10px; font-size: .82rem; }
.health summary { cursor: pointer; font-weight: 600; color: var(--ink-2); }
.health ul { margin: 6px 0 0; padding-left: 18px; color: var(--ink-2); line-height: 1.5; }
.pagehint.cards { margin: 8px 2px 0; font-size: .8rem; }

/* Results: how the forecasts have done (perf.py) */
.perf-card { background: var(--surface); border: 1px solid var(--line); border-radius: var(--r-lg); padding: 16px 18px;
  margin: 0 0 16px; }
.perf-card h3 { font-size: 1rem; font-weight: 650; margin: 0 0 6px; color: var(--ink); }
.perf-card > p { color: var(--ink-2); font-size: .86rem; line-height: 1.55; margin: 0 0 8px; max-width: 920px; }
.pgrid { display: grid; grid-template-columns: minmax(260px, 360px) 1fr; gap: 18px 28px; align-items: start; margin-top: 8px; }
@media (max-width: 860px) { .pgrid { grid-template-columns: 1fr; } }
.pcol { min-width: 0; overflow-x: auto; }
.pcol h6 { font-weight: 650; text-transform: uppercase; letter-spacing: .08em; font-size: .68rem; color: var(--muted);
  margin: 0 0 8px; }
svg.cal { display: block; width: 100%; max-width: 360px; height: auto; overflow: visible; }
svg.cal .grid { stroke: var(--line); stroke-width: 1; }
svg.cal .ref { stroke: var(--muted); stroke-width: 1.5; stroke-dasharray: 5 4; }
svg.cal .tick, svg.cal .cap, svg.cal .reflab { fill: var(--muted); font-size: 10px; font-variant-numeric: tabular-nums; }
svg.cal .cap { fill: var(--ink-2); font-size: 10.5px; }
svg.cal .pt { fill: var(--c-model); stroke: var(--surface); stroke-width: 2; }
svg.cal .pt:focus-visible { outline: none; stroke: var(--brand); stroke-width: 2.5; }
.perf-card details { margin-top: 6px; }
.perf-card summary { cursor: pointer; font-size: .82rem; font-weight: 600; color: var(--brand); }
table.ptable tr.psport td { padding-top: 12px; font-weight: 650; color: var(--ink); border-bottom: 1px solid var(--line-2); }
table.ptable tr.psport td small { display: inline; margin-left: 6px; font-weight: 400; color: var(--muted); }
table.ptable tr.pdiff td { background: var(--surface-2); color: var(--ink-2); font-size: .78rem; line-height: 1.5; }
table.ptable td.num { font-variant-numeric: tabular-nums; }
@media (max-width: 575px) {   /* a phone: the data-health rows as name + state, the detail under them */
  .health table, .health tbody { display: block; }
  .health tr { display: grid; grid-template-columns: 1fr auto; gap: 1px 10px; padding: 7px 0;
    border-bottom: 1px solid var(--line); }
  .health tr:last-child { border-bottom: 0; }
  .health td { display: block; padding: 0; border: 0; }
  .health td:nth-child(3) { grid-column: 1 / -1; color: var(--muted); font-size: .78rem; }
}

/* phone page: Run on GitHub (button, progress card, key sheet, "new results" pill) */
.run-btn { display: inline-flex; align-items: center; gap: 7px; height: 34px; padding: 0 13px 0 11px; border: 0;
  border-radius: 8px; flex: none; cursor: pointer; font: inherit; font-weight: 650; font-size: .88rem; letter-spacing: -.01em;
  color: #062a26; background: #2fb5a5; transition: transform .15s var(--ease), filter .15s; }
.run-btn:hover { filter: brightness(1.07); }
.run-btn:active { transform: scale(.96); }
.run-btn:focus-visible { outline: 2px solid var(--appbar-ink); outline-offset: 2px; }
.run-btn svg { width: 13px; height: 13px; display: block; }
.run-btn.busy svg { display: none; }
.run-btn.busy::before { content: ""; width: 13px; height: 13px; border-radius: 50%; border: 2px solid currentColor;
  border-right-color: transparent; animation: bm-spin .7s linear infinite; }
@media (max-width: 600px) { .topbar .run-btn { margin-left: auto; } .topbar .run-btn ~ .theme-btn { margin-left: 0; } }
.oscard { position: fixed; left: 50%; bottom: calc(14px + env(safe-area-inset-bottom)); z-index: 1060; transform: translateX(-50%);
  width: min(520px, calc(100% - 24px)); padding: 12px 14px 13px; border-radius: 12px; color: #ece7de;
  background: #0b1220; border: 1px solid rgba(236,231,222,.16); box-shadow: var(--shadow-3);
  animation: bm-pop .32s var(--ease) backwards; }
.oscard[hidden], .osnew[hidden] { display: none; }
.osrow { display: flex; align-items: center; gap: 10px; }
.osrow b { font-weight: 650; font-size: .9rem; color: #ece7de; }
.ostime { margin-left: auto; color: #a7b1c2; font-size: .8rem; font-variant-numeric: tabular-nums; }
.osx { border: 0; background: transparent; color: #a7b1c2; font-size: 1.3rem; line-height: 1; padding: 0 2px; cursor: pointer; }
.osx:hover { color: #ece7de; }
.osmsg { color: #c9d0da; font-size: .84rem; margin-top: 3px; }
.osmsg a { color: #7fd6ca; }
.osprog { height: 4px; border-radius: 2px; background: rgba(236,231,222,.12); overflow: hidden; margin-top: 10px; }
.osprog i { display: block; height: 100%; width: 3%; border-radius: 2px; background: #2fb5a5;
  transition: width .8s var(--ease); }
.oscard.err .osprog i { background: #e5675c; }
.oscard.err .osrow b { color: #f29c94; }
.osnew { position: fixed; left: 50%; bottom: calc(14px + env(safe-area-inset-bottom)); z-index: 1055; transform: translateX(-50%);
  border: 0; border-radius: 8px; padding: 10px 16px; font: inherit; font-size: .88rem; font-weight: 600; cursor: pointer;
  white-space: nowrap; color: var(--on-ink); background: var(--on); box-shadow: var(--shadow-2);
  animation: bm-pop .32s var(--ease) backwards; }
.osbg { position: fixed; inset: 0; z-index: 1070; background: rgba(5,10,20,.55); animation: bm-fade .2s ease backwards; }
.ossheet { position: fixed; left: 0; right: 0; bottom: 0; z-index: 1071; max-width: 560px; max-height: 88vh; overflow-y: auto;
  margin: 0 auto; padding: 20px 18px calc(18px + env(safe-area-inset-bottom)); border-radius: 14px 14px 0 0;
  background: var(--surface); color: var(--ink); box-shadow: var(--shadow-3); animation: bm-up .3s var(--ease) backwards; }
.ossheet h4 { font-size: 1.06rem; font-weight: 650; margin: 0 0 8px; }
.ossheet ol { margin: 10px 0 14px; padding-left: 20px; font-size: .88rem; line-height: 1.6; color: var(--ink-2); }
.ossheet a { color: var(--brand); }
.ossheet input { width: 100%; padding: 10px 12px; border-radius: 8px; border: 1px solid var(--line-2); background: var(--surface-2);
  color: var(--ink); font: inherit; font-size: .9rem; }
.ossheet input:focus { outline: 2px solid var(--brand); outline-offset: 1px; }
.osbtns { display: flex; gap: 10px; margin-top: 12px; flex-wrap: wrap; }
.osbtns .btn { flex: 1 1 180px; }
.oserr { min-height: 1.2em; margin-top: 6px; font-size: .82rem; color: var(--bad-ink); }
.ossheet .small { font-size: .76rem; margin-top: 12px; }
.stale .oslink, .health .oslink { background: none; border: 0; padding: 0; font: inherit; font-weight: 650; color: inherit;
  text-decoration: underline; cursor: pointer; }
.health .oslink { color: var(--brand); }
.stale .oslink:focus-visible, .health .oslink:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px;
  border-radius: 3px; }
@keyframes bm-pop { from { opacity: 0; transform: translate(-50%, 14px) scale(.98); } to { opacity: 1; transform: translate(-50%, 0); } }
@keyframes bm-up { from { transform: translateY(100%); } to { transform: none; } }
@keyframes bm-fade { from { opacity: 0; } to { opacity: 1; } }

/* ================================================================== bet sheets (tap a bet; PAGE_JS bmSheet) */
/* the player-history bars: the bet's side hit (green) or not (grey); validated pair, own steps for dark */
:root { --ph-hit: #16a34a; --ph-miss: #8290a6; }
:root[data-theme="dark"] { --ph-hit: #16a34a; --ph-miss: #5b6b85; }
html.bs-lock, html.bs-lock body { overflow: hidden; }
.bsheet[hidden] { display: none; }
.bs-bg { position: fixed; inset: 0; z-index: 1075; background: rgba(2,6,23,.55); animation: bm-fade .2s ease backwards; }
.bs-panel { position: fixed; z-index: 1076; left: 50%; top: 50%; transform: translate(-50%, -50%);
  width: min(640px, calc(100% - 32px)); max-height: min(88vh, 920px); overflow-y: auto; overscroll-behavior: contain;
  background: var(--surface); color: var(--ink); border: 1px solid var(--line); border-radius: 14px;
  box-shadow: var(--shadow-3); padding: 20px 20px 18px; outline: none; animation: bs-in .22s var(--ease) backwards; }
@keyframes bs-in { from { opacity: 0; transform: translate(-50%, calc(-50% + 14px)); } to { opacity: 1; transform: translate(-50%, -50%); } }
.bs-x { position: sticky; top: 0; float: right; z-index: 2; margin: -6px -6px 0 8px; width: 34px; height: 34px;
  display: grid; place-items: center; border-radius: 50%; border: 1px solid var(--line); background: var(--surface-2);
  color: var(--ink-2); font-size: 1.3rem; line-height: 1; cursor: pointer; }
.bs-x:hover { color: var(--ink); border-color: var(--line-2); }
.bs-x:focus-visible, .bs-open:focus-visible, .bs-go:focus-visible, [data-bp]:focus-visible, [data-tap]:focus-visible,
.spboard tbody tr:focus-visible, .ph-log summary:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.bs-top { display: flex; align-items: center; gap: 6px 10px; flex-wrap: wrap; padding-right: 36px; }
.bs-game { color: var(--muted); font-size: .78rem; }
.bs-title { font-size: 1.16rem; font-weight: 650; letter-spacing: -.015em; line-height: 1.3; margin: 9px 0 2px; color: var(--ink); }
.bs-sub { color: var(--ink-2); font-size: .86rem; }
.bs-tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(108px, 1fr)); gap: 8px; margin: 14px 0 2px; }
.bs-tile { background: var(--surface-2); border: 1px solid var(--line); border-radius: 8px; padding: 9px 11px; min-width: 0; }
.bs-tile .k { color: var(--muted); font-size: .63rem; font-weight: 650; text-transform: uppercase; letter-spacing: .07em; }
.bs-tile .v { font-size: 1.1rem; font-weight: 650; color: var(--ink); font-variant-numeric: tabular-nums; margin-top: 1px; }
.bs-tile .v.pos { color: var(--good-ink); } .bs-tile .v.neg { color: var(--bad-ink); }
.bs-tile .s { color: var(--muted); font-size: .72rem; line-height: 1.35; margin-top: 1px; }
.bs-sec { margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--line); }
.bs-sec h6 { font-weight: 700; text-transform: uppercase; letter-spacing: .08em; font-size: .68rem; color: var(--muted); margin: 0 0 8px; }
.bs-sec p { font-size: .87rem; color: var(--ink-2); line-height: 1.55; margin: 0 0 6px; }
.bs-sec p.note { color: var(--muted); font-size: .8rem; margin-top: 6px; }
.bs-checks { list-style: none; padding: 0; margin: 0; font-size: .85rem; }
.bs-checks li { display: flex; gap: 9px; padding: 4px 0; color: var(--ink-2); line-height: 1.45; }
.bs-checks .ck { flex: none; width: 18px; height: 18px; margin-top: 1px; display: grid; place-items: center; border-radius: 50%;
  font-size: .68rem; font-weight: 800; }
.bs-checks li.ok .ck { background: var(--good-soft); color: var(--good-ink); border: 1px solid var(--good-line); }
.bs-checks li.no .ck { background: var(--bad-soft); color: var(--bad-ink); border: 1px solid var(--bad-line); }
.sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); clip-path: inset(50%); white-space: nowrap; }
.bs-dl { display: grid; grid-template-columns: max-content 1fr; gap: 6px 14px; margin: 0; font-size: .85rem; }
.bs-dl dt { color: var(--muted); font-weight: 600; }
.bs-dl dd { margin: 0; color: var(--ink-2); min-width: 0; }
.bs-dl dd small { display: block; color: var(--muted); font-size: .76rem; }
.bs-dl dd .kchip { margin-right: 2px; }
.bs-foot { margin-top: 16px; display: flex; justify-content: flex-end; }
.bs-go, .bs-open { border: 1px solid var(--line-2); background: var(--surface); color: var(--ink); border-radius: 8px;
  padding: 7px 13px; font: inherit; font-size: .82rem; font-weight: 600; cursor: pointer; }
.bs-go:hover, .bs-open:hover { border-color: var(--brand); color: var(--brand); }
.reco .bs-open { margin-top: 10px; }
.bm-card .tapmore { color: var(--brand); font-weight: 700; }
.bline.tap { cursor: pointer; transition: border-color .2s; }
.bline.tap:hover { border-color: var(--line-2); }
.bline .bwhy { color: var(--brand); font-weight: 700; font-size: .76rem; white-space: nowrap; }
[data-bp], .spboard tbody tr { cursor: pointer; }
table.bk tr[data-bp]:hover td, tr[data-tap]:hover td, .spboard tbody tr:hover td { background: var(--surface-2); }
.phint { color: var(--muted); font-size: .76rem; margin: -4px 0 8px; }
.ph-sum { color: var(--ink) !important; font-size: .9rem !important; }
.ph-line { font-size: .82rem !important; }
.ph-inj { display: inline-flex; border-radius: 999px; padding: 0 8px; font-size: .74rem; font-weight: 700;
  background: var(--warn-soft); color: var(--warn-ink); border: 1px solid var(--warn-line); }
.ph-lg { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: .76rem; color: var(--ink-2); margin: 10px 0 2px; }
.ph-lg span { display: inline-flex; align-items: center; gap: 6px; }
.ph-lg .sw { display: inline-block; width: 10px; height: 10px; border-radius: 3px; }
.ph-lg .sw.hit, .ph-svg .bar.hit { background: var(--ph-hit); fill: var(--ph-hit); }
.ph-lg .sw.miss, .ph-svg .bar.miss { background: var(--ph-miss); fill: var(--ph-miss); }
.ph-chart { position: relative; margin-top: 2px; }
.ph-svg { display: block; max-width: 100%; height: auto; overflow: visible; }
.ph-svg .grid { stroke: var(--line); stroke-width: 1; }
.ph-svg .base { stroke: var(--line-2); stroke-width: 1; }
.ph-svg .tick, .ph-svg .cap { fill: var(--muted); font-size: 10px; font-variant-numeric: tabular-nums; }
.ph-svg .bar { transition: opacity .15s; }
.ph-svg .bar.on { opacity: .7; }
.ph-svg .ref { stroke: var(--muted); stroke-width: 1.5; stroke-dasharray: 6 4; }
.ph-svg .reflab, .ph-svg .vlab { font-size: 10.5px; font-weight: 700; paint-order: stroke; stroke: var(--surface);
  stroke-width: 3px; stroke-linejoin: round; }
.ph-svg .reflab { fill: var(--ink-2); } .ph-svg .vlab { fill: var(--ink); }
.ph-svg .hitbox { fill: transparent; outline: none; }
.ph-svg .hitbox:focus-visible { stroke: var(--brand); stroke-width: 1.5; }
.ph-tip { position: absolute; z-index: 3; pointer-events: none; white-space: nowrap; border-radius: 8px; padding: 5px 9px;
  background: var(--ink); color: var(--surface); font-size: .74rem; box-shadow: var(--shadow-2); }
.ph-tip[hidden] { display: none; }
.ph-tip b { font-size: .86rem; margin-right: 6px; }
.ph-log { margin-top: 10px; }
.ph-log summary { cursor: pointer; font-size: .8rem; font-weight: 700; color: var(--ink-2); }
.hv-log { margin-top: 10px; }
.hv-log summary { cursor: pointer; font-size: .8rem; font-weight: 700; color: var(--ink-2); }
.hv-log summary:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.hv-log .hcharts { margin-top: 4px; }
table.bk tr.hvbet td { background: var(--good-soft); }
.ph-log table { margin-top: 8px; }
.ph-log td:nth-child(2) { max-width: 9.5em; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ph-log td.ok { color: var(--good-ink); font-weight: 800; } .ph-log td.no { color: var(--muted); font-weight: 800; }
@media (max-width: 640px) {
  .bs-panel { left: 0; right: 0; top: auto; bottom: 0; transform: none; width: 100%; max-height: 90vh;
    border-radius: 14px 14px 0 0; border-bottom: 0; padding: 18px 16px calc(18px + env(safe-area-inset-bottom));
    animation: bm-up .28s var(--ease) backwards; }
  .bs-panel::before { content: ""; display: block; width: 38px; height: 4px; border-radius: 999px; background: var(--line-2);
    margin: -8px auto 10px; }
  .bs-dl { grid-template-columns: 1fr; gap: 1px; } .bs-dl dd { margin-bottom: 8px; }
  .bs-tiles { grid-template-columns: repeat(2, 1fr); }
}

/* ================================================================== small screens */
@media (max-width: 600px) {
  .bslib-page-navbar > .container-fluid, body > .container-fluid { padding: 12px 10px 48px; }
  .detail { padding: 14px 12px; border-radius: var(--r-lg); }
  .hteam img, .hteam .nologo { width: 44px; height: 44px; }
  .hteam .big { font-size: .96rem; }
  .hmid { min-width: 84px; } .hmid .score { font-size: 1.6rem; }
  .headline { padding: 12px; } .headline .v { font-size: 1.02rem; } .headline .row2 { grid-template-columns: 1fr 1fr; gap: 12px; }
  table.bk { font-size: .8rem; } table.bk td, table.bk th { padding: 7px 6px; }
  .mbar .lbl { width: 92px; }
  .inj { grid-template-columns: 1fr; }
  .gcard { padding: 11px 12px 10px; }
  .bm-cards { grid-template-columns: 1fr; }
  .prow { grid-template-columns: 66px 1fr; gap: 3px 10px; } .prow .nums { grid-column: 1 / -1; }
  .srcs { grid-template-columns: 1fr; gap: 1px; } .srcs dd { margin-bottom: 8px; }
  /* the league and label filters: one row each that scrolls sideways, instead of five rows of wrapped buttons */
  .chips.lchips, .chips.kchips, #league .shiny-options-group, #kind .shiny-options-group {
    flex-wrap: nowrap; overflow-x: auto; scrollbar-width: none; -webkit-overflow-scrolling: touch;
    padding: 2px 2px 8px; }
  .chips.lchips::-webkit-scrollbar, .chips.kchips::-webkit-scrollbar, #league .shiny-options-group::-webkit-scrollbar,
  #kind .shiny-options-group::-webkit-scrollbar { display: none; }
  .chips.lchips button, .chips.kchips button, #league label.radio-inline, #kind label.radio-inline { flex: none; }
  .chips.lchips + .chips.kchips { margin-top: 0; }
  .rkpis { grid-template-columns: 1fr 1fr; gap: 8px; }
  .rkpi, .kpi { padding: 11px 12px; border-radius: var(--r); }
  .rkpi .v, .kpi .v { font-size: 1.08rem; }
  .rkpi .s, .kpi .s { font-size: .74rem; }
  .rsec, .panel { padding: 14px 12px; border-radius: var(--r-lg); }
  .shead h4 { font-size: 1.2rem; }
  /* wide tables scroll sideways inside their card instead of squeezing every cell */
  table.rtable { min-width: 680px; } table.allbets { min-width: 780px; } .hcard table.bk { min-width: 640px; }
  table.rtable td:nth-child(-n+3), table.allbets td:nth-child(-n+2), .hcard table.bk td:nth-child(-n+2) { white-space: nowrap; }
}
"""
