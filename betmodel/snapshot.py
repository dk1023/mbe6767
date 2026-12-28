"""Read-only snapshot of the latest run: one self-contained HTML page (same look as the app),
saved to snapshot/index.html and, if configured, published to GitHub Pages so it can be opened
from any phone with the PC switched off."""
from __future__ import annotations

import base64
import collections
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

import pandas as pd
from htmltools import HTML, tags

from . import app as A, db, engine, odds as O, slate, theme as T

OUT = Path(__file__).resolve().parent.parent / "snapshot" / "index.html"
# styles: theme.T.CSS (the same stylesheet as the app, including the phone-page app bar)

JS = """
// ---- parts of the page loaded when first opened (each game's page, the bigger tabs): g/<build>/<name>.js files
// that call bmPanel(id, html). Script files load from file:// too (a saved copy), where fetch() would be refused.
var BMF = {}, BMQ = {};
function bmLoad(el, cb){
  var src = el && el.getAttribute('data-src');
  if (!src) { if (cb) cb(); return; }
  (BMQ[src] = BMQ[src] || []).push(cb);
  if (BMF[src] === 'loading') return;
  BMF[src] = 'loading';
  el.innerHTML = '<div class="lazy-wait" role="status"><span class="spin" aria-hidden="true"></span>Loading…</div>';
  var s = document.createElement('script'); s.src = src; s.async = true;
  s.onerror = function(){ BMF[src] = 'error'; BMQ[src] = []; s.remove();
    function msg(){ el.innerHTML = '<div class="lazy-wait" role="alert">This part of the page couldn’t load. Check the ' +
      'connection and try again.<br><button class="btn btn-default" type="button" onclick="bmRetry(this)">Try again</button> ' +
      '<button class="btn btn-default" type="button" onclick="OSRun.reload()">Load the newest page</button></div>'; }
    var C = window.OS || {};
    if (location.protocol === 'file:' || !C.build || !window.fetch) return msg();
    // a newer page has been published since this one opened (its parts replace these): open the same view there
    fetch('status.json?t=' + Date.now(), {cache: 'no-store'}).then(function(r){ return r.ok ? r.json() : null; })
      .then(function(st){ var tried = null; try { tried = sessionStorage.getItem('oddsea-tried'); } catch (e) {}
        if (st && st.build && st.build !== C.build && tried !== st.build && window.OSRun) {
          el.innerHTML = '<div class="lazy-wait" role="status"><span class="spin" aria-hidden="true"></span>' +
            'Newer results are out: opening this there…</div>';
          return OSRun.reload(st.build); }
        msg(); }).catch(msg); };
  document.head.appendChild(s);
}
function bmRetry(b){ var el = b.closest('[data-src]'); if (el) { BMF[el.getAttribute('data-src')] = null; bmLoad(el); } }
function bmPanel(id, html){
  var el = document.getElementById(id); if (!el) return;
  var src = el.getAttribute('data-src');
  el.innerHTML = html; el.removeAttribute('data-src');
  el.querySelectorAll('script').forEach(function(o){ var n = document.createElement('script');   // run its scripts
    for (var k = 0; k < o.attributes.length; k++) n.setAttribute(o.attributes[k].name, o.attributes[k].value);
    n.text = o.text; o.parentNode.replaceChild(n, o); });
  if (src) BMF[src] = 'done';
  if (window.BMLive) BMLive.panel(id);   // live scores already fetched: write them into the new part
  var q = (src && BMQ[src]) || []; if (src) BMQ[src] = []; q.forEach(function(f){ if (f) f(); });
}
// a bet sheet whose game page isn't loaded yet: load that page, then open the sheet (theme.PAGE_JS bmSheet)
window.bmSheetWait = function(id, cb){
  var i = (window.BMS || {})[id], d = i == null ? null : document.getElementById('d' + i);
  if (!d || !d.getAttribute('data-src')) return false;
  bmLoad(d, cb); return true;
};
function tab(id, b){ document.querySelectorAll('.sec').forEach(s=>s.classList.remove('on'));
  var s = document.getElementById(id); s.classList.add('on');
  document.querySelectorAll('.tabs button').forEach(x=>{ x.classList.remove('on'); x.removeAttribute('aria-current'); });
  b.classList.add('on'); b.setAttribute('aria-current', 'page');
  document.body.classList.remove('show-detail'); window.scrollTo(0,0);
  s.querySelectorAll('.lazytab[data-src]').forEach(e=>bmLoad(e)); }
function pick(i){ document.querySelectorAll('.dsnap').forEach(e=>e.style.display='none');
  var d=document.getElementById('d'+i); if(d) { d.style.display='block'; bmLoad(d); }
  document.querySelectorAll('.gcard').forEach(e=>e.classList.remove('active'));
  var c=document.getElementById('c'+i); if(c) c.classList.add('active'); }
function show(i){ pick(i); document.body.classList.add('show-detail');
  var gd=document.getElementById('game_detail'); if(gd) gd.scrollTop=0; }
function openGame(i){ resetF(); tab('games', document.getElementById('tabgames')); show(i); }
function hsport(s, b){ document.querySelectorAll('.hchips button').forEach(x=>x.classList.remove('on')); b.classList.add('on');
  document.getElementById('h_nfl').style.display = s==='nfl'?'':'none';
  document.getElementById('h_soccer').style.display = s==='soccer'?'':'none'; }
// the game list: league and label filters, a search box, best-first or kickoff order; games under way or finished
// sit in their own box, closed until opened (or a search finds one there)
var F = {lg: 'ALL', k: 'ALL', q: '', sort: 'best', open: false};
function applyF(){
  var n = {ALL: 0}, first = null, any = 0, box = document.getElementById('donebox');
  if (box) { var op = F.open || !!F.q; box.classList.toggle('open', op);
    var bt = box.querySelector('.donebtn'); if (bt) bt.setAttribute('aria-expanded', op ? 'true' : 'false'); }
  document.querySelectorAll('#game_list .gcard').forEach(c=>{
    var inLg = F.lg==='ALL' || c.dataset.comp===F.lg, inQ = !F.q || (c.dataset.q || '').indexOf(F.q) >= 0;
    if (inLg && inQ) { n.ALL++; n[c.dataset.kind] = (n[c.dataset.kind]||0) + 1; }
    var on = inLg && inQ && (F.k==='ALL' || c.dataset.kind===F.k);
    c.style.display = on ? '' : 'none';
    if (on) { any++; if (first===null && !c.closest('.donebox:not(.open)')) first = c; } });
  document.querySelectorAll('#games .kchips button').forEach(b=>{ var s=b.querySelector('.n'); if(s) s.textContent = n[b.dataset.k]||0; });
  document.querySelectorAll('#game_list .ggroup').forEach(g=>{ var c = 0;
    g.querySelectorAll('.gcard').forEach(x=>{ if (x.style.display!=='none') c++; });
    g.style.display = c ? '' : 'none'; var s=g.querySelector('.n'); if(s) s.textContent = c; });
  var e=document.getElementById('kempty'); if(e) e.style.display = any ? 'none' : '';
  var act=document.querySelector('#game_list .gcard.active');   // keep the open game one the list still shows
  if (first && (!act || act.style.display==='none')) pick(first.id.slice(1)); }
function league(l, b){ document.querySelectorAll('#games .lchips button').forEach(x=>{ x.classList.remove('on'); x.setAttribute('aria-pressed', 'false'); });
  b.classList.add('on'); b.setAttribute('aria-pressed', 'true'); F.lg = l; applyF(); }
function kindf(k, b){ document.querySelectorAll('#games .kchips button').forEach(x=>{ x.classList.remove('on'); x.setAttribute('aria-pressed', 'false'); });
  b.classList.add('on'); b.setAttribute('aria-pressed', 'true'); F.k = k; applyF(); }
function gfind(v){ F.q = String(v || '').trim().toLowerCase(); applyF(); }
function bmDone(){ F.open = !F.open; applyF(); }
function sortG(k, b){
  F.sort = k; b.parentNode.querySelectorAll('button').forEach(x=>{ x.classList.toggle('on', x===b); x.setAttribute('aria-pressed', x===b ? 'true' : 'false'); });
  var up = document.getElementById('upnext'); if (!up) return;
  var flat = up.querySelector('.flatg'), cards = Array.prototype.slice.call(up.querySelectorAll('.gcard'));
  cards.sort((a, c)=> k==='ko' ? ((a.dataset.ko || 'z').localeCompare(c.dataset.ko || 'z') || a.dataset.o - c.dataset.o) : a.dataset.o - c.dataset.o);
  cards.forEach(c=>{ var g = k==='ko' ? flat : up.querySelector('.ggroup[data-g="' + c.dataset.g + '"]'); if (g) g.appendChild(c); });
  up.classList.toggle('bytime', k==='ko'); applyF(); }
function resetF(){   // opening a game from another tab: show the whole list
  if (F.lg==='ALL' && F.k==='ALL' && !F.q) return;
  var l=document.querySelector('#games .lchips button'), k=document.querySelector('#games .kchips button'), q=document.getElementById('gsearch');
  if (q) q.value = ''; F.q = '';
  if (l) league('ALL', l); if (k) kindf('ALL', k); applyF(); }
// how old the prices are, kept current while the page is open (the strip under the filters)
function bmAge(){
  var el = document.getElementById('pxage'), dot = document.getElementById('pxdot'), C = window.OS || {};
  if (!el || !C.ran) return;
  var m = Math.max(0, Math.round((Date.now() - new Date(C.ran).getTime()) / 60000));
  el.textContent = m < 1 ? 'just now' : m < 60 ? m + ' min old' : m < 2880 ? Math.round(m / 60) + ' h old' : Math.round(m / 1440) + ' days old';
  if (dot) dot.className = 'dot' + (m > 360 ? ' bad' : m > 60 ? ' old' : '');
  var w = document.getElementById('pxwarn'); if (w) w.hidden = m <= 60;
}
function bmHealth(b){ var h = document.getElementById('health'); if (!h) return; h.hidden = !h.hidden;
  b.setAttribute('aria-expanded', h.hidden ? 'false' : 'true'); }
document.addEventListener('DOMContentLoaded', function(){ bmAge(); setInterval(bmAge, 60000); });
window.addEventListener('load', function(){   // the prop sheets' player seasons: after the page has drawn
  var p = window.OS && OS.ph; if (!p) return;
  var s = document.createElement('script'); s.src = p; s.async = true; document.head.appendChild(s); });
"""


LIVE_JS = r"""
(function () {
  var G = window.BM || [], LIVE = {}, lastFetch = 0, busy = false;
  var LABEL = {rec: 'RECOMMENDED', lean: 'LEAN', neg: 'LEAST-BAD', away: 'STAY AWAY'};
  var OFFRX = /POSTPONE|CANCEL|ABANDON|SUSPEND|DELAY/i;  // ESPN says 'post' for these too: never a final
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {  // text into HTML
    return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]; }); }
  function dayET(iso) { return new Date(iso).toLocaleDateString('en-CA', {timeZone: 'America/New_York'}).replace(/-/g, ''); }
  function dayUTC(iso) { return iso.slice(0, 10).replace(/-/g, ''); }
  function grade(b, hs, as) {
    if (!b) return null;
    if (b.m === '1X2') { var r = hs > as ? 'H' : (as > hs ? 'A' : 'D'); return r === b.s ? 'won' : 'lost'; }
    var v;
    if (b.m === 'TOTAL' || b.m === 'OU25') v = b.s === 'OVER' ? hs + as - b.l : b.l - (hs + as);
    else if (b.m === 'SPREAD') v = (b.s === 'H' ? hs - as : as - hs) + b.l;
    else if (b.m === 'ML') v = hs === as ? 0 : (((hs > as) === (b.s === 'H')) ? 1 : -1);
    else return null;
    return v > 0 ? 'won' : (v < 0 ? 'lost' : 'push');
  }
  function chip(g, extra) {
    var t = {won: 'HIT', lost: 'MISS', push: 'PUSH'}[g];
    return t ? '<span class="' + (extra || '') + 'res ' + g + '">' + t + '</span>' : '';
  }
  function scoreTxt(g, hs, as) { return g.sport === 'nfl' ? (esc(g.away) + ' ' + esc(as) + ' - ' + esc(g.home) + ' ' + esc(hs)) :
    (esc(hs) + '-' + esc(as)); }
  function setNum(el, v) {  // write a score; a changed number gets a quick bump
    if (!el) return;
    var s = String(v);
    if (el.textContent === s) return;
    var had = el.textContent !== '';
    el.textContent = s;
    if (had) { el.classList.remove('bump'); void el.offsetWidth; el.classList.add('bump'); }
  }
  function pending(g, now) {
    if (!g.eid || !g.lg || !g.ko) return false;
    var l = LIVE[g.eid], st = l ? l.state : g.st, k = new Date(g.ko).getTime();
    return st !== 'post' && k - now < 15 * 60000 && now - k < 36 * 3600000;
  }
  function apply(g) {
    var l = LIVE[g.eid]; if (!l) return;
    var hs = parseInt(l.hs, 10), as = parseInt(l.as, 10);
    var has = !isNaN(hs) && !isNaN(as) && (l.state === 'in' || l.state === 'post');
    var card = document.getElementById('c' + g.i), det = document.getElementById('d' + g.i);
    var stTxt = l.state === 'in' ? 'LIVE  ' + (l.detail || '') : (l.state === 'post' ? 'Final' :
      (l.state === 'off' && OFFRX.test(l.detail || '') ? l.detail : null));
    [card, det].forEach(function (el) {
      if (!el || !stTxt) return;
      var s = el.querySelector('.gstat');
      if (s) { s.textContent = stTxt; s.classList.toggle('live', l.state === 'in'); }
    });
    if (card && has) {
      var h = card.querySelector('.sc[data-side=home]'), a = card.querySelector('.sc[data-side=away]');
      setNum(h, hs); setNum(a, as);
      if (l.state === 'post' && h && a) {  // dim the beaten side
        h.closest('.trow').classList.toggle('lose', hs < as);
        a.closest('.trow').classList.toggle('lose', as < hs);
      }
    }
    if (det && has) {
      var sc = det.querySelector('.hmid .score');
      if (sc) sc.textContent = sc.getAttribute('data-left') === 'away' ? (as + ' - ' + hs) : (hs + ' - ' + as);
    }
    var row = document.querySelector('tr[data-gi="' + g.i + '"] .nowcell');
    if (l.state === 'post' && has) {
      var r = grade(g.bet, hs, as);
      g.res = r; g.fh = hs; g.fa = as;
      if (card) {
        var b = card.querySelector('.bres'); if (b && r) b.outerHTML = chip(r, 'bres ');
        var pm = card.querySelector('.pmark');
        if (pm && g.pred) { var act = hs > as ? 'H' : (as > hs ? 'A' : 'D'); pm.textContent = act === g.pred ? ' ✓' : ' ✗';
          pm.className = 'pmark ' + (act === g.pred ? 'pok' : 'pbad'); }
      }
      if (row) row.innerHTML = chip(r) + '<small>' + scoreTxt(g, hs, as) + '</small>';
    } else if (l.state === 'in' && has && row) {
      row.innerHTML = '<span class="live">LIVE</span><small>' + scoreTxt(g, hs, as) + '</small>';
    }
  }
  // a game's page loaded after the scores came in (JS bmPanel): write them into it too
  window.BMLive = {panel: function (id) {
    var m = /^d([0-9]+)$/.exec(String(id || '')); if (!m) return;
    var i = parseInt(m[1], 10);
    G.forEach(function (g) { if (g.i === i) apply(g); });
  }};
  function liveResults() {
    var box = document.getElementById('live_results'); if (!box) return;
    var done = G.filter(function (g) { return g.st !== 'post' && g.priced && g.res && g.bet; });
    if (!done.length) { box.innerHTML = ''; return; }
    var w = 0, l = 0, p = 0, u = 0, pw = 0, pl = 0, rows = '', nAway = 0;
    done.forEach(function (g) {
      var r = g.res, away = g.bet.kind === 'away';   // stay away: shown, but never counted as a bet
      var ul = away ? 0 : (r === 'won' ? g.bet.o - 1 : (r === 'lost' ? -1 : 0));
      if (away) nAway++; else if (r === 'won') w++; else if (r === 'lost') l++; else p++;
      u += ul;
      var act = g.fh > g.fa ? 'H' : (g.fa > g.fh ? 'A' : 'D'), mk = '';
      if (g.pred) { if (act === g.pred) { pw++; mk = ' <span class="pok">✓</span>'; } else { pl++; mk = ' <span class="pbad">✗</span>'; } }
      rows += '<tr class="' + esc(r) + '"><td>' + esc(g.match) + '</td><td>' + scoreTxt(g, g.fh, g.fa) + '</td><td><span class="kchip ' +
        esc(g.bet.kind) + '">' + esc(LABEL[g.bet.kind]) + '</span> <b>' + esc(g.bet.txt) + '</b></td><td>' + chip(r) + '</td><td>' +
        (away ? 'skipped' : (ul >= 0 ? '+' : '') + ul.toFixed(2) + 'u') + '</td><td>' + esc(g.predtxt) + mk + '</td></tr>';
    });
    box.innerHTML = '<div class="rsec"><div class="shead"><h4>Finished since this page was published</h4><div class="srec">' +
      '<span class="big">' + w + '-' + l + (p ? '-' + p : '') + '</span><span class="' + (u >= 0 ? 'pos' : 'neg') + '">1u each (paper): ' +
      (u >= 0 ? '+' : '') + u.toFixed(2) + 'u</span><span>predictions ' + pw + '-' + pl + '</span></div></div>' +
      '<div class="note">Live from ESPN. ' + (window.OS && OS.repo ? 'These join the records below at the next automatic ' +
      'update (within 30 minutes).' : 'These join the records below the next time the PC runs Update scores or Run model.') +
      (nAway ? ' Stay-away games show how their bet would have done; they are not in the 1u total.' : '') + '</div>' +
      '<div class="sect"><table class="bk rtable"><thead><tr><th>Game</th><th>Final</th><th>Best bet</th><th>Result</th>' +
      '<th>1u P/L</th><th>Prediction (blend)</th></tr></thead><tbody>' + rows + '</tbody></table></div></div>';
  }
  function stamp() {
    var s = document.getElementById('liveinfo'), sc = document.getElementById('scinfo');
    var t = new Date().toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'});
    if (sc) { sc.textContent = 'Scores live ' + t; if (s) s.textContent = ''; }
    else if (s) s.textContent = ' · live ' + t;
  }
  function refresh(force) {
    var now = Date.now();
    if (busy || (!force && now - lastFetch < 60000)) return;
    var reqs = {};
    G.filter(function (g) { return pending(g, now); }).forEach(function (g) {
      [dayET(g.ko), dayUTC(g.ko)].forEach(function (dd) { reqs[g.lg + '|' + dd] = 1; });
    });
    var keys = Object.keys(reqs);
    lastFetch = now;
    if (!keys.length) { stamp(); return; }
    busy = true;
    Promise.all(keys.map(function (k) {
      var p = k.split('|');
      return fetch('https://site.api.espn.com/apis/site/v2/sports/' + p[0] + '/scoreboard?dates=' + p[1])
        .then(function (r) { return r.ok ? r.json() : {events: []}; }).catch(function () { return {events: []}; });
    })).then(function (all) {
      all.forEach(function (js, i) {
        var mins = keys[i].indexOf('football/') === 0 ? 140 : 95;  // the least time from kickoff to a result
        (js.events || []).forEach(function (e) {
          var c = (e.competitions || [])[0]; if (!c) return;
          var h = null, a = null;
          (c.competitors || []).forEach(function (t) { if (t.homeAway === 'home') h = t; else if (t.homeAway === 'away') a = t; });
          var st = (e.status || {}).type || {}, s = st.state, dt = st.shortDetail || st.detail || '';
          // 'off': postponed / cancelled / abandoned, or shown as over before it could have been - no score, no grade
          if (s === 'post' && (st.completed === false || OFFRX.test((st.name || '') + ' ' + dt) ||
              (e.date && Date.now() < new Date(e.date).getTime() + mins * 60000))) s = 'off';
          LIVE[e.id] = {state: s, detail: dt, hs: h && h.score, as: a && a.score};
        });
      });
      G.forEach(apply); liveResults(); stamp();
    }).finally(function () { busy = false; });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', function () { refresh(true); });
  else refresh(true);
  document.addEventListener('visibilitychange', function () { if (document.visibilityState === 'visible') refresh(false); });
  window.addEventListener('focus', function () { refresh(false); });
  setInterval(function () {
    if (document.visibilityState !== 'visible') return;
    var now = Date.now();
    var live = G.some(function (g) {
      var l = LIVE[g.eid], st = l ? l.state : g.st, k = g.ko ? new Date(g.ko).getTime() : 0;
      return st === 'in' || (st !== 'post' && k && now > k && now - k < 5 * 3600000);
    });
    if (live) refresh(true);
  }, 120000);
})();
"""

# The Run button (starts the model on GitHub with a key saved on this phone, then reloads with the results), and
# picking up newer pages: every run writes status.json next to the page, so an open page notices a newer one.
CLOUD_JS = r"""
(function () {
  var C = window.OS || {}, KEY = 'oddsea-key', RUN = 'oddsea-run', VIEW = 'oddsea-view';
  var T = C.steps || {}, W = C.weights || {};
  var LABEL = {run: 'Running the model', scores: 'Updating scores', history: 'Rebuilding history'};
  var cur = null, timer = null, hiddenAt = 0, touched = false;
  function $(id) { return document.getElementById(id); }
  function get(k, s) { try { return (s || localStorage).getItem(k); } catch (e) { return null; } }
  function put(k, v, s) { try { var st = s || localStorage; if (v == null) st.removeItem(k); else st.setItem(k, v); } catch (e) {} }
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
    return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]; }); }

  // ---- keep what you were looking at across the page's own reloads
  function view() {
    var sec = document.querySelector('.sec.on'), d = null;
    document.querySelectorAll('.dsnap').forEach(function (e) { if (e.style.display !== 'none') d = e; });
    var g = d ? (window.BM || [])[parseInt(d.id.slice(1), 10)] : null;
    return {tab: sec ? sec.id : 'games', game: g ? g.home + '|' + g.away : null,
            detail: document.body.classList.contains('show-detail'), y: window.scrollY};
  }
  function reload(b) {
    put(VIEW, JSON.stringify(view()), sessionStorage);
    if (b) put('oddsea-tried', b, sessionStorage);
    location.replace(location.pathname + '?v=' + encodeURIComponent(b || Date.now()));
  }
  (function restore() {
    var v = null;
    try { v = JSON.parse(get(VIEW, sessionStorage) || 'null'); } catch (e) {}
    put(VIEW, null, sessionStorage);
    if (!v) return;
    var b = document.querySelector('.tabs button[onclick*="\'' + v.tab + '\'"]');
    if (b && v.tab !== 'games') tab(v.tab, b);
    var g = v.game && (window.BM || []).filter(function (x) { return x.home + '|' + x.away === v.game; })[0];
    if (g) { show(g.i); if (!v.detail) document.body.classList.remove('show-detail'); }
    if (!v.y) return;
    var lt = document.querySelector('#' + v.tab + ' .lazytab[data-src]');   // a tab that loads when opened: once it has
    if (lt && window.bmLoad) bmLoad(lt, function () { window.scrollTo(0, v.y); });
    else setTimeout(function () { window.scrollTo(0, v.y); }, 40);
  })();

  // ---- a newer page published (a scheduled run, or a run started somewhere else)?
  function check(auto) {
    if (!C.build || location.protocol === 'file:') return;
    fetch('status.json?t=' + Date.now(), {cache: 'no-store'}).then(function (r) { return r.ok ? r.json() : null; })
      .then(function (s) {
        if (!s || !s.build || cur) return;
        if (s.build === C.build) return autoRun(s);   // this is the newest page: are its prices fresh enough?
        if (auto && get('oddsea-tried', sessionStorage) !== s.build) return reload(s.build);  // never loops
        var n = $('osnew'); if (n) n.hidden = false;
      }).catch(function () {});
  }
  ['pointerdown', 'keydown'].forEach(function (ev) {
    window.addEventListener(ev, function () { touched = true; }, {once: true, passive: true}); });
  setTimeout(function () { check(!touched); }, 1500);   // opened an older copy: swap to the newest straight away
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'hidden') { hiddenAt = Date.now(); return; }
    check(hiddenAt && Date.now() - hiddenAt > 60000);   // back after a minute or more: load the newest
  });
  setInterval(function () { if (document.visibilityState === 'visible') check(false); }, 180000);

  window.OSRun = {reload: function (b) { reload(b); }, tap: function () {}, sheet: function () {},
                  hide: function () { var c = $('oscard'); if (c) c.hidden = true; }};
  if (!C.repo) return;

  // ---- Run on GitHub
  var API = 'https://api.github.com/repos/' + C.repo;
  function key() { return get(KEY) || ''; }
  function gh(method, path, body, k) {
    var h = {'Accept': 'application/vnd.github+json'}, t = k || key();
    if (t) h.Authorization = 'Bearer ' + t;
    if (body) h['Content-Type'] = 'application/json';
    return fetch(API + path, {method: method, headers: h, cache: 'no-store', body: body ? JSON.stringify(body) : undefined})
      .then(function (r) {
        if (r.status === 204) return null;
        return r.json().catch(function () { return null; }).then(function (j) {
          if (!r.ok) { var e = new Error((j && j.message) || ('GitHub said ' + r.status)); e.status = r.status; throw e; }
          return j;
        });
      });
  }
  function card(title, msg, frac, err) {
    var c = $('oscard'); if (!c) return;
    c.hidden = false; c.classList.toggle('err', !!err);
    $('ostitle').textContent = title; $('osmsg').innerHTML = msg;
    if (frac != null) $('osfill').style.width = Math.round(100 * Math.max(0.03, Math.min(1, frac))) + '%';
    if (err) $('ostime').textContent = '';
  }
  function busy(on) {
    var b = $('osrun'); if (!b) return;
    b.classList.toggle('busy', on); b.querySelector('span').textContent = on ? 'Running' : 'Run';
  }
  function tick() {
    if (!cur) return;
    var s = Math.max(0, Math.round((Date.now() - cur.t0) / 1000));
    $('ostime').textContent = Math.floor(s / 60) + ':' + ('0' + s % 60).slice(-2);
  }
  function keep() { put(RUN, cur ? JSON.stringify(cur) : null); }
  function stop() { cur = null; keep(); busy(false); clearInterval(timer); timer = null; }
  function fail(msg) { stop(); card('Couldn’t finish', msg, 1, true); }
  function explain(e) {
    if (!e || !e.status) return 'Couldn’t reach GitHub. Check the connection and tap Run again.';
    if (e.status === 401) return 'GitHub rejected the saved key (expired or deleted?). Tap Run to save a new one.';
    if (e.status === 403 || e.status === 404) return 'This key can’t start runs. It needs <b>Actions: Read and write</b> on ' +
      esc(C.repo) + '. Tap Run to save a different key.';
    return esc(e.message);
  }
  function start(kind, again, note) {
    if (!key()) return sheet();
    if (cur && !again) { var c = $('oscard'); if (c) c.hidden = false; return; }
    closeSheet();
    var before = 0;
    cur = {kind: kind, t0: again && cur ? cur.t0 : Date.now(), id: null, before: 0, again: !!again};
    keep(); busy(true); tick();
    if (!timer) timer = setInterval(tick, 1000);
    card(LABEL[kind] + ' on GitHub', again ? 'A scheduled update went first; starting again…' : (note || 'Starting…'), 0.02);
    gh('GET', '/actions/workflows/' + C.wf + '/runs?per_page=5').then(function (j) {
      ((j && j.workflow_runs) || []).forEach(function (r) { if (r.id > before) before = r.id; });
      return gh('POST', '/actions/workflows/' + C.wf + '/dispatches', {ref: C.branch || 'main', inputs: {kind: kind}});
    }).then(function () {
      cur.before = before; keep(); setTimeout(poll, 3000);
    }).catch(function (e) {
      if (e && (e.status === 401 || e.status === 403 || e.status === 404)) put(KEY, null);
      fail(explain(e));
    });
  }
  function poll() {
    if (!cur) return;
    var p = cur.id ? gh('GET', '/actions/runs/' + cur.id) :
      gh('GET', '/actions/workflows/' + C.wf + '/runs?event=workflow_dispatch&per_page=10').then(function (j) {
        // not a run lined up by GitHub itself (oddsea-next.yml starts those as github-actions[bot])
        var n = ((j && j.workflow_runs) || []).filter(function (r) {
          var a = r.triggering_actor || r.actor || {};
          return r.id > cur.before && a.type !== 'Bot' && !/\[bot\]$/.test(a.login || '');
        });
        n.sort(function (a, b) { return a.id - b.id; });
        return n[0] || null;
      });
    p.then(function (r) {
      if (!cur) return;
      if (!r) {
        if (Date.now() - cur.t0 > 150000) return fail('GitHub took the request but no run showed up. Look in the repo’s Actions tab.');
        return setTimeout(poll, 4000);
      }
      cur.id = r.id; cur.errs = 0; keep();
      if (r.status === 'completed') return done(r);
      return steps(r).then(function () { setTimeout(poll, 4000); });
    }).catch(function (e) {
      if (e && (e.status === 401 || e.status === 403)) return fail(explain(e));
      cur.errs = (cur.errs || 0) + 1;
      if (cur.errs > 20) return fail('Lost track of the run on GitHub. It may still finish; this page picks up ' +
                                     'the new results by itself when it does.');
      setTimeout(poll, 8000);   // a hiccup: keep following
    });
  }
  function steps(r) {
    var title = LABEL[cur.kind] + ' on GitHub';
    if (r.status !== 'in_progress') { card(title, 'Waiting for a GitHub computer…', 0.04); return Promise.resolve(); }
    return gh('GET', '/actions/runs/' + r.id + '/jobs').then(function (j) {
      var jobs = (j && j.jobs) || [], all = [], tot = jobs.length > 1 ? 0 : 1, got = 0, now = null;
      jobs.forEach(function (jb) { (jb.steps || []).forEach(function (s) { if (!/^(Post |Complete job)/.test(s.name)) all.push(s); }); });
      all.forEach(function (s) {
        var w = W[s.name] || 1; tot += w;
        if (s.status === 'completed') got += w; else if (s.status === 'in_progress' && !now) now = s.name;
      });
      var msg = now === 'Run the model' ? 'Fitting, pricing and simulating every game' : (T[now] || now || 'Working');
      card(title, esc(msg) + '…', all.length ? got / Math.max(tot, 1) : 0.06);
    }).catch(function () {});
  }
  function done(r) {
    if (r.conclusion === 'cancelled' && !cur.again) return start(cur.kind, true);  // a scheduled update took its place
    if (r.conclusion !== 'success') return fail('The run ended “' + esc(r.conclusion) + '”. <a href="' +
      esc(r.html_url) + '" target="_blank" rel="noopener">See what happened on GitHub</a>.');
    card('Done', 'Loading the new results…', 1);
    var n = 0;
    (function wait() {   // the page is live a moment after the run finishes
      fetch('status.json?t=' + Date.now(), {cache: 'no-store'}).then(function (x) { return x.ok ? x.json() : null; })
        .catch(function () { return null; }).then(function (s) {
          if ((s && s.build && s.build !== C.build) || ++n > 40) { stop(); return reload(s && s.build); }
          setTimeout(wait, 2000);
        });
    })();
  }
  function closeSheet() { ['ossheet', 'osbg'].forEach(function (id) { var e = $(id); if (e) e.remove(); }); }
  function sheet() {
    closeSheet();
    var k = key(), who = C.repo.split('/'), bg = document.createElement('div'), s = document.createElement('div');
    bg.id = 'osbg'; bg.className = 'osbg'; bg.onclick = closeSheet;
    s.id = 'ossheet'; s.className = 'ossheet'; s.setAttribute('role', 'dialog'); s.setAttribute('aria-modal', 'true');
    s.innerHTML = k ? (
      '<h4>Run OddSea on GitHub</h4>' +
      '<p class="note">A key is saved on this phone. <b>Run</b> starts a full model run (fresh DraftKings, Kalshi and Polymarket ' +
      'prices, about a minute) and this page reloads when it’s done. GitHub is also scheduled to run it every 2 ' +
      'hours and more often before kickoffs, but it skips many of those runs.</p>' +
      '<p class="note"><b>Automatic runs: ' + (autoOn() ? 'on' : 'off') + '.</b> When on, opening this page within ' +
      (C.auto_h || 6) + ' hours of a kickoff with prices over ' + (C.auto_min || 60) + ' minutes old starts a run by ' +
      'itself, so what you see before betting is fresh.</p>' +
      '<div class="osbtns"><button class="btn btn-primary" data-k="run">Run the model now</button>' +
      '<button class="btn btn-default" data-k="scores">Update scores now</button></div>' +
      '<div class="osbtns"><button class="btn btn-default" data-x="auto">' +
      (autoOn() ? 'Turn automatic runs off' : 'Turn automatic runs on') + '</button></div>' +
      '<div class="osbtns"><button class="btn btn-default" data-x="forget">Remove the key from this phone</button>' +
      '<button class="btn btn-default" data-x="close">Close</button></div>'
    ) : (
      '<h4>Run OddSea from this page</h4>' +
      '<p class="note">Tapping <b>Run</b> starts the model on GitHub (about a minute) and reloads this page with the ' +
      'results. It needs a GitHub key saved on this phone, once:</p>' +
      '<ol><li>Open <a href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noopener">' +
      'GitHub › new fine-grained key</a> (signed in as ' + esc(who[0]) + ').</li>' +
      '<li>Name it “OddSea phone”. <b>Repository access</b>: Only select repositories › <b>' + esc(who[1]) + '</b>.</li>' +
      '<li><b>Permissions</b> › Repository permissions › <b>Actions: Read and write</b>. Nothing else.</li>' +
      '<li>Generate it, copy it, paste it here.</li></ol>' +
      '<input id="oskey" type="password" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="github_pat_…">' +
      '<div id="oserr" class="oserr" role="alert"></div>' +
      '<div class="osbtns"><button class="btn btn-primary" data-x="save">Save the key and run</button>' +
      '<button class="btn btn-default" data-x="close">Not now</button></div>' +
      '<p class="note small">The key stays in this browser on this phone. It can only start and follow OddSea’s ' +
      'runs; remove it here or delete it on GitHub any time.</p>'
    );
    s.addEventListener('click', function (ev) {
      var t = ev.target.closest('button'); if (!t) return;
      if (t.dataset.k) return start(t.dataset.k);
      var x = t.dataset.x;
      if (x === 'close') return closeSheet();
      if (x === 'forget') { put(KEY, null); return closeSheet(); }
      if (x === 'auto') { put(AUTO, autoOn() ? 'off' : null); return sheet(); }
      if (x === 'save') {
        var v = ($('oskey').value || '').trim(), er = $('oserr');
        if (!/^(github_pat_|ghp_)[A-Za-z0-9_]{20,}$/.test(v)) {
          er.textContent = 'That doesn’t look like a GitHub key (they start with github_pat_).'; return; }
        t.disabled = true; er.textContent = 'Checking the key…';
        gh('GET', '/actions/workflows/' + C.wf, null, v).then(function () { put(KEY, v); start('run'); })
          .catch(function (e) {
            t.disabled = false;
            er.innerHTML = e && e.status === 401 ? 'GitHub rejected that key. Copy it again (all of it).' : explain(e);
          });
      }
    });
    document.body.appendChild(bg); document.body.appendChild(s);
    var i = $('oskey'); if (i) setTimeout(function () { i.focus(); }, 300);
  }
  // ---- fresh prices before you bet. GitHub skips many scheduled runs, so a page opened (or kept open) within
  // C.auto_h hours of a kickoff, with prices over C.auto_min minutes old, starts a run itself with the saved key,
  // at most one every 20 minutes from this phone. Run options switches it off.
  var AUTO = 'oddsea-auto', AUTO_AT = 'oddsea-auto-at';
  function autoOn() { return get(AUTO) !== 'off'; }
  function autoRun(s) {
    if (!C.repo || cur || !key() || !autoOn() || document.visibilityState !== 'visible') return;
    var now = Date.now(), ran = new Date((s && s.ran_utc) || C.ran || 0).getTime();
    if (!ran || now - ran < (C.auto_min || 60) * 60000) return;
    var soon = (window.BM || []).some(function (g) {
      var k = g.ko ? new Date(g.ko).getTime() : 0;
      return g.st === 'pre' && k > now && k - now < (C.auto_h || 6) * 3600000;
    });
    if (!soon || now - parseInt(get(AUTO_AT) || '0', 10) < 20 * 60000) return;
    put(AUTO_AT, String(now));
    start('run', false, 'These prices are ' + Math.round((now - ran) / 60000) + ' minutes old and a game starts soon: ' +
          'getting fresh ones (about a minute)…');
  }
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closeSheet(); });
  window.OSRun.tap = function () { if (!key()) return sheet(); start('run'); };
  window.OSRun.sheet = sheet;
  try {   // a run started before this page loaded (or before the last reload): keep following it
    var s = JSON.parse(get(RUN) || 'null');
    if (s && Date.now() - s.t0 < 3600000) {
      cur = s; busy(true); tick(); timer = setInterval(tick, 1000);
      card(LABEL[s.kind] + ' on GitHub', 'Checking on the run…', 0.05); poll();
    } else put(RUN, null);
  } catch (e) {}
})();
"""
AUTO_MIN = 60   # the phone page starts a run by itself when its prices are older than this (minutes)...
AUTO_H = 6      # ...and a game kicks off within this many hours (at most one every 20 minutes per phone)
PLAY_SVG = '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M7 4.5v15a1 1 0 0 0 1.5.86l12.5-7.5a1 1 0 0 0 0-1.72L8.5 3.64A1 1 0 0 0 7 4.5z"/></svg>'


def live_data(res: engine.RunResult) -> list[dict]:
    """What the phone page needs to keep scores and results current by itself (ESPN ids, bets, predictions)."""
    import datetime as _dt
    from . import espn as ESP, picks as PK, results as R
    ran = pd.Timestamp(res.ran_at)
    ran = (ran.tz_localize(_dt.datetime.now().astimezone().tzinfo) if ran.tzinfo is None else ran).tz_convert("UTC").tz_localize(None)
    out = []
    for i, d in enumerate(res.games):
        e = d.get("espn") or {}
        gb = None if d.get("started") else PK.game_bet(d)
        bet = None
        if gb:
            src, b = gb
            bet = {"m": b["market"], "s": A.bet_side(d, b), "l": None if b.get("line") is None else float(b["line"]),
                   "o": float(b["odds"]), "kind": PK.bet_kind(d, src),
                   "txt": f"{engine.describe_bet({**b, 'home': d['home'], 'away': d['away']})} {A.amer(b['odds'])}"}
        pr = A.game_prediction(d)
        ko = A._kick_utc(d)
        out.append({"i": i, "eid": e.get("espn_id"), "lg": ESP.LEAGUES.get(d["comp"]),
                    "ko": (ko.isoformat() + "Z") if ko is not None else None, "st": e.get("state") or "pre",
                    "sport": d["sport"], "home": d["home"], "away": d["away"],
                    "match": f"{d['away']} @ {d['home']}" if d["sport"] == "nfl" else f"{d['home']} v {d['away']}",
                    "bet": bet, "pred": pr["result"] if pr else None, "predtxt": R.result_words(pr) if pr else "",
                    "priced": bool(ko is not None and engine.priced_before_kickoff(d))})
    return out


def _build_id() -> str:
    import datetime as _dt
    b = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{b}-{os.environ['GITHUB_RUN_ID']}" if os.environ.get("GITHUB_RUN_ID") else b


def _utc_iso(t) -> str:
    """A run time (this machine's clock) as UTC ISO text, e.g. 2026-11-30T16:03:45Z."""
    import datetime as _dt
    t = pd.Timestamp(t)
    t = t.tz_localize(_dt.datetime.now().astimezone().tzinfo) if t.tzinfo is None else t
    return t.tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")


def status_data(res: engine.RunResult, build: str) -> dict:
    """status.json beside the page: lets an open page notice a newer one (and how old its prices are), and tells
    the scheduled updates whether any game is live, waiting for a result or about to start."""
    import datetime as _dt
    return {"build": build, "built": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "ran_at": str(res.ran_at), "ran_utc": _utc_iso(res.ran_at),
            "scores_at": str(getattr(res, "scores_at", None) or ""),
            "games": [{"ko": g["ko"], "st": g["st"], "match": g["match"]} for g in live_data(res)]}


def _frag(el_id: str, html) -> str:
    """A part of the page loaded when it's first opened: a script handing its HTML to the page (JS bmPanel)."""
    return f"bmPanel({json.dumps(el_id)}, {json.dumps(str(html))});\n"


def _ph_part(data: dict) -> str:
    """The players' seasons for the prop sheets as a part of the page: a script that adds them as JSON (#bmph,
    read by theme.PAGE_JS when a sheet opens). pagecheck checks this exact form."""
    return ("(function () { var s = document.createElement('script'); s.type = 'application/json'; s.id = 'bmph'; "
            "s.textContent = " + json.dumps(json.dumps(data, separators=(",", ":"))) + "; document.body.appendChild(s); })();\n")


def health_rows(res: engine.RunResult) -> list[tuple[str, str, str]]:
    """The data-health panel: (source, 'ok' / 'warn' / 'info', what this run had), over the games still to come."""
    up = [d for d in res.games if A.card_group(d) != "started"]
    nfl = [d for d in up if d["sport"] == "nfl"]
    soc = [d for d in up if d["sport"] == "soccer"]
    rows = []
    if up:
        q = [A.data_quality(d) for d in up]
        priced = sum(1 for x in q if x["venues"])
        ven = collections.Counter(v for x in q for v in x["venues"])
        rows.append(("Prices", "ok" if priced == len(up) else "warn",
                     f"{priced} of {len(up)} games to come priced where you can bet"
                     + (" (" + ", ".join(f"{k} {v}" for k, v in ven.items()) + ")" if ven else "")))
        mk = sum(1 for d in up if A.market_chances(d) is not None)
        rows.append(("Market chances (no vig)", "ok" if mk == len(up) else "warn", f"{mk} of {len(up)} games"))
        est = sum(1 for d in up if d.get("kickoff_est"))
        rows.append(("Kickoff times", "warn" if est else "ok", f"{est} estimated" if est else "all from ESPN's schedule"
                     if all(str(d.get("kickoff_src") or "") == "espn" for d in up) else "all confirmed"))
    if nfl:
        inj = sum(1 for d in nfl if d.get("injuries"))
        rows.append(("NFL injuries (ESPN)", "ok" if inj == len(nfl) else "warn", f"{inj} of {len(nfl)} games"))
        wx = sum(1 for d in nfl if d.get("weather"))
        rows.append(("NFL weather", "ok" if wx == len(nfl) else "warn", f"{wx} of {len(nfl)} games"))
    if soc:
        av = sum(1 for d in soc if "absences" in A.data_quality(d)["have"])
        rows.append(("Soccer absences", "ok" if av == len(soc) else "warn", f"{av} of {len(soc)} matches"
                     + ("" if av == len(soc) else ": FotMob isn't answering automated requests; FPL covers the "
                        "Premier League")))
        lu = sum(1 for d in soc if (d.get("lineup") or {}).get("type") == "confirmed")
        rows.append(("Soccer lineups", "info", f"{lu} of {len(soc)} confirmed (teams name them about an hour before "
                     "kickoff)"))
    return rows


def build_html(res: engine.RunResult, build: str | None = None) -> str:
    """The whole page in one file (every game page and tab inline): for publishing index.html on its own."""
    return build_page(res, build, lazy=False)[0]


def build_page(res: engine.RunResult, build: str | None = None, lazy: bool = True) -> tuple[str, dict]:
    """(index.html, {path: script}). lazy: each game's page (but the first) and the Results, Model history and Pick
    tracker tabs go in g/<build>/*.js, loaded when first opened, and the prop sheets' player seasons in
    g/<build>/ph.js, loaded after the page has drawn. The page itself is then a small fraction of the whole."""
    from . import cloud
    build = build or _build_id()
    base, parts = f"g/{build}", {}
    rp = cloud.repo() if (cloud.in_actions() or cloud.enabled()) else None  # a Run button only where runs can start
    unit = slate.user_config().get("unit", 10)
    games = res.games
    # game list: best bets first, under a heading per label; games under way or finished in their own closed box
    ordered = A.order_games(list(enumerate(games)))
    first = ordered[0][0] if ordered else None
    groups: dict[str, list] = {}
    for n, (i, d) in enumerate(ordered):
        g = A.card_group(d)
        card = A.game_card(i, d, i == first, onclick=f"show({i})",  # its bet line opens the sheet on its page
                           sheet=A.sheet_id("g", engine.game_id(d)))
        ko = A._kick_utc(d)
        card.attrs.update({"data-g": g, "data-o": str(n), "data-ko": (ko.isoformat() + "Z") if ko is not None else ""})
        groups.setdefault(g, []).append(card)
    up_secs = [tags.section(tags.div(A.GROUP_TITLE[g], " · ", tags.span(str(len(cs)), class_="n"), class_="daygroup"),
                            *cs, class_="ggroup", **{"data-g": g}) for g, cs in groups.items() if g != "started"]
    up_secs.append(tags.section(tags.div("By kickoff · ", tags.span("0", class_="n"), class_="daygroup"),
                                class_="ggroup flatg", **{"data-g": "flat"}))
    done = groups.get("started") or []
    done_sec = tags.section(
        tags.button(tags.span(A.GROUP_TITLE["started"], " · ", tags.span(str(len(done)), class_="n")),
                    tags.span("›", class_="chev", **{"aria-hidden": "true"}), type="button", class_="donebtn",
                    onclick="bmDone()", **{"aria-expanded": "false", "aria-controls": "donebox"}),
        *done, id="donebox", class_="ggroup donebox", **{"data-g": "started"}) if done else None
    items = [tags.div(*up_secs, id="upnext"), done_sec,
             tags.div("No games match these filters.", id="kempty", class_="empty", style="display:none")]
    details, sheets = [], {}
    for i, d in enumerate(games):
        try:
            body = A.nfl_detail(d, unit) if d["sport"] == "nfl" else A.soccer_detail(d, unit)
        except Exception as e:
            body = tags.div(f"Could not draw this game: {e}", class_="empty")
        gid = engine.game_id(d)
        sheets[A.sheet_id("g", gid)] = sheets[A.sheet_id("h", gid)] = i  # its sheets live on its page (JS bmSheetWait)
        if lazy and i != first:
            parts[f"{base}/d{i}.js"] = _frag(f"d{i}", body)
            details.append(tags.div(id=f"d{i}", class_="dsnap", style="display:none", **{"data-src": f"{base}/d{i}.js"}))
        else:
            details.append(tags.div(body, id=f"d{i}", class_="dsnap", style="" if i == first else "display:none"))

    def lazytab(name, content):
        if not lazy or content is None:
            return content
        parts[f"{base}/tab-{name}.js"] = _frag(f"t_{name}", content)
        return tags.div(tags.div(tags.span(class_="spin", **{"aria-hidden": "true"}), "Loading…", class_="lazy-wait"),
                        id=f"t_{name}", class_="lazytab", **{"data-src": f"{base}/tab-{name}.js"})

    comps = sorted({d["comp"] for d in games}, key=lambda c: list(A.COMP_NAMES).index(c) if c in A.COMP_NAMES else 9)
    chips = tags.div(tags.button("All", class_="on", onclick="league('ALL', this)", **{"aria-pressed": "true"}),
                     *[tags.button(A.COMP_NAMES.get(c, c), onclick=f"league('{c}', this)", **{"aria-pressed": "false"})
                       for c in comps],
                     class_="chips lchips", role="group", **{"aria-label": "League"})  # not a game's props team tabs
    kn = A.kind_counts(games)  # kchips: the label filter (the counts follow the league filter)
    kchips = tags.div(*[tags.button(lab, tags.span(str(kn.get(k, 0)), class_="n"), class_="on" if k == "ALL" else None,
                                    onclick=f"kindf('{k}', this)",
                                    **{"data-k": k, "aria-pressed": "true" if k == "ALL" else "false"})
                        for k, lab in A.KIND_FILTER],
                      class_="chips kchips", role="group", **{"aria-label": "Bet label"})
    findbar = tags.div(
        tags.input(type="search", id="gsearch", placeholder="Search teams or leagues", autocomplete="off",
                   oninput="gfind(this.value)", **{"aria-label": "Search games"}),
        tags.div(tags.button("Best first", class_="on", type="button", onclick="sortG('best', this)",
                             **{"aria-pressed": "true"}),
                 tags.button("Kickoff", type="button", onclick="sortG('ko', this)", **{"aria-pressed": "false"}),
                 class_="seg2", role="group", **{"aria-label": "Order"}),
        class_="findbar")

    # recommended bets
    idx = {engine.game_id(d): i for i, d in enumerate(games)}
    cards = []
    recs = engine.bettable(res)
    for n, p in enumerate(recs):  # a recommendation whose game has kicked off stays on its game card
        units = p.get("units") or p["stake"] / unit
        match = f"{p['away']} @ {p['home']}" if p["sport"] == "nfl" else f"{p['home']} v {p['away']}"
        gi = idx.get(f"{p['sport']}|{p['home']}|{p['away']}")
        gd = games[gi] if gi is not None else None
        prop, half = p["market"] == "PROP", A.HV.is_half(p["market"])
        wtxt = A.PR.why(p) if prop else (A.why_text(gd, p, "rec") if gd else "")
        sheet, tap, hint = A.card_tap(p, gd, n, unit, f"openGame({gi})" if gi is not None else None)
        cards.append(tags.div(
            tags.div(f"{A.COMP_NAMES.get(p['comp'], p['comp'])} - {pd.Timestamp(p['game_date']):%a %d %b}",
                     " ", tags.span("PLAYER PROP", class_="badge-old") if prop else None,
                     tags.span("HALF", class_="badge-old") if half else None, class_="gtop"),
            tags.div(match, style="margin-top:6px;font-weight:600"),
            tags.div(tags.b("Prediction: "), A.pred_text(gd), class_="note", style="margin-top:4px")
            if gd and not prop else None,
            tags.div(engine.describe_bet(p), class_="bet"),
            tags.div(f"{A.amer(p['odds'])} at {A.BOOKS.get(p['book'], p['book'])}" + ("" if half else A.venue_price(p))),
            tags.div(A.HV.how_to(p), class_="note") if half else None,
            tags.div(A.prices_line(gd, p), class_="note") if gd and A.prices_line(gd, p) else None,
            tags.div(f"{units:g}u  -  ${units * unit:,.2f}", class_="stake"),
            tags.div(tags.b("Why: "), wtxt, class_="why") if wtxt else None,
            tags.div(HTML(f"Edge <b>{O.spct(p['edge'])}</b> - fair price {A.amer(1 / p['model_prob'])}; only bet at "
                          f"{A.amer(p['odds'])} or better"),
                     tags.br() if hint else None, tags.span(hint, class_="tapmore") if hint else None, class_="note"),
            sheet, class_=f"bm-card {p['sport']}", **tap))
    earlier = A.earlier_block(res, unit, lambda i, d: f"openGame({i})")
    bets = tags.div(A.bets_head(recs, unit), tags.div(*cards, class_="bm-cards")) if cards else tags.div(tags.div(
        "No new bets cleared the minimum edge on this run." + (" Bets found earlier that are still open are just below."
                                                              if earlier else "")
        + " The model's best bet on every game is further down.", class_="empty"), A.bets_head([], unit))
    bets = tags.div(bets, earlier, A.price_checks_block(games), A.sim_picks_block(games),
                    A.all_bets_table(games, lambda i, d: f"openGame({i})", unit, res.ran_at))

    # tracker: only the bets that cleared the edge (the same view as the PC app's Pick tracker)
    from . import tracker as TR
    tracker = TR.view(unit, games, slate.user_config().get("min_edge"))
    try:
        from . import pricelog
        price_sec = pricelog.view()
    except Exception:
        price_sec = None

    # results: how the forecasts have done, the ledger, model vs books vs actual (leans, least-bad, the price log)
    from . import perf, results as R
    results_sec = tags.div(perf.view(), ledger_view(), R.view(unit, limit=80), price_sec)

    # model history: every past game predicted vs what happened
    from . import history as H
    try:
        hf = H.frame()
    except Exception:
        hf = pd.DataFrame()
    if len(hf):
        hist_sec = tags.div(
            tags.div(H.INTRO, class_="hintro"),
            tags.div(tags.button("NFL", class_="on", onclick="hsport('nfl', this)"),
                     tags.button("Soccer", onclick="hsport('soccer', this)"), class_="chips hchips"),
            tags.div(H.view(hf[hf["sport"] == "nfl"], "nfl", "all seasons", 60), id="h_nfl"),
            tags.div(H.view(hf[hf["sport"] == "soccer"], "soccer", "all seasons", 60), id="h_soccer", style="display:none"))
    else:
        hist_sec = tags.div("History not built yet. On the PC: Model history tab > Rebuild history.", class_="empty")

    ran = res.ran_at.strftime("%a %d %b, %I:%M %p").replace(", 0", ", ")
    sc = getattr(res, "scores_at", None)
    sc_txt = sc.strftime("%a %I:%M %p").replace(" 0", " ") if sc is not None else "as of the run"
    nrec = len(engine.bettable(res))
    run_btn = tags.button(HTML(PLAY_SVG), tags.span("Run"), id="osrun", type="button", class_="run-btn",
                          onclick="OSRun.tap()", title="Run the model on GitHub now (about a minute)") if rp else None
    # under the filters: how old the prices are (the page keeps it current), how many games, and the data's health
    hrows = health_rows(res)
    gaps = sum(1 for _, lv, _ in hrows if lv == "warn")
    n_done = len(groups.get("started") or [])
    status = tags.div(
        tags.span(tags.span(id="pxdot", class_="dot"), "Prices ", tags.b(f"from {ran}", id="pxage"), class_="it",
                  title=f"Model run {ran}"),
        tags.span(tags.b(str(len(games) - n_done)), " to come · ", tags.b(str(n_done)), " under way or finished",
                  class_="it"),
        tags.span(tags.button("Data: " + ("complete" if not gaps else f"{gaps} gap{'s' if gaps != 1 else ''}") + " ▾",
                              type="button", onclick="bmHealth(this)", **{"aria-expanded": "false", "aria-controls": "health"}),
                  class_="it"),
        class_="statusbar")
    cadence = ("Runs repeat about every 20 minutes in the 6 hours before kickoffs (GitHub skips some); this phone starts "
               "one if prices are over an hour old then. Tap Run for fresh prices." if rp else
               "Prices and injuries are as of the model run; on the PC, Run model for fresh ones.")
    health = tags.div(
        tags.table(tags.tbody(*[tags.tr(tags.td(nm), tags.td(tags.span(class_=f"hdot {lv}" if lv != "ok" else "hdot"),
                                                             {"ok": "OK", "warn": "Gap", "info": "Info"}[lv], class_="q"),
                                        tags.td(txt)) for nm, lv, txt in hrows])) if hrows else None,
        tags.div(cadence + " Scores update live from ESPN while this page is open. ",
                 tags.button("Run options", type="button", class_="oslink", onclick="OSRun.sheet()") if rp else None,
                 class_="note"),
        tags.details(tags.summary("Notes from this run"), tags.ul(*[tags.li(str(x)) for x in (res.notes or [])]))
        if res.notes else None,
        id="health", class_="health", hidden="")
    pxwarn = tags.div("Prices are over an hour old and may have moved. " +
                      ("Tap Run for fresh ones." if rp else "On the PC: Run model for fresh ones."),
                      id="pxwarn", class_="stale", hidden="")
    hint = tags.div("Chances on each card blend the model with the market; the likeliest exact score has its own, "
                    "much smaller, chance. Tap a game for the model and the market on their own.",
                    class_="pagehint cards")
    ph = A.ph_data(games)
    if lazy and ph:
        parts[f"{base}/ph.js"] = _ph_part(ph)
    os_cfg = {"repo": rp, "wf": cloud.WORKFLOW, "branch": os.environ.get("GITHUB_REF_NAME") or "main",
              "build": build, "steps": cloud.STEP_TEXT, "weights": cloud.STEP_WEIGHT,
              "ran": _utc_iso(res.ran_at), "auto_min": AUTO_MIN, "auto_h": AUTO_H,
              "ph": f"{base}/ph.js" if lazy and ph else None}
    run_ui = [tags.div(tags.div(tags.b("Running the model on GitHub", id="ostitle"), tags.span(id="ostime", class_="ostime"),
                                tags.button("×", type="button", class_="osx", onclick="OSRun.hide()",
                                            **{"aria-label": "Hide"}), class_="osrow"),
                       tags.div(id="osmsg", class_="osmsg"), tags.div(tags.i(id="osfill"), class_="osprog"),
                       id="oscard", class_="oscard", hidden="", role="status", **{"aria-live": "polite"}),
              tags.button("New results are ready · ", tags.b("Refresh"), id="osnew", type="button", class_="osnew",
                          hidden="", onclick="OSRun.reload()")]
    page = tags.html(
        tags.head(tags.meta(charset="utf-8"),
                  tags.meta(name="viewport", content="width=device-width, initial-scale=1, viewport-fit=cover"),
                  tags.meta(name="theme-color", content="#0b1220"),
                  tags.title(f"{T.APP_NAME} - latest run"),
                  tags.script(HTML(T.PAGE_JS)),
                  HTML(T.FONTS),
                  tags.link(rel="stylesheet", href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css"),
                  tags.style(HTML(T.CSS))),
        tags.body(
            tags.header(
                tags.div(T.brand(),
                         tags.div(tags.div(f"Model run {ran}"),
                                  tags.div(tags.span(f"Scores {sc_txt}", id="scinfo"), tags.span(id="liveinfo")),
                                  class_="runinfo"),
                         run_btn, T.theme_button(), class_="topbar"),
                tags.nav(tags.button("Games", id="tabgames", class_="on", onclick="tab('games', this)",
                                     **{"aria-current": "page"}),
                         tags.button("Bets to take", tags.span(str(nrec), class_="count") if nrec else None,
                                     onclick="tab('bets', this)"),
                         tags.button("Results", onclick="tab('results', this)"),
                         tags.button("Model history", onclick="tab('history', this)"),
                         tags.button("Pick tracker", onclick="tab('tracker', this)"), class_="tabs",
                         **{"aria-label": "Sections"}),
                class_="appbar"),
            tags.main(
                tags.div(chips, kchips, findbar, status, health, pxwarn, hint,
                         tags.div(tags.div(*items, id="game_list"), tags.div(*details, id="game_detail"),
                                  class_="layout"), id="games", class_="sec on"),
                tags.div(bets, id="bets", class_="sec"),
                tags.div(tags.div(id="live_results"), lazytab("results", results_sec), id="results", class_="sec"),
                tags.div(lazytab("history", hist_sec), id="history", class_="sec"),
                tags.div(lazytab("tracker", tracker), id="tracker", class_="sec"),
                class_="wrap"),
            *run_ui,
            None if lazy else A.ph_script(games),  # each player's season, for the prop sheets (theme.PAGE_JS)
            tags.script(HTML(JS)),
            tags.script(HTML("window.BMS = " + json.dumps(sheets) + ";")),
            tags.script(HTML("window.BM = " + json.dumps(live_data(res)).replace("</", "<\\/") + ";\n"
                             "window.OS = " + json.dumps(os_cfg).replace("</", "<\\/") + ";")),
            tags.script(HTML(LIVE_JS)),
            tags.script(HTML(CLOUD_JS)),
            class_="snap"),
        lang="en")  # lets the browser hyphenate long team names on a phone
    return "<!doctype html>\n" + str(page), parts


LEDGER_CSS = """
.ledger-card { background: var(--surface); border: 1px solid var(--line); border-radius: var(--r-lg); padding: 16px 18px;
  margin: 0 0 16px; max-width: 920px; }
.ledger-card h3 { font-size: 1rem; font-weight: 650; margin: 0 0 8px; color: var(--ink); }
.ledger-card p { color: var(--ink-2); font-size: .86rem; line-height: 1.55; margin: 0 0 8px; }
.ledger-card code { font-size: .8rem; background: var(--surface-3); border-radius: 6px; padding: 1px 6px;
  color: var(--ink); overflow-wrap: anywhere; }
.ledger-card .ok { color: var(--good-ink); font-weight: 700; }
.ledger-card .broken { color: var(--bad-ink); font-weight: 700; }
.ledger-card details { margin-top: 6px; }
.ledger-card summary { cursor: pointer; font-weight: 600; font-size: .86rem; color: var(--brand); }
.ledger-card summary:focus-visible { outline: 2px solid var(--ring); outline-offset: 2px; border-radius: 4px; }
.ledger-card ul { margin: 8px 0 0; padding-left: 18px; color: var(--ink-2); font-size: .84rem; line-height: 1.55; }
.ledger-card li { margin-bottom: 4px; }
"""

METHOD_ITEMS = (
    ("Model (market-anchored)", "OddSea's shipped model. Its soccer team ratings are fitted on past closing prices, "
     "and its NFL ratings mix results, play-by-play efficiency (EPA) and past closing lines, so it leans on the "
     "betting market by design."),
    ("Market", "today's exchange and sharp-book prices with the bookmaker's margin removed."),
    ("Blend", "mostly the market with a small share of the model (5% in soccer, 10-15% in the NFL); the calls "
     "shown on each game come from it. A game with no market price uses the model alone."),
    ("Market-free model", "the same model fitted on results only (and shots, for soccer), with no prices at all. "
     "It's recorded for comparison and doesn't decide any bet."),
    ("Limits", "these are chances, not promises: no forecast here is claimed to beat the betting market, and every "
     "past result, good or bad, stays in the record."),
)


def ledger_view():
    """The Results tab's ledger card: what is recorded, since when, whether the chain checks out, downloads."""
    try:
        from . import ledger as L
        rs = L.rows()
    except Exception:
        return None
    if not rs:
        return None
    ok, n, _ = L.verify(rs)
    info = L.start_info() or {}
    start = (info.get("start_utc") or rs[0]["recorded_utc"] or "")[:10]
    live = collections.Counter(r["entry_type"] for r in rs if r["kind"] == "live")
    imp = sum(1 for r in rs if r["kind"] == "imported")
    return tags.div(
        tags.h3("Forecast ledger"),
        tags.p(f"Since {start}, every forecast this page shows, every bet it lists, and how each game and bet ended "
               "go into an append-only record. Each entry carries the fingerprint (SHA-256) of the one before it, so "
               "changing or deleting any entry breaks every fingerprint after it. A correction is a new entry that "
               "points to the one it replaces."),
        tags.p(f"Recorded live: {live['forecast']:,} forecasts, {live['pick']:,} bets, {live['grade']:,} grades, "
               f"{live['result']:,} results. Copied in when the ledger started: {imp:,} older records, marked "
               "'imported' (the chain shows only that they haven't changed since then)."),
        tags.p("Chain ", tags.span("intact" if ok else "broken", class_="ok" if ok else "broken"),
               f" · {n:,} entries · newest fingerprint ", tags.code(rs[-1]["row_hash"][:16])),
        tags.p("Download ", tags.a("ledger.jsonl", href="ledger.jsonl", download=""), " (every entry with its "
               "fingerprints) or ", tags.a("ledger.csv", href="ledger.csv", download=""), " (one row per entry). "
               "Check it with ", tags.code("python -m betmodel ledger verify --file ledger.jsonl"), "."),
        tags.details(tags.summary("How the forecasts are made"),
                     tags.ul(*[tags.li(tags.b(k + ": "), v) for k, v in METHOD_ITEMS])),
        tags.style(HTML(LEDGER_CSS)),
        class_="ledger-card", id="ledger")


KEEP_BUILDS = 3   # g/<build>/ folders kept on this computer: the newest few (a page still open uses its own build's)
_BUILD_DIR = re.compile(r"^\d{8}T\d{6}Z(-\d+)?$")


def _write(path: Path, text: str) -> None:
    """Write a file whole or not at all (a temporary file, then a rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _prune_builds(folder: Path, keep: str) -> None:
    """Delete older g/<build>/ folders, keeping `keep` and the newest few before it. Only build-named folders."""
    import shutil
    g = folder / "g"
    if not g.is_dir():
        return
    olds = sorted((p for p in g.iterdir() if p.is_dir() and _BUILD_DIR.match(p.name) and p.name != keep),
                  key=lambda p: p.name, reverse=True)
    for p in olds[KEEP_BUILDS - 1:]:
        shutil.rmtree(p, ignore_errors=True)


def save(res: engine.RunResult, lazy: bool = True) -> Path:
    """snapshot/index.html plus status.json (same build id in both), the parts of the page it loads when they're
    first opened (g/<build>/, written before the page that names them), and the forecast ledger's public files.
    lazy=False puts the whole page in index.html (for publishing that one file on its own)."""
    build = _build_id()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    html, parts = build_page(res, build, lazy=lazy)
    for rel, text in parts.items():
        _write(OUT.parent / rel, text)
    _write(OUT, html)
    _write(OUT.parent / "status.json", json.dumps(status_data(res, build)))
    try:
        _prune_builds(OUT.parent, build)
    except OSError as e:
        print(f"  ! older page parts not cleared: {e}")
    try:
        from . import ledger
        ledger.export(OUT.parent)
    except Exception as e:
        print(f"  ! ledger files not written: {type(e).__name__}: {e}")
    return OUT


def publish_github(html: str, token: str, repo: str, path: str = "index.html") -> str:
    """Upload the page to a GitHub repo (GitHub Pages serves it). Returns the public page URL."""
    api = f"https://api.github.com/repos/{repo}/contents/{path}"
    h = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "betmodel",
         "X-GitHub-Api-Version": "2022-11-28"}
    sha = None
    try:
        with urllib.request.urlopen(urllib.request.Request(api, headers=h), timeout=20) as r:
            sha = json.loads(r.read()).get("sha")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise RuntimeError(f"GitHub said {e.code} reading the repo - check the token and repo name") from None
    body = {"message": f"{T.APP_NAME} snapshot {pd.Timestamp.now():%Y-%m-%d %H:%M}",
            "content": base64.b64encode(html.encode("utf-8")).decode()}
    if sha:
        body["sha"] = sha
    req = urllib.request.Request(api, data=json.dumps(body).encode(), headers={**h, "Content-Type": "application/json"},
                                 method="PUT")
    try:
        urllib.request.urlopen(req, timeout=30).read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"GitHub said {e.code} uploading - the token needs 'Contents: Read and write' "
                           "on this repo") from None
    owner, name = repo.split("/", 1)
    return f"https://{owner.lower()}.github.io/{name}/"


def save_and_publish(res: engine.RunResult, min_gap_min: float = 0) -> str:
    """Always saves snapshot/index.html; publishes too when a GitHub token + repo are configured.
    min_gap_min > 0 (automatic updates): skip the upload if the page was published less than that long ago."""
    if min_gap_min and not os.environ.get("BETMODEL_NO_PUBLISH") \
            and db.cache_get("snapshot:published", min_gap_min / 60) is not None:
        # automatic update inside the gap: skip building the page too (keeps the app smooth while it runs)
        return "Snapshot not rebuilt; the phone page uploads again within 15 minutes (it shows live scores itself meanwhile)"
    from . import cloud
    c = slate.user_config()
    # publishing straight from this PC uploads index.html alone, so that page must hold everything itself
    single = (not os.environ.get("BETMODEL_NO_PUBLISH") and not cloud.enabled()
              and bool(c.get("github_token") and c.get("github_repo")))
    path = save(res, lazy=not single)
    if os.environ.get("BETMODEL_NO_PUBLISH"):
        return f"Snapshot saved to {path.parent.name}/{path.name} (publishing is off for this copy)"
    if cloud.enabled():  # the runs on GitHub publish the page; this PC only keeps a local copy
        return f"Snapshot saved to {path.parent.name}/{path.name} (the phone page is published by the runs on GitHub)"
    tok, repo = c.get("github_token"), c.get("github_repo")
    if not (tok and repo):
        return f"Snapshot saved to {path.parent.name}/{path.name} (add a GitHub token with keys.bat to view it from anywhere)"
    if min_gap_min and db.cache_get("snapshot:published", min_gap_min / 60) is not None:
        return "Snapshot saved; the phone page uploads again within 15 minutes (it shows live scores itself meanwhile)"
    try:
        url = publish_github(path.read_text(encoding="utf-8"), tok, repo)
        db.cache_put("snapshot:url", url)
        db.cache_put("snapshot:published", str(pd.Timestamp.now()))
    except Exception as e:
        return f"Snapshot saved locally; publishing failed: {e}"
    try:  # the page checks status.json for a newer build: without it an open page never offers the new one
        publish_github((path.parent / "status.json").read_text(encoding="utf-8"), tok, repo, "status.json")
    except Exception as e:
        return f"Snapshot published: {url} (status file failed: {e}; reload the page to see this run)"
    return f"Snapshot published: {url} (takes about a minute to update)"
