/* Organigramm: Boxen werden aus den Funktionen der Kontakte abgeleitet; manuelle Zuordnung per Drag & Drop,
   Reihenfolge, Zwischentexte und Autosave in Rubrica. Regeln (Auftraggeber, Hauptplaner) in config.js. */
(function () {
  var root = document.getElementById('org');
  var PID = root.getAttribute('data-projekt-id'), PNAME = root.getAttribute('data-projekt-name');
  var BASE = '/export/organigramm/' + PID;
  // Geometrie wird in layout() aus der längsten Zeile berechnet (Firmennamen sollen nicht umbrechen)
  var STAGE_W = 1200, PX = 60, PW = 430, AX = 408, AW = 430, SPINE = AX + 112, OX = 880, OW = 380;
  var FEST = { auftraggeber: 'Auftraggeber/-in', architekt: 'Architekt/-in Gesamtleitung', ausf1: 'Einzelleistungs-\nunternehmer/-in', ausf2: 'General-\nunternehmer/-in' };
  var FESTKEYS = ['auftraggeber', 'architekt', 'ausf1', 'ausf2'];

  var $ = function (s, r) { return (r || document).querySelector(s); };
  var esc = function (s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); };
  var isFest = function (k) { return FESTKEYS.indexOf(k) >= 0; };

  var state = null, contacts = {}, order = [], stageH = 760, contentH = 700;

  /* ---------- Kontakte und Funktionen ---------- */
  function addContacts(list) { list.forEach(function (c) { if (!contacts[c.id]) order.push(c.id); contacts[c.id] = Object.assign(contacts[c.id] || {}, c); }); sortOrder(); }
  function nameOf(c) { return ((c.vorname || '') + ' ' + (c.nachname || '')).trim(); }
  function sortOrder() {
    order.sort(function (a, b) {
      var x = contacts[a], y = contacts[b];
      return (x.firma || '').localeCompare(y.firma || '', 'de') || (x.nachname || '').localeCompare(y.nachname || '', 'de') || (x.vorname || '').localeCompare(y.vorname || '', 'de');
    });
  }
  function slug(t) {
    var s = t.toLowerCase().replace(/ä/g, 'ae').replace(/ö/g, 'oe').replace(/ü/g, 'ue').replace(/ß/g, 'ss').normalize('NFKD').replace(/[̀-ͯ]/g, '').replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');
    return (s || 'x').slice(0, 40);
  }
  function funcName(f) { return (f || '').replace(/^\s*[\d.]+\s*/, '').trim(); }
  function funcNum(f) { var m = /^\s*(\d+(?:\.\d+)?)/.exec(f || ''); return m ? parseFloat(m[1]) : 999; }
  /* Box eines Funktion/Rolle-Paares: feste Boxen nach Regeln, sonst eine Box je Funktion (ohne Nummer) */
  function boxOfPair(p) {
    var f = (p.funktion || '').toLowerCase();
    if (!f.trim()) return null;
    if (ORG.AUFTRAGGEBER.test(f)) return 'auftraggeber';
    if (ORG.HAUPTPLANER.test(f) && !ORG.NICHT_HAUPTPLANER.test(f)) return (ORG.SKIP_ROLLE.test(p.rolle || '') ? null : 'architekt');
    var n = funcName(p.funktion); return n ? slug(n) : null;
  }
  var keyTitle = {};
  function indexTitles() {
    keyTitle = {};
    order.forEach(function (id) { (contacts[id].funktionen || []).forEach(function (p) {
      var k = boxOfPair(p); if (k && !isFest(k) && !keyTitle[k]) keyTitle[k] = { t: funcName(p.funktion), n: funcNum(p.funktion) };
    }); });
  }
  function autoBoxes(c) {
    var hit = [];
    (c.funktionen || []).forEach(function (p) { var k = boxOfPair(p); if (k && hit.indexOf(k) < 0) hit.push(k); });
    // Reiner Firmeneintrag (ohne Person): nur vorbelegen, wenn die Firma sonst niemanden im Ordner hat
    if (!nameOf(c) && order.some(function (o) { return o !== c.id && contacts[o].im_projekt && contacts[o].firma === c.firma && nameOf(contacts[o]); })) return [];
    return hit;
  }
  function boxesOf(id) { var m = state.manuell[id]; return m !== undefined ? m : autoBoxes(contacts[id]); }
  /* Wirksame Zuordnung: Funktion, ueberschrieben durch manuelle Eintraege; Reihenfolge gemaess gespeicherter Anordnung */
  function effective() {
    var z = {};
    order.forEach(function (id) { if (!contacts[id].im_projekt) return; boxesOf(id).forEach(function (k) { (z[k] = z[k] || []).push(id); }); });
    Object.keys(z).forEach(function (k) {
      var saved = (state.reihenfolge[k] || []).filter(function (i) { return z[k].indexOf(i) >= 0; });
      z[k] = saved.concat(z[k].filter(function (i) { return saved.indexOf(i) < 0; }));
    });
    return z;
  }
  var eff = {};
  function list(k) { return eff[k] || []; }
  function titleOf(k) {
    if (k === 'architekt') {
      var t = [];
      list('architekt').forEach(function (id) { (contacts[id].funktionen || []).forEach(function (p) { if (boxOfPair(p) === 'architekt') { var n = funcName(p.funktion); if (n && t.indexOf(n) < 0) t.push(n); } }); });
      return t.length ? t.join(' / ') : FEST.architekt;
    }
    if (FEST[k]) return FEST[k];
    return keyTitle[k] ? keyTitle[k].t : k;
  }
  var titel1 = function (k) { return titleOf(k).replace('\n', ' '); };
  function shownBoxes() {
    return Object.keys(eff).filter(function (k) { return !isFest(k) && eff[k].length && state.ausgeblendet.indexOf(k) < 0; })
      .sort(function (a, b) { var x = keyTitle[a] || { n: 999, t: a }, y = keyTitle[b] || { n: 999, t: b }; return x.n - y.n || x.t.localeCompare(y.t, 'de'); });
  }
  function funkText(c, k) {
    var ps = c.funktionen || [], m = ps.filter(function (p) { return boxOfPair(p) === k; });
    var r = (m.length ? m : ps).map(function (p) { return p.rolle; }).filter(Boolean);
    return r.filter(function (x, i) { return r.indexOf(x) === i; }).join(', ');
  }

  /* ---------- Zuordnung aendern ---------- */
  function setBoxes(id, boxes) { state.manuell[id] = boxes.filter(function (k, i) { return boxes.indexOf(k) === i; }); }
  function currentBoxes(id) { return Object.keys(eff).filter(function (k) { return eff[k].indexOf(id) >= 0; }); }
  function recompute() { eff = effective(); }
  function placeIn(id, to, idx) {
    recompute();
    var l = list(to).filter(function (i) { return i !== id; });
    l.splice(Math.max(0, Math.min(idx === undefined ? l.length : idx, l.length)), 0, id);
    state.reihenfolge[to] = l;
  }
  function addTo(id, k, idx) { setBoxes(id, currentBoxes(id).concat([k])); placeIn(id, k, idx); }
  function removeFrom(id, k) { setBoxes(id, currentBoxes(id).filter(function (x) { return x !== k; })); }

  /* ---------- Speichern ---------- */
  var saveT = null, dirty = false;
  function setStatus(t) { $('#status').textContent = t; }
  function payload() { return JSON.stringify({ v: 2, manuell: state.manuell, reihenfolge: state.reihenfolge, ausgeblendet: state.ausgeblendet, anzeige: state.anzeige, texte: state.texte, weitere: state.weitere }); }
  function save(now) {
    dirty = true; setStatus('Ungespeicherte Änderungen …');
    clearTimeout(saveT);
    saveT = setTimeout(flush, now ? 0 : 500);
  }
  function flush() {
    if (!dirty) return; dirty = false;
    fetch(BASE + '/daten', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: payload(), keepalive: true })
      .then(function (r) { if (!r.ok) throw new Error(r.status); var d = new Date(); setStatus('Gespeichert ' + ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2)); })
      .catch(function () { dirty = true; setStatus('Speichern fehlgeschlagen – bitte Verbindung zu Rubrica prüfen.'); });
  }
  window.addEventListener('pagehide', function () { if (dirty) { clearTimeout(saveT); flush(); } });

  /* ---------- Darstellung ---------- */
  /* Boxinhalt: Funktion (Boxtitel), dann je Firma die Firma und darunter ihre Personen. Nach jeder Zeile
     steht ein Platz fuer einen frei waehlbaren Zwischentext (am Bildschirm als kleines +, nicht im Druck). */
  function slotHTML(k, key) {
    var t = state.texte[k] && state.texte[k][key];
    return '<div class="slot" data-box="' + k + '" data-line="' + key + '">' + (t ? '<div class="ztext">' + t.split('\n').map(function (l) { return /^\s*-{3,}\s*$/.test(l) ? '<hr class="zlinie">' : '<div class="zz">' + (esc(l) || '&#8203;') + '</div>'; }).join('') + '</div>' : '<span class="plus" title="Text einfügen">+</span>') + '</div>';
  }
  function personHTML(id, k) {
    var c = contacts[id]; if (!c) return '';
    var fu = state.anzeige.rolle ? funkText(c, k) : '';
    return '<div class="pp" draggable="true" data-id="' + id + '" data-box="' + k + '"><div class="nm">' + esc(nameOf(c) || c.firma) +
      (fu ? ' <span class="fu">(' + esc(fu) + ')</span>' : '') + '</div></div>' + slotHTML(k, 'p' + id);
  }
  /* Firma je Boxart ein-/ausblendbar: «firma_ag» für den Auftraggeber, «firma» für Architekt und Planer (Auftragnehmer) */
  function firmaAn(k) { return k === 'auftraggeber' ? state.anzeige.firma_ag : state.anzeige.firma; }
  function listHTML(k, mitTitel) {
    var ids = list(k).filter(function (i) { return contacts[i]; }), h = '', i = 0;
    if (mitTitel) h += '<div class="ti">' + esc(titleOf(k)) + '</div>' + slotHTML(k, 't');
    while (i < ids.length) {
      var firma = contacts[ids[i]].firma, j = i, named = false, first = ids[i], run = '';
      while (j < ids.length && contacts[ids[j]].firma === firma) { if (nameOf(contacts[ids[j]])) named = true; run += personHTML(ids[j], k); j++; }
      // Gruppe = Firma (etwas grösser, kräftig) und darunter ihre Personen; Gruppen sind durch eine feine Linie getrennt
      h += '<div class="grp">' + (firmaAn(k) && firma && named ? '<div class="fi">' + esc(firma) + '</div>' + slotHTML(k, 'f' + first) : '') + run + '</div>';
      i = j;
    }
    return h;
  }
  /* Optionale gestrichelte Box «weitere Fachplaner» unter den Planern: listet die üblichen Fachplaner, die im Projekt (noch) fehlen */
  function weitereListe() {
    var titles = boxKeys.map(function (k) { return titleOf(k).toLowerCase(); }).join('|');
    return ORG.WEITERE.filter(function (w) { return !w.re.test(titles); }).map(function (w) { return w.t; });
  }
  function weitereAn() { return state.weitere === null ? boxKeys.length < 4 : !!state.weitere; }
  var stage = $('#stage'), viewport = $('#viewport'), boxKeys = [];
  function build() {
    recompute(); indexTitles();
    boxKeys = shownBoxes();
    stage.querySelectorAll('.box,#ausf,#weitere').forEach(function (n) { n.remove(); });
    ['auftraggeber', 'architekt'].concat(boxKeys).forEach(function (k) {
      var b = document.createElement('div');
      b.className = 'box dz'; b.id = 'b-' + k; b.setAttribute('data-k', k); b.tabIndex = 0; b.setAttribute('role', 'button');
      b.setAttribute('aria-label', titel1(k) + ' bearbeiten');
      b.innerHTML = list(k).some(function (i) { return contacts[i]; }) ? listHTML(k, true) : '<div class="ti ph">' + esc(titleOf(k)) + '</div>';
      stage.appendChild(b);
    });
    var a = document.createElement('div'); a.id = 'ausf';
    var h = '<div class="mm">mögliche Modelle:</div>';
    ['ausf1', 'ausf2'].forEach(function (k) {
      var has = list(k).some(function (i) { return contacts[i]; });
      h += '<div class="model dz" data-k="' + k + '" id="b-' + k + '" tabindex="0" role="button"><div class="lab">' + esc(FEST[k]) + '</div>' + (has ? '<div class="asg">' + listHTML(k, false) + '</div>' : '') + '</div>';
    });
    a.innerHTML = h; stage.appendChild(a);
    var wl = weitereListe();
    if (weitereAn() && wl.length) {
      var w = document.createElement('div'); w.id = 'weitere';
      w.innerHTML = '<div class="wt">weitere Fachplaner:</div>' + wl.map(function (t) { return '<div>' + esc(t) + '</div>'; }).join('');
      stage.appendChild(w);
    }
    $('#showWeitere').checked = weitereAn() && wl.length > 0;
    renderTray(); renderHidden(); layout();
  }
  function renderTray() {
    var used = {}; Object.keys(eff).forEach(function (k) { eff[k].forEach(function (i) { used[i] = 1; }); });
    var rest = order.filter(function (i) { return contacts[i].im_projekt && !used[i]; });
    $('#trayItems').innerHTML = rest.length ? rest.map(function (i) {
      var c = contacts[i];
      return '<span class="tchip" draggable="true" data-id="' + i + '" data-box="tray">' + esc(nameOf(c) || c.firma) + (c.firma && nameOf(c) ? ' <small>' + esc(c.firma) + '</small>' : '') + '</span>';
    }).join(' ') : '<span class="none">Alle Kontakte des Ordners sind zugeordnet.</span>';
  }
  function renderHidden() {
    var sel = $('#addRole'), h = '<option value="">Ausgeblendete Boxen einblenden …</option>', n = 0;
    state.ausgeblendet.forEach(function (k) { if (eff[k] && eff[k].length) { h += '<option value="' + k + '">' + esc(titleOf(k)) + '</option>'; n++; } });
    sel.innerHTML = h; sel.hidden = !n;
  }
  function place(el, x, y, w) { el.style.left = x + 'px'; el.style.top = y + 'px'; el.style.width = w + 'px'; }
  var measureCtx = document.createElement('canvas').getContext('2d');
  function textW(t, font) { measureCtx.font = font; return measureCtx.measureText(t).width; }
  function geometry() {
    var fam = '"Basis Grotesk", Arial, sans-serif', max = 0;
    Object.keys(eff).forEach(function (k) {
      if (isFest(k) && k !== 'auftraggeber' && k !== 'architekt') return;
      max = Math.max(max, textW(titleOf(k), '500 24px ' + fam));
      eff[k].forEach(function (id) {
        var c = contacts[id]; if (!c) return;
        var fu = state.anzeige.rolle ? funkText(c, k) : '';
        max = Math.max(max, firmaAn(k) ? textW(c.firma || '', '500 20px ' + fam) : 0, textW(nameOf(c) + (fu ? ' (' + fu + ')' : ''), '400 18px ' + fam));
      });
    });
    PW = Math.min(620, Math.max(430, Math.ceil((max + 56) / 10) * 10)); AW = PW; PX = 60;
    AX = PX + PW - 82; SPINE = AX + 112; OX = AX + AW + 40; OW = 380; STAGE_W = OX + OW + 30;
    stage.style.width = STAGE_W + 'px';
  }
  function layout() {
    geometry();
    var ag = $('#b-auftraggeber'), ar = $('#b-architekt');
    place(ag, AX, 0, AW); var h1 = ag.offsetHeight;
    var yDot = h1 + 44, archTop = yDot + 56;
    place(ar, AX, archTop, AW); var archBottom = archTop + ar.offsetHeight;
    var y = archBottom + 14, mids = [], firstTop = y, lastBottom = y;
    boxKeys.forEach(function (k) {
      var el = $('#b-' + k); place(el, PX, y, PW);
      var h = el.offsetHeight; mids.push(y + h / 2); lastBottom = y + h; y += h + 16;
    });
    var wb = $('#weitere'), wBottom = lastBottom;
    if (wb) { place(wb, PX, lastBottom + 16, PW); wBottom = lastBottom + 16 + wb.offsetHeight; }
    var ausf = $('#ausf'); place(ausf, OX, firstTop, OW); ausf.style.height = '';
    var hh = Math.max(ausf.offsetHeight, lastBottom - firstTop, 200);
    ausf.style.height = hh + 'px';
    var bottom = Math.max(wBottom, firstTop + hh);
    stageH = bottom + 135; contentH = bottom + 62; stage.style.height = stageH + 'px';
    var aMid = h1 / 2, archMid = archTop + ar.offsetHeight / 2, lastMid = mids.length ? mids[mids.length - 1] : archBottom + 20, ocx = OX + OW / 2;
    var S = '#000', G = '#8c8c8c', s = '';
    s += '<defs><marker id="ah" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="9" markerHeight="9" markerUnits="userSpaceOnUse" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="' + S + '"/></marker>' +
      '<marker id="ahg" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="9" markerHeight="9" markerUnits="userSpaceOnUse" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="' + G + '"/></marker></defs>';
    var st = 'fill="none" stroke="' + S + '" stroke-width="2"', dd = st + ' stroke-dasharray="5 4"';
    if (mids.length) {
      s += '<path d="M' + AX + ',' + aMid + ' H32 V' + lastMid + '" ' + st + '/>';
      mids.forEach(function (m) { s += '<path d="M32,' + m + ' H' + PX + '" ' + st + '/>'; });
      s += '<path d="M' + SPINE + ',' + archBottom + ' V' + lastMid + '" ' + dd + '/>';
      mids.forEach(function (m) { s += '<path d="M' + SPINE + ',' + m + ' H' + (PX + PW + 2) + '" ' + dd + ' marker-end="url(#ah)"/>'; });
    }
    s += '<path d="M' + (AX + 117) + ',' + h1 + ' V' + archTop + '" ' + st + '/>';
    s += '<path d="M' + (AX + 159) + ',' + h1 + ' V' + (archTop - 2) + '" ' + dd + ' marker-end="url(#ah)"/>';
    s += '<path d="M' + (AX + AW) + ',' + archMid + ' H' + ocx + ' V' + (firstTop - 3) + '" fill="none" stroke="' + G + '" stroke-width="2" stroke-dasharray="5 4" marker-end="url(#ahg)"/>';
    s += '<path d="M2,' + yDot + ' H' + (STAGE_W - 10) + '" fill="none" stroke="' + S + '" stroke-width="2.6" stroke-linecap="round" stroke-dasharray="0.1 6.4"/>';
    s += '<text x="' + SPINE + '" y="' + (h1 + 34) + '" text-anchor="end" fill="' + S + '">SIA 1001/1</text>';
    s += '<text x="' + (OX + 40) + '" y="' + (yDot - 18) + '" fill="' + S + '">Auftraggeber/-in</text>';
    s += '<text x="' + (OX + 34) + '" y="' + (yDot + 34) + '" fill="' + S + '">Auftragnehmer/-in</text>';
    s += '<text x="' + (ocx + 12) + '" y="' + (archMid + 28) + '" font-size="18" fill="' + G + '">bei Einzelleistungs-</text>';
    s += '<text x="' + (ocx + 12) + '" y="' + (archMid + 50) + '" font-size="18" fill="' + G + '">unternehmer/-in</text>';
    if (mids.length) s += '<text transform="translate(26,' + (mids[0] + 28) + ') rotate(-90)" text-anchor="middle" fill="' + S + '">alle SIA 1001/1</text>';
    s += '<text x="' + (PX + PW / 2) + '" y="' + (bottom + 44) + '" text-anchor="middle" font-weight="700" fill="' + S + '">Planung</text>';
    s += '<text x="' + ocx + '" y="' + (bottom + 44) + '" text-anchor="middle" font-weight="700" fill="' + G + '">Ausführung</text>';
    var svg = $('#lines'); svg.setAttribute('width', STAGE_W); svg.setAttribute('height', stageH); svg.innerHTML = s;
    var d = new Date(), ds = ('0' + d.getDate()).slice(-2) + '.' + ('0' + (d.getMonth() + 1)).slice(-2) + '.' + d.getFullYear();
    $('#cap').innerHTML = esc(PNAME) + '<br>' + ds;
    $('#prInfo').innerHTML = $('#cap').innerHTML;
    $('#cap').style.top = (bottom + 62) + 'px'; $('#cap').style.left = (OX + OW - 230) + 'px';
    var lg = $('#logo');
    if (root.getAttribute('data-logo')) { if (!lg.getAttribute('src')) lg.src = '/export/logo'; lg.hidden = false; } else lg.hidden = true;
    if (window.requestAnimationFrame) requestAnimationFrame(function () { fit(); });
    fit();
  }
  /* Bildschirm: auf die Breite skaliert. Druck: nur das Organigramm wird so skaliert, dass es auf A4 quer passt
     (Nutzfläche 277 x 190 mm = 1047 x 718 px, abzüglich Platz für den fest platzierten Infoblock unten rechts);
     Logo und Infoblock stehen unskaliert an festen Stellen (siehe .pr-only im CSS). */
  function fit(mode) {
    var s = mode === 'print' ? Math.min(1047 / STAGE_W, (718 - 70) / contentH) : Math.min(1, viewport.clientWidth / STAGE_W);
    stage.style.transform = 'scale(' + s + ')';
    viewport.style.height = ((mode === 'print' ? contentH : stageH) * s) + 'px';
    viewport.style.width = mode === 'print' ? (STAGE_W * s) + 'px' : '';
  }
  /* Dateiname des PDFs = Titel des Dokuments: Projektnummer_Projektname_Organigramm */
  var origTitle = document.title;
  function pdfName() {
    var m = /^\s*(\d[\w.-]*)\s+(.*)$/.exec(PNAME), nr = m ? m[1] : '', nm = m ? m[2] : PNAME;
    var t = (nr ? nr + '_' : '') + nm + '_Organigramm';
    return t.replace(/[^\wäöüÄÖÜß.-]+/g, '_').replace(/_+/g, '_').replace(/^_|_$/g, '');
  }
  function changed() { save(); build(); renderPanel(); }

  /* ---------- Drag & Drop ---------- */
  var drag = null;
  function clearMarks() {
    document.querySelectorAll('.drop-before').forEach(function (n) { n.classList.remove('drop-before'); });
    document.querySelectorAll('.drop-end,.over').forEach(function (n) { n.classList.remove('drop-end', 'over'); });
  }
  function insertIndex(zone, y) {
    var pps = [].slice.call(zone.querySelectorAll('.pp')), idx = pps.length, target = null;
    for (var i = 0; i < pps.length; i++) {
      var r = pps[i].getBoundingClientRect();
      if (y < r.top + r.height / 2) { idx = i; target = pps[i]; break; }
    }
    return { idx: idx, el: target };
  }
  document.addEventListener('dragstart', function (e) {
    var p = e.target.closest && e.target.closest('[data-id][draggable]'); if (!p || !root.contains(p)) return;
    drag = { id: +p.getAttribute('data-id'), from: p.getAttribute('data-box') };
    e.dataTransfer.effectAllowed = 'copyMove'; e.dataTransfer.setData('text/plain', String(drag.id));
    setTimeout(function () { p.classList.add('dragging'); }, 0);
  });
  document.addEventListener('dragend', function () { drag = null; clearMarks(); document.querySelectorAll('.dragging').forEach(function (n) { n.classList.remove('dragging'); }); });
  root.addEventListener('dragover', function (e) {
    if (!drag) return;
    var z = e.target.closest('.dz'); if (!z) return;
    e.preventDefault(); e.dataTransfer.dropEffect = drag.from === 'tray' || e.altKey ? 'copy' : 'move';
    clearMarks();
    if (z.id === 'tray') { z.classList.add('over'); return; }
    var ins = insertIndex(z, e.clientY);
    if (ins.el) ins.el.classList.add('drop-before'); else z.classList.add('drop-end');
    z.classList.add('over');
  });
  root.addEventListener('drop', function (e) {
    if (!drag) return;
    var z = e.target.closest('.dz'); if (!z) return;
    e.preventDefault();
    var to = z.getAttribute('data-k'), id = drag.id, from = drag.from, copy = e.altKey || from === 'tray';
    if (to === 'tray') {
      if (from !== 'tray') removeFrom(id, from);
    } else {
      var idx = insertIndex(z, e.clientY).idx;
      if (from === to) {                                   // Reihenfolge innerhalb der Box
        var old = list(to).indexOf(id);
        if (old >= 0 && old < idx) idx--;
        placeIn(id, to, idx);
      } else {
        var boxes = currentBoxes(id);
        if (!copy && from !== 'tray') boxes = boxes.filter(function (x) { return x !== from; });
        setBoxes(id, boxes);
        addTo(id, to, idx);
        if (state.ausgeblendet.indexOf(to) >= 0) state.ausgeblendet = state.ausgeblendet.filter(function (x) { return x !== to; });
      }
    }
    drag = null; clearMarks(); changed();
  });

  /* ---------- Panel ---------- */
  var cur = null, panel = $('#panel'), searchRes = null, searchT = null, fnOpen = null;
  function openPanel(k, personId) {
    cur = k; fnOpen = personId || null; panel.hidden = false; $('#pTitle').textContent = titel1(k); $('#q').value = ''; searchRes = null;
    $('#pBoxH').hidden = $('#pRemoveBox').hidden = isFest(k);
    renderPanel();
  }
  function closePanel() { panel.hidden = true; cur = null; }
  function assignedTitles(cid) { return currentBoxes(cid).map(titel1); }
  function fnEditorHTML(c) {
    var ps = (c.funktionen && c.funktionen.length) ? c.funktionen : [{ funktion: '', rolle: '' }], h = '<div class="fned" data-id="' + c.id + '">';
    ps.forEach(function (p, i) {
      h += '<div class="fnrow"><input list="fnliste" class="fnf" placeholder="Funktion, z. B. 291 Architekt/in" value="' + esc(p.funktion) + '">' +
        '<input class="fnr" placeholder="Rolle, z. B. Projektleiter/in" value="' + esc(p.rolle) + '">' +
        '<button type="button" data-fnrm="' + i + '" aria-label="Zeile entfernen">×</button></div>';
    });
    h += '<div class="fnact"><button type="button" class="secondary" data-fnadd="1">+ Funktion</button>' +
      (c.projekt_spezifisch ? '<button type="button" class="secondary" data-fnreset="1">Auf Standard zurücksetzen</button>' : '') + '</div>' +
      '<div class="empty">Gilt nur für dieses Projekt; der Kontakt selbst bleibt unverändert.</div></div>';
    return h;
  }
  function fnListe() {
    var seen = {}; order.forEach(function (i) { (contacts[i].funktionen || []).forEach(function (p) { if (p.funktion) seen[p.funktion] = 1; }); });
    return '<datalist id="fnliste">' + Object.keys(seen).sort().map(function (f) { return '<option value="' + esc(f) + '">'; }).join('') + '</datalist>';
  }
  function renderPanel() {
    if (!cur) return;
    var l = list(cur), h = '';
    if (!l.length) h = '<div class="empty">Noch niemand zugeordnet.</div>';
    l.forEach(function (id, i) {
      var c = contacts[id]; if (!c) return;
      var fk = (c.funktionen || []).map(function (p) { return p.funktion + (p.rolle ? ' (' + p.rolle + ')' : ''); }).join(', ');
      h += '<div class="chip"><span>' + esc(nameOf(c) || c.firma) + (nameOf(c) && c.firma ? ' <small>· ' + esc(c.firma) + '</small>' : '') + '</span>' +
        '<button type="button" data-fn="' + id + '" aria-label="Funktion bearbeiten" title="Funktion/Rolle in diesem Projekt">✎</button>' +
        '<button type="button" data-up="' + i + '" aria-label="Nach oben"' + (i ? '' : ' disabled') + '>↑</button>' +
        '<button type="button" data-down="' + i + '" aria-label="Nach unten"' + (i < l.length - 1 ? '' : ' disabled') + '>↓</button>' +
        '<button type="button" data-rm="' + i + '" aria-label="Entfernen">×</button></div>';
      h += '<div class="fninfo">' + (fk ? esc(fk) : 'keine Funktion') + (c.projekt_spezifisch ? ' <b>· nur in diesem Projekt</b>' : '') + '</div>';
      if (fnOpen === id) h += fnEditorHTML(c);
    });
    $('#pAssigned').innerHTML = h + fnListe();
    var q = $('#q').value.trim().toLowerCase(), src;
    if (searchRes) src = searchRes;
    else src = order.map(function (i) { return contacts[i]; }).filter(function (c) { return c.im_projekt; });
    var res = src.filter(function (c) { return !q || searchRes || (nameOf(c) + ' ' + c.firma).toLowerCase().indexOf(q) >= 0; }).map(function (c) {
      var on = l.indexOf(c.id) >= 0, other = assignedTitles(c.id).filter(function (t) { return t !== titel1(cur); });
      var fn = (c.funktionen || []).map(function (p) { return p.funktion; }).filter(Boolean).join(', ');
      return '<button type="button" class="res secondary' + (on ? ' on' : '') + '" data-c="' + c.id + '"><div class="t"><b>' + esc(nameOf(c) || c.firma) + '</b>' + (on ? '<span>✓</span>' : '') + '</div><div class="s">' +
        esc([nameOf(c) ? c.firma : '', fn].filter(Boolean).join(' · ')) + (other.length ? ' · bereits: ' + esc(other.join(', ')) : '') + '</div></button>';
    }).join('');
    $('#pResults').innerHTML = res || '<div class="empty">Keine Treffer im Adressbuch.</div>';
  }
  $('#q').addEventListener('input', function () {
    var q = $('#q').value.trim(); clearTimeout(searchT);
    if (!q) { searchRes = null; renderPanel(); return; }
    searchT = setTimeout(function () {
      fetch(BASE + '/suche?q=' + encodeURIComponent(q)).then(function (r) { return r.json(); }).then(function (d) {
        d.kontakte.forEach(function (c) { c.im_projekt = !!(contacts[c.id] && contacts[c.id].im_projekt); });
        addContacts(d.kontakte); searchRes = d.kontakte.map(function (c) { return contacts[c.id]; }); renderPanel();
      });
    }, 200);
  });
  function readPairs(ed) {
    return [].slice.call(ed.querySelectorAll('.fnrow')).map(function (r) { return { funktion: r.querySelector('.fnf').value.trim(), rolle: r.querySelector('.fnr').value.trim() }; })
      .filter(function (p) { return p.funktion; });
  }
  function saveFn(id, pairs, keepPanel) {
    return fetch(BASE + '/kontakt/' + id + '/funktionen', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ funktionen: pairs }) })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (c) {
        contacts[c.id].funktionen = c.funktionen; contacts[c.id].projekt_spezifisch = c.projekt_spezifisch;
        build();
        if (!keepPanel) renderPanel();
        else { var ed = $('.fned[data-id="' + c.id + '"]'), fi = ed && ed.previousElementSibling; if (fi && fi.classList.contains('fninfo')) fi.innerHTML = c.funktionen.map(function (p) { return esc(p.funktion + (p.rolle ? ' (' + p.rolle + ')' : '')); }).join(', ') + (c.projekt_spezifisch ? ' <b>· nur in diesem Projekt</b>' : ''); }
        setStatus('Funktion gespeichert.');
      })
      .catch(function () { setStatus('Funktion konnte nicht gespeichert werden.'); });
  }
  $('#pAssigned').addEventListener('change', function (e) {
    var ed = e.target.closest('.fned'); if (!ed) return;
    saveFn(+ed.getAttribute('data-id'), readPairs(ed), true);
  });
  $('#pAssigned').addEventListener('click', function (e) {
    var b = e.target.closest('button'); if (!b || b.disabled) return;
    var ed = b.closest('.fned');
    if (b.hasAttribute('data-fn')) { var fid = +b.getAttribute('data-fn'); fnOpen = fnOpen === fid ? null : fid; renderPanel(); return; }
    if (ed) {
      var eid = +ed.getAttribute('data-id'), ps = readPairs(ed);
      if (b.hasAttribute('data-fnadd')) { contacts[eid].funktionen = ps.concat([{ funktion: '', rolle: '' }]); renderPanel(); }
      else if (b.hasAttribute('data-fnrm')) { var rows = [].slice.call(ed.querySelectorAll('.fnrow')); rows.splice(+b.getAttribute('data-fnrm'), 1); saveFn(eid, rows.map(function (r) { return { funktion: r.querySelector('.fnf').value.trim(), rolle: r.querySelector('.fnr').value.trim() }; }).filter(function (p) { return p.funktion; })); }
      else if (b.hasAttribute('data-fnreset')) saveFn(eid, []);
      return;
    }
    var l = list(cur).slice(), i;
    if (b.hasAttribute('data-rm')) removeFrom(l[+b.getAttribute('data-rm')], cur);
    else if (b.hasAttribute('data-up')) { i = +b.getAttribute('data-up'); l.splice(i - 1, 0, l.splice(i, 1)[0]); state.reihenfolge[cur] = l; }
    else if (b.hasAttribute('data-down')) { i = +b.getAttribute('data-down'); l.splice(i + 1, 0, l.splice(i, 1)[0]); state.reihenfolge[cur] = l; }
    changed();
  });
  $('#pResults').addEventListener('click', function (e) {
    var b = e.target.closest('[data-c]'); if (!b) return;
    var id = +b.getAttribute('data-c'), c = contacts[id];
    if (list(cur).indexOf(id) >= 0) { removeFrom(id, cur); changed(); return; }
    var fertig = function () { addTo(id, cur); if (!(c.funktionen || []).length) fnOpen = id; changed(); };
    if (c.im_projekt) { fertig(); return; }
    // Neue Person aus dem Adressbuch: automatisch auch Mitglied dieses Ordners
    fetch(BASE + '/mitglied/' + id, { method: 'POST' }).then(function (r) { if (!r.ok) throw new Error(r.status); c.im_projekt = true; fertig(); setStatus(nameOf(c) + ' wurde dem Ordner «' + PNAME + '» hinzugefügt.'); })
      .catch(function () { setStatus('Kontakt konnte dem Ordner nicht hinzugefügt werden.'); });
  });
  $('#pClose').addEventListener('click', closePanel);
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closePanel(); if ((e.key === 'Enter') && e.target.classList && e.target.classList.contains('dz') && e.target.id !== 'tray') openPanel(e.target.getAttribute('data-k')); });
  function editSlot(slot) {
    var k = slot.getAttribute('data-box'), key = slot.getAttribute('data-line'), cur0 = (state.texte[k] && state.texte[k][key]) || '';
    slot.innerHTML = '<textarea class="zin" rows="1" maxlength="300" placeholder="Text … (Umschalt+Enter = neue Zeile)"></textarea>';
    var inp = slot.firstChild; inp.value = cur0;
    var grow = function () { inp.style.height = 'auto'; inp.style.height = inp.scrollHeight + 'px'; };
    inp.addEventListener('input', grow); inp.focus(); grow();
    var fertig = false;
    function commit(ok) {
      if (fertig) return; fertig = true;
      var v = inp.value.trim();
      if (ok && v !== cur0) { state.texte[k] = state.texte[k] || {}; if (v) state.texte[k][key] = v; else delete state.texte[k][key]; save(); }
      build();
    }
    inp.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); commit(true); }   // Umschalt+Enter fügt eine neue Zeile ein
      else if (e.key === 'Escape') commit(false);
      e.stopPropagation();
    });
    inp.addEventListener('blur', function () { commit(true); });
  }
  /* Person anklicken: das Kontaktformular von Rubrica oeffnet sich als Maske; nach dem Speichern werden die Kontakte neu geladen */
  var kmOverlay = $('#kontakt-modal-overlay'), kmInhalt = $('#kontakt-modal-inhalt');
  window.rubricaModalSchliessen = function () { kmOverlay.classList.remove('sichtbar'); kmInhalt.innerHTML = ''; };
  kmOverlay.addEventListener('click', function (e) { if (e.target === kmOverlay) window.rubricaModalSchliessen(); });
  function openKontakt(id) {
    fetch('/kontakte/' + id + '/bearbeiten-flyover?ordner_id=' + encodeURIComponent(PID))
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
      .then(function (h) { kmInhalt.innerHTML = h; kmOverlay.classList.add('sichtbar'); })
      .catch(function () { setStatus('Kontakt konnte nicht geladen werden.'); });
  }
  kmInhalt.addEventListener('submit', function (e) {
    var f = e.target; e.preventDefault();
    fetch(f.getAttribute('action'), { method: 'POST', body: new URLSearchParams(new FormData(f)) })
      .then(function (r) {
        if (!r.ok || !r.redirected) { setStatus('Nicht gespeichert – Name/Firma und Funktion sind Pflicht.'); return null; }
        return fetch(BASE + '/daten').then(function (r2) { return r2.json(); });
      })
      .then(function (d) { if (!d) return; addContacts(d.kontakte); window.rubricaModalSchliessen(); changed(); setStatus('Kontakt gespeichert.'); })
      .catch(function () { setStatus('Speichern fehlgeschlagen.'); });
  });
  stage.addEventListener('click', function (e) {
    var sl = e.target.closest('.slot');
    if (sl) { e.stopPropagation(); if (!e.target.closest('.zin')) editSlot(sl); return; }
    var b = e.target.closest('[data-k]'); if (!b) return;
    var p = e.target.closest('.pp');
    if (p) { openKontakt(+p.getAttribute('data-id')); return; }
    openPanel(b.getAttribute('data-k'), p ? +p.getAttribute('data-id') : null);
  });
  $('#pRemoveBox').addEventListener('click', function () {
    var k = cur; if (state.ausgeblendet.indexOf(k) < 0) state.ausgeblendet.push(k);
    closePanel(); save(); build();
    setStatus('Box «' + titleOf(k) + '» ausgeblendet. Über «Ausgeblendete Boxen einblenden» wieder anzeigen.');
  });

  /* ---------- Leiste ---------- */
  $('#addRole').addEventListener('change', function (e) {
    var k = e.target.value; if (!k) return;
    state.ausgeblendet = state.ausgeblendet.filter(function (x) { return x !== k; });
    save(); build(); openPanel(k);
  });
  [['showFirmaAG', 'firma_ag'], ['showFirma', 'firma'], ['showRolle', 'rolle']].forEach(function (p) {
    $('#' + p[0]).addEventListener('change', function (e) { state.anzeige[p[1]] = e.target.checked; save(); build(); });
  });
  function syncOpts() { [['showFirmaAG', 'firma_ag'], ['showFirma', 'firma'], ['showRolle', 'rolle']].forEach(function (p) { $('#' + p[0]).checked = !!state.anzeige[p[1]]; }); }
  $('#showWeitere').addEventListener('change', function (e) { state.weitere = e.target.checked; save(); build(); });
  var ra = $('#reassign'), raT;
  ra.addEventListener('click', function () {
    if (ra.getAttribute('data-arm') !== '1') { ra.setAttribute('data-arm', '1'); ra.textContent = 'Manuelle Zuordnung verwerfen?'; raT = setTimeout(function () { ra.removeAttribute('data-arm'); ra.textContent = 'Aus Funktionen neu zuordnen'; }, 4000); return; }
    clearTimeout(raT); ra.removeAttribute('data-arm'); ra.textContent = 'Aus Funktionen neu zuordnen';
    state.manuell = {}; state.reihenfolge = {}; state.ausgeblendet = []; save(); closePanel(); build();
  });
  $('#printBtn').addEventListener('click', function () { window.print(); });
  window.addEventListener('beforeprint', function () { document.title = pdfName(); fit('print'); });
  window.addEventListener('afterprint', function () { document.title = origTitle; fit(); });
  window.addEventListener('resize', function () { fit(); });

  /* ---------- Start ---------- */
  fetch(BASE + '/daten').then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); }).then(function (d) {
    addContacts(d.kontakte);
    var s = d.stand, neu = !s;
    s = s || {};
    // Staende aelterer Versionen (feste Zuordnung je Box) werden verworfen; Anzeige und Texte bleiben
    state = {
      manuell: s.manuell || {}, reihenfolge: s.reihenfolge || {}, ausgeblendet: s.ausgeblendet || [],
      anzeige: Object.assign({ firma: true, firma_ag: true, rolle: true }, s.anzeige), texte: s.texte || {}, weitere: s.weitere === undefined ? null : s.weitere
    };
    syncOpts(); build();
    if (neu) save(true); else setStatus('Änderungen werden automatisch gespeichert.');
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(layout);
  }).catch(function () { setStatus('Daten konnten nicht geladen werden.'); });
})();
