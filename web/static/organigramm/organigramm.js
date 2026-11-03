/* Organigramm: Zuordnung per Drag & Drop, Autosave in Rubrica. Konfiguration (Rollen, Regeln) in config.js. */
(function () {
  var root = document.getElementById('org');
  var PID = root.getAttribute('data-projekt-id'), PNAME = root.getAttribute('data-projekt-name');
  var BASE = '/export/organigramm/' + PID;
  var STAGE_W = 1090, CATALOG = ORG.CATALOG, RULES = ORG.RULES;
  var TITLES = { auftraggeber: 'Auftraggeber/-in', architekt: 'Architekt/-in\nGesamtleitung', ausf1: 'Einzelleistungs-\nunternehmer/-in', ausf2: 'General-\nunternehmer/-in' };
  CATALOG.forEach(function (r) { TITLES[r.k] = r.t; });
  var FEST = ['auftraggeber', 'architekt', 'ausf1', 'ausf2'];
  var ALLKEYS = ['auftraggeber', 'architekt'].concat(CATALOG.map(function (r) { return r.k; }), ['ausf1', 'ausf2']);

  var $ = function (s, r) { return (r || document).querySelector(s); };
  var esc = function (s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); };
  var isPlaner = function (k) { return CATALOG.some(function (r) { return r.k === k; }); };
  var titel = function (k) { return TITLES[k].replace('\n', ' '); };

  var state = null, contacts = {}, stageH = 760;

  /* ---------- Kontakte ---------- */
  function addContacts(list) { list.forEach(function (c) { contacts[c.id] = Object.assign(contacts[c.id] || {}, c); }); }
  function nameOf(c) { return ((c.vorname || '') + ' ' + (c.nachname || '')).trim(); }
  function pairBoxes(p) {
    var f = (p.funktion || '').toLowerCase(), hit = [];
    for (var i = 0; i < RULES.length; i++) {
      var r = RULES[i];
      if (!r.re.test(f)) continue;
      if (r.skipRolle && r.skipRolle.test(p.rolle || '')) { if (r.stop) break; continue; }
      r.boxes.forEach(function (k) { if (hit.indexOf(k) < 0) hit.push(k); });
      if (r.stop) break;
    }
    return hit;
  }
  function autoAssign() {
    var z = {}; ALLKEYS.forEach(function (k) { z[k] = []; });
    Object.keys(contacts).map(Number).sort(function (a, b) { return a - b; }).forEach(function (id) {
      var c = contacts[id]; if (!c.im_projekt) return;
      // Reine Firmeneintraege (ohne Person) nur vorbelegen, wenn die Firma sonst niemanden im Ordner hat.
      if (!nameOf(c) && Object.keys(contacts).some(function (o) { return o != id && contacts[o].im_projekt && contacts[o].firma === c.firma && nameOf(contacts[o]); })) return;
      (c.funktionen || []).forEach(function (p) { pairBoxes(p).forEach(function (k) { if (z[k].indexOf(id) < 0) z[k].push(id); }); });
    });
    return z;
  }
  function computeBoxes(z, keep) {
    return CATALOG.filter(function (r) { return r.base || z[r.k].length || (keep && keep.indexOf(r.k) >= 0); }).map(function (r) { return r.k; });
  }
  function funkText(c, k) {
    var ps = c.funktionen || [], m = ps.filter(function (p) { return pairBoxes(p).indexOf(k) >= 0; });
    var r = (m.length ? m : ps).map(function (p) { return p.rolle; }).filter(Boolean);
    return r.filter(function (x, i) { return r.indexOf(x) === i; }).join(', ');
  }

  /* ---------- Speichern ---------- */
  var saveT = null, dirty = false;
  function setStatus(t) { $('#status').textContent = t; }
  function payload() { return JSON.stringify({ v: 1, zuordnung: state.zuordnung, boxen: state.boxen, anzeige: state.anzeige, texte: state.texte }); }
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
  /* Boxinhalt: Funktion (Boxtitel), dann je Firma ihre Personen und darunter einmal die Firma. Nach jeder Zeile
     steht ein Platz fuer einen frei wählbaren Zwischentext (auf dem Bildschirm als kleines + sichtbar). */
  function slotHTML(k, key) {
    var t = state.texte[k] && state.texte[k][key];
    return '<div class="slot" data-box="' + k + '" data-line="' + key + '">' + (t ? '<div class="ztext">' + esc(t) + '</div>' : '<span class="plus" title="Text einfügen">+</span>') + '</div>';
  }
  function personHTML(id, k) {
    var c = contacts[id]; if (!c) return '';
    var n = nameOf(c), fu = state.anzeige.funktion ? funkText(c, k) : '';
    return '<div class="pp" draggable="true" data-id="' + id + '" data-box="' + k + '"><div class="nm">' + esc(n || c.firma) + '</div>' +
      (fu ? '<div class="fu">' + esc(fu) + '</div>' : '') + '</div>' + slotHTML(k, 'p' + id);
  }
  function listHTML(k, mitTitel) {
    var ids = state.zuordnung[k].filter(function (i) { return contacts[i]; }), h = '', i = 0;
    if (mitTitel) h += '<div class="ti">' + esc(titel(k)) + '</div>' + slotHTML(k, 't');
    while (i < ids.length) {
      var firma = contacts[ids[i]].firma, j = i, named = false, first = ids[i];
      var runHTML = '';
      while (j < ids.length && contacts[ids[j]].firma === firma) { if (nameOf(contacts[ids[j]])) named = true; runHTML += personHTML(ids[j], k); j++; }
      h += runHTML;
      // Firma einmal pro Gruppe aufeinanderfolgender Personen derselben Firma, unter den Namen
      if (state.anzeige.firma && firma && named) h += '<div class="fi">' + esc(firma) + '</div>' + slotHTML(k, 'f' + first);
      i = j;
    }
    return h;
  }
  var stage = $('#stage'), viewport = $('#viewport');
  function build() {
    stage.querySelectorAll('.box,#ausf').forEach(function (n) { n.remove(); });
    ['auftraggeber', 'architekt'].concat(state.boxen).forEach(function (k) {
      var b = document.createElement('div');
      b.className = 'box dz'; b.id = 'b-' + k; b.setAttribute('data-k', k); b.tabIndex = 0; b.setAttribute('role', 'button');
      b.setAttribute('aria-label', titel(k) + ' bearbeiten');
      var has = state.zuordnung[k].some(function (i) { return contacts[i]; });
      b.innerHTML = has ? listHTML(k, true) : '<span class="ph">' + esc(TITLES[k]) + '</span>';
      stage.appendChild(b);
    });
    var a = document.createElement('div'); a.id = 'ausf';
    var h = '<div class="mm">mögliche Modelle:</div>';
    ['ausf1', 'ausf2'].forEach(function (k) {
      var has = state.zuordnung[k].some(function (i) { return contacts[i]; });
      h += '<div class="model dz" data-k="' + k + '" id="b-' + k + '" tabindex="0" role="button"><div class="lab">' + esc(TITLES[k]) + '</div>' + (has ? '<div class="asg">' + listHTML(k, false) + '</div>' : '') + '</div>';
    });
    a.innerHTML = h; stage.appendChild(a);
    renderTray(); renderAddRole(); layout();
  }
  function renderTray() {
    var used = {}; ALLKEYS.forEach(function (k) { state.zuordnung[k].forEach(function (i) { used[i] = 1; }); });
    var rest = Object.keys(contacts).map(Number).filter(function (i) { return contacts[i].im_projekt && !used[i]; })
      .sort(function (a, b) { return nameOf(contacts[a]).localeCompare(nameOf(contacts[b]), 'de'); });
    $('#trayItems').innerHTML = rest.length ? rest.map(function (i) {
      var c = contacts[i];
      return '<span class="tchip" draggable="true" data-id="' + i + '" data-box="tray">' + esc(nameOf(c) || c.firma) + (c.firma && nameOf(c) ? ' <small>' + esc(c.firma) + '</small>' : '') + '</span>';
    }).join(' ') : '<span class="none">Alle Kontakte des Ordners sind zugeordnet.</span>';
  }
  function renderAddRole() {
    var sel = $('#addRole'), h = '<option value="">Rolle hinzufügen …</option>', n = 0;
    CATALOG.forEach(function (r) { if (state.boxen.indexOf(r.k) < 0) { h += '<option value="' + r.k + '">' + esc(r.t) + '</option>'; n++; } });
    sel.innerHTML = h; sel.hidden = !n;
  }
  function place(el, x, y, w) { el.style.left = x + 'px'; el.style.top = y + 'px'; el.style.width = w + 'px'; }
  function layout() {
    var ag = $('#b-auftraggeber'), ar = $('#b-architekt');
    place(ag, 268, 0, 272); var h1 = ag.offsetHeight;
    var yDot = h1 + 44, archTop = yDot + 56;
    place(ar, 268, archTop, 272); var archBottom = archTop + ar.offsetHeight;
    var y = archBottom + 14, mids = [], firstTop = y, lastBottom = y;
    state.boxen.forEach(function (k) {
      var el = $('#b-' + k); place(el, 75, y, 271);
      var h = el.offsetHeight; mids.push(y + h / 2); lastBottom = y + h; y += h + 16;
    });
    var ausf = $('#ausf'); place(ausf, 466, firstTop, 272); ausf.style.height = '';
    var hh = Math.max(ausf.offsetHeight, lastBottom - firstTop);
    ausf.style.height = hh + 'px';
    var bottom = Math.max(lastBottom, firstTop + hh);
    stageH = bottom + 80; stage.style.height = stageH + 'px';
    var aMid = h1 / 2, archMid = archTop + ar.offsetHeight / 2, lastMid = mids[mids.length - 1];
    var S = '#000', G = '#8c8c8c', s = '';
    s += '<defs><marker id="ah" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="9" markerHeight="9" markerUnits="userSpaceOnUse" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="' + S + '"/></marker>' +
      '<marker id="ahg" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="9" markerHeight="9" markerUnits="userSpaceOnUse" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="' + G + '"/></marker></defs>';
    var st = 'fill="none" stroke="' + S + '" stroke-width="2"', dd = st + ' stroke-dasharray="5 4"';
    s += '<path d="M268,' + aMid + ' H32 V' + lastMid + '" ' + st + '/>';
    mids.forEach(function (m) { s += '<path d="M32,' + m + ' H75" ' + st + '/>'; });
    s += '<path d="M385,' + h1 + ' V' + archTop + '" ' + st + '/>';
    s += '<path d="M427,' + h1 + ' V' + (archTop - 2) + '" ' + dd + ' marker-end="url(#ah)"/>';
    s += '<path d="M380,' + archBottom + ' V' + lastMid + '" ' + dd + '/>';
    mids.forEach(function (m) { s += '<path d="M380,' + m + ' H348" ' + dd + ' marker-end="url(#ah)"/>'; });
    s += '<path d="M540,' + archMid + ' H603 V' + (firstTop - 3) + '" fill="none" stroke="' + G + '" stroke-width="2" stroke-dasharray="5 4" marker-end="url(#ahg)"/>';
    s += '<path d="M2,' + yDot + ' H1080" fill="none" stroke="' + S + '" stroke-width="2.6" stroke-linecap="round" stroke-dasharray="0.1 6.4"/>';
    s += '<text x="380" y="' + (h1 + 34) + '" text-anchor="end" fill="' + S + '">SIA 1001/1</text>';
    s += '<text x="812" y="' + (yDot - 18) + '" fill="' + S + '">Auftraggeber/-in</text>';
    s += '<text x="806" y="' + (yDot + 34) + '" fill="' + S + '">Auftragnehmer/-in</text>';
    s += '<text x="618" y="' + (archMid + 26) + '" fill="' + G + '">bei Einzelleistungsunternehmer/-in</text>';
    s += '<text transform="translate(26,' + (mids[0] + 28) + ') rotate(-90)" text-anchor="middle" fill="' + S + '">alle SIA 1001/1</text>';
    s += '<text x="210" y="' + (bottom + 44) + '" text-anchor="middle" font-weight="700" fill="' + S + '">Planung</text>';
    s += '<text x="602" y="' + (bottom + 44) + '" text-anchor="middle" font-weight="700" fill="' + G + '">Ausführung</text>';
    var svg = $('#lines'); svg.setAttribute('width', STAGE_W); svg.setAttribute('height', stageH); svg.innerHTML = s;
    var d = new Date(), ds = ('0' + d.getDate()).slice(-2) + '.' + ('0' + (d.getMonth() + 1)).slice(-2) + '.' + d.getFullYear();
    $('#cap').innerHTML = 'Organigramm<br>' + esc(PNAME) + '<br>Stand ' + ds;
    $('#cap').style.top = (stageH - 78) + 'px';
    var lg = $('#logo');
    if (window.requestAnimationFrame) requestAnimationFrame(function () { fit(); });
    if (root.getAttribute('data-logo')) { if (!lg.getAttribute('src')) lg.src = '/export/logo'; lg.hidden = false; } else lg.hidden = true;
    fit();
  }
  function fit(mode) {
    var s = mode === 'print' ? Math.min(1040 / STAGE_W, 690 / stageH) : Math.min(1, viewport.clientWidth / STAGE_W);
    stage.style.transform = 'scale(' + s + ')';
    viewport.style.height = (stageH * s) + 'px';
    viewport.style.width = mode === 'print' ? (STAGE_W * s) + 'px' : '';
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
      if (from !== 'tray') { state.zuordnung[from] = state.zuordnung[from].filter(function (i) { return i !== id; }); }
    } else {
      var idx = insertIndex(z, e.clientY).idx;
      var list = state.zuordnung[to], old = list.indexOf(id);
      if (from === to && old >= 0) { list.splice(old, 1); if (old < idx) idx--; }
      else if (old >= 0) { list.splice(old, 1); if (old < idx) idx--; }
      if (!copy && from !== to && from !== 'tray') state.zuordnung[from] = state.zuordnung[from].filter(function (i) { return i !== id; });
      list.splice(Math.max(0, idx), 0, id);
      if (isPlaner(to) && state.boxen.indexOf(to) < 0) state.boxen = computeBoxes(state.zuordnung, state.boxen);
    }
    drag = null; clearMarks(); changed();
  });

  /* ---------- Panel ---------- */
  var cur = null, panel = $('#panel'), searchRes = null, searchT = null, fnOpen = null;
  function openPanel(k, personId) {
    cur = k; fnOpen = personId || null; panel.hidden = false; $('#pTitle').textContent = titel(k); $('#q').value = ''; searchRes = null;
    $('#pBoxH').hidden = $('#pRemoveBox').hidden = !isPlaner(k) || FEST.indexOf(k) >= 0;
    renderPanel();
  }
  function closePanel() { panel.hidden = true; cur = null; }
  function renderPanel() {
    if (!cur) return;
    var list = state.zuordnung[cur], h = '';
    if (!list.length) h = '<div class="empty">Noch niemand zugeordnet.</div>';
    list.forEach(function (id, i) {
      var c = contacts[id]; if (!c) return;
      var fk = (c.funktionen || []).map(function (p) { return p.funktion + (p.rolle ? ' (' + p.rolle + ')' : ''); }).join(', ');
      h += '<div class="chip"><span>' + esc(nameOf(c) || c.firma) + (nameOf(c) && c.firma ? ' <small>· ' + esc(c.firma) + '</small>' : '') + '</span>' +
        '<button type="button" data-fn="' + id + '" aria-label="Funktion bearbeiten" title="Funktion/Rolle in diesem Projekt">✎</button>' +
        '<button type="button" data-up="' + i + '" aria-label="Nach oben"' + (i ? '' : ' disabled') + '>↑</button>' +
        '<button type="button" data-down="' + i + '" aria-label="Nach unten"' + (i < list.length - 1 ? '' : ' disabled') + '>↓</button>' +
        '<button type="button" data-rm="' + i + '" aria-label="Entfernen">×</button></div>';
      h += '<div class="fninfo">' + (fk ? esc(fk) : 'keine Funktion') + (c.projekt_spezifisch ? ' <b>· nur in diesem Projekt</b>' : '') + '</div>';
      if (fnOpen === id) h += fnEditorHTML(c);
    });
    $('#pAssigned').innerHTML = h + fnListe();
    var q = $('#q').value.trim().toLowerCase(), src;
    if (searchRes) src = searchRes;
    else src = Object.keys(contacts).map(function (i) { return contacts[i]; }).filter(function (c) { return c.im_projekt; });
    var res = src.filter(function (c) { return !q || searchRes || (nameOf(c) + ' ' + c.firma).toLowerCase().indexOf(q) >= 0; }).map(function (c) {
      var on = list.indexOf(c.id) >= 0;
      var fn = (c.funktionen || []).map(function (p) { return p.funktion; }).filter(Boolean).join(', ');
      return '<button type="button" class="res secondary' + (on ? ' on' : '') + '" data-c="' + c.id + '"><div class="t"><b>' + esc(nameOf(c) || c.firma) + '</b>' + (on ? '<span>✓</span>' : '') + '</div><div class="s">' +
        esc([nameOf(c) ? c.firma : '', fn].filter(Boolean).join(' · ')) + '</div></button>';
    }).join('');
    $('#pResults').innerHTML = res || '<div class="empty">Keine Treffer im Adressbuch.</div>';
  }
  $('#q').addEventListener('input', function () {
    var q = $('#q').value.trim(); clearTimeout(searchT);
    if (!q) { searchRes = null; renderPanel(); return; }
    searchT = setTimeout(function () {
      fetch(BASE + '/suche?q=' + encodeURIComponent(q)).then(function (r) { return r.json(); }).then(function (d) {
        d.kontakte.forEach(function (c) { c.im_projekt = !!(contacts[c.id] && contacts[c.id].im_projekt); });
        addContacts(d.kontakte); searchRes = d.kontakte; renderPanel();
      });
    }, 200);
  });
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
    var seen = {}; Object.keys(contacts).forEach(function (i) { (contacts[i].funktionen || []).forEach(function (p) { if (p.funktion) seen[p.funktion] = 1; }); });
    return '<datalist id="fnliste">' + Object.keys(seen).sort().map(function (f) { return '<option value="' + esc(f) + '">'; }).join('') + '</datalist>';
  }
  function readPairs(ed) {
    return [].slice.call(ed.querySelectorAll('.fnrow')).map(function (r) { return { funktion: r.querySelector('.fnf').value.trim(), rolle: r.querySelector('.fnr').value.trim() }; })
      .filter(function (p) { return p.funktion; });
  }
  function saveFn(id, pairs, keepPanel) {
    return fetch(BASE + '/kontakt/' + id + '/funktionen', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ funktionen: pairs }) })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (c) { c.im_projekt = !!(contacts[c.id] && contacts[c.id].im_projekt); addContacts([c]); contacts[c.id].funktionen = c.funktionen; contacts[c.id].projekt_spezifisch = c.projekt_spezifisch; build(); if (!keepPanel) renderPanel(); else { var ed = $('.fned[data-id="' + c.id + '"]'), fi = ed && ed.previousElementSibling; if (fi && fi.classList.contains('fninfo')) fi.innerHTML = c.funktionen.map(function (p) { return esc(p.funktion + (p.rolle ? ' (' + p.rolle + ')' : '')); }).join(', ') + (c.projekt_spezifisch ? ' <b>· nur in diesem Projekt</b>' : ''); } setStatus('Funktion gespeichert.'); })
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
    var l = state.zuordnung[cur], i;
    if (b.hasAttribute('data-rm')) l.splice(+b.getAttribute('data-rm'), 1);
    else if (b.hasAttribute('data-up')) { i = +b.getAttribute('data-up'); l.splice(i - 1, 0, l.splice(i, 1)[0]); }
    else if (b.hasAttribute('data-down')) { i = +b.getAttribute('data-down'); l.splice(i + 1, 0, l.splice(i, 1)[0]); }
    changed();
  });
  $('#pResults').addEventListener('click', function (e) {
    var b = e.target.closest('[data-c]'); if (!b) return;
    var id = +b.getAttribute('data-c'), l = state.zuordnung[cur], i = l.indexOf(id);
    if (i >= 0) { l.splice(i, 1); changed(); return; }
    var c = contacts[id], fertig = function () { l.push(id); if (!(c.funktionen || []).length) fnOpen = id; changed(); };
    if (c.im_projekt) { fertig(); return; }
    // Neue Person aus dem Adressbuch: automatisch auch Mitglied dieses Ordners
    fetch(BASE + '/mitglied/' + id, { method: 'POST' }).then(function (r) { if (!r.ok) throw new Error(r.status); c.im_projekt = true; fertig(); setStatus(nameOf(c) + ' wurde dem Ordner «' + PNAME + '» hinzugefügt.'); })
      .catch(function () { setStatus('Kontakt konnte dem Ordner nicht hinzugefügt werden.'); });
  });
  $('#pClose').addEventListener('click', closePanel);
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closePanel(); if ((e.key === 'Enter') && e.target.classList && e.target.classList.contains('dz') && e.target.id !== 'tray') openPanel(e.target.getAttribute('data-k')); });
  function editSlot(slot) {
    var k = slot.getAttribute('data-box'), key = slot.getAttribute('data-line'), cur0 = (state.texte[k] && state.texte[k][key]) || '';
    slot.innerHTML = '<input class="zin" type="text" maxlength="300" placeholder="Text …">';
    var inp = slot.firstChild; inp.value = cur0; inp.focus();
    var fertig = false;
    function commit(ok) {
      if (fertig) return; fertig = true;
      var v = inp.value.trim();
      if (ok && v !== cur0) { state.texte[k] = state.texte[k] || {}; if (v) state.texte[k][key] = v; else delete state.texte[k][key]; save(); }
      build();
    }
    inp.addEventListener('keydown', function (e) { if (e.key === 'Enter') commit(true); else if (e.key === 'Escape') commit(false); e.stopPropagation(); });
    inp.addEventListener('blur', function () { commit(true); });
  }
  stage.addEventListener('click', function (e) {
    var sl = e.target.closest('.slot');
    if (sl) { e.stopPropagation(); if (!e.target.closest('.zin')) editSlot(sl); return; }
    var b = e.target.closest('[data-k]'); if (!b) return;
    var p = e.target.closest('.pp');
    openPanel(b.getAttribute('data-k'), p ? +p.getAttribute('data-id') : null);
  });
  $('#pRemoveBox').addEventListener('click', function () {
    var k = cur; state.zuordnung[k] = []; state.boxen = state.boxen.filter(function (x) { return x !== k; });
    closePanel(); save(); build();
  });

  /* ---------- Leiste ---------- */
  $('#addRole').addEventListener('change', function (e) {
    var k = e.target.value; if (!k) return;
    state.boxen = CATALOG.filter(function (r) { return state.boxen.indexOf(r.k) >= 0 || r.k === k; }).map(function (r) { return r.k; });
    save(); build(); openPanel(k);
  });
  [['showFirma', 'firma'], ['showFunktion', 'funktion']].forEach(function (p) {
    $('#' + p[0]).addEventListener('change', function (e) { state.anzeige[p[1]] = e.target.checked; save(); build(); });
  });
  function syncOpts() { [['showFirma', 'firma'], ['showFunktion', 'funktion']].forEach(function (p) { $('#' + p[0]).checked = !!state.anzeige[p[1]]; }); }
  var ra = $('#reassign'), raT;
  ra.addEventListener('click', function () {
    if (ra.getAttribute('data-arm') !== '1') { ra.setAttribute('data-arm', '1'); ra.textContent = 'Alle Zuordnungen ersetzen?'; raT = setTimeout(function () { ra.removeAttribute('data-arm'); ra.textContent = 'Aus Funktionen neu zuordnen'; }, 4000); return; }
    clearTimeout(raT); ra.removeAttribute('data-arm'); ra.textContent = 'Aus Funktionen neu zuordnen';
    state.zuordnung = autoAssign(); state.boxen = computeBoxes(state.zuordnung, []); save(); build(); renderPanel(); closePanel();
  });
  $('#printBtn').addEventListener('click', function () { window.print(); });
  window.addEventListener('beforeprint', function () { fit('print'); });
  window.addEventListener('afterprint', function () { fit(); });
  window.addEventListener('resize', function () { fit(); });

  /* ---------- Start ---------- */
  fetch(BASE + '/daten').then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); }).then(function (d) {
    addContacts(d.kontakte);
    var s = d.stand, neu = !s;
    if (neu) { var z = autoAssign(); s = { zuordnung: z, boxen: computeBoxes(z), anzeige: { role: false, firma: true, funktion: false }, texte: {} }; }
    ALLKEYS.forEach(function (k) { if (!s.zuordnung[k]) s.zuordnung[k] = []; s.zuordnung[k] = s.zuordnung[k].filter(function (i) { return contacts[i]; }); });
    s.anzeige = Object.assign({ role: false, firma: true, funktion: false }, s.anzeige);
    s.texte = s.texte || {};
    state = s; syncOpts(); build();
    if (neu) save(true); else setStatus('Änderungen werden automatisch gespeichert.');
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(layout);
  }).catch(function () { setStatus('Daten konnten nicht geladen werden.'); });
})();
