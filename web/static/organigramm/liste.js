/* Listen-Vorschau: das PDF kommt vom Server (echte Seitenumbrüche); hier wird die Reihenfolge je Funktion per
   Drag & Drop geändert, Einträge werden ausgeblendet und Kontakte hinzugefügt. Jede Änderung wird gespeichert
   und die Vorschau neu geladen. */
(function () {
  'use strict';
  var root = document.getElementById('org'), PID = root.getAttribute('data-projekt-id');
  var BASE = '/export/liste/' + PID, ORG = '/export/organigramm/' + PID;
  var state = { reihenfolge: {}, ausgeblendet: [] }, gruppen = [], drag = null;
  var $ = function (s) { return document.querySelector(s); };
  var esc = function (t) { return String(t == null ? '' : t).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); };
  function setStatus(t) { $('#status').textContent = t; }
  function reloadPdf() { $('#vorschau').src = BASE + '/pdf?t=' + Date.now() + '#toolbar=0&navpanes=0&view=FitH'; }
  function nameOf(p) { return ((p.vorname || '') + ' ' + (p.nachname || '')).trim() || p.firma; }

  function render() {
    var h = '';
    gruppen.forEach(function (g, gi) {
      h += '<section class="lg" data-gi="' + gi + '"><h4>' + (esc(g.funktion) || 'Ohne Funktion') + '</h4>';
      g.personen.forEach(function (p) {
        var hid = p.versteckt;
        h += '<div class="lp' + (hid ? ' hid' : '') + '" draggable="true" data-gi="' + gi + '" data-id="' + p.id + '"><span class="grip">⠿</span>' +
          '<div class="nm">' + esc(nameOf(p)) + '<small>' + esc((p.nachname || p.vorname) ? p.firma : '') + (p.rolle ? (p.firma && (p.nachname || p.vorname) ? ' · ' : '') + esc(p.rolle) : '') + '</small></div>' +
          '<button type="button" class="secondary" data-hide="1" title="' + (hid ? 'Wieder einblenden' : 'Aus der Liste ausblenden') + '">' + (hid ? '↺' : '×') + '</button></div>';
      });
      h += '<div class="lend" data-gi="' + gi + '"></div></section>';
    });
    $('#gruppen').innerHTML = h || '<p class="hinweis">Dieser Ordner enthält keine Kontakte.</p>';
  }

  function load(neuLaden) {
    return fetch(BASE + '/daten').then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); }).then(function (d) {
      state = { reihenfolge: d.stand.reihenfolge || {}, ausgeblendet: d.stand.ausgeblendet || [] };
      gruppen = d.gruppen; render(); if (neuLaden) reloadPdf();
    });
  }
  function persist() {
    setStatus('Speichert …');
    return fetch(BASE + '/daten', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(state) })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return load(true); })
      .then(function () { var d = new Date(); setStatus('Gespeichert ' + ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2)); })
      .catch(function () { setStatus('Speichern fehlgeschlagen – bitte Verbindung zu Rubrica prüfen.'); });
  }

  /* ---------- Drag & Drop (nur innerhalb einer Funktion) ---------- */
  var gl = $('#gruppen');
  function clearMarks() { gl.querySelectorAll('.drop-before,.drop-after').forEach(function (n) { n.classList.remove('drop-before', 'drop-after'); }); }
  gl.addEventListener('dragstart', function (e) {
    var r = e.target.closest('.lp'); if (!r) return;
    drag = { id: +r.getAttribute('data-id'), gi: +r.getAttribute('data-gi') };
    r.classList.add('dragging'); e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', String(drag.id));
  });
  gl.addEventListener('dragend', function () { drag = null; clearMarks(); gl.querySelectorAll('.dragging').forEach(function (n) { n.classList.remove('dragging'); }); });
  gl.addEventListener('dragover', function (e) {
    if (!drag) return;
    var t = e.target.closest('.lp,.lend'); if (!t || +t.getAttribute('data-gi') !== drag.gi) return;
    e.preventDefault(); clearMarks();
    if (t.classList.contains('lend')) t.classList.add('drop-before');
    else { var b = t.getBoundingClientRect(); t.classList.add(e.clientY < b.top + b.height / 2 ? 'drop-before' : 'drop-after'); }
  });
  gl.addEventListener('drop', function (e) {
    if (!drag) return;
    var t = e.target.closest('.lp,.lend'); if (!t || +t.getAttribute('data-gi') !== drag.gi) return;
    e.preventDefault();
    var g = gruppen[drag.gi], ids = g.personen.map(function (p) { return p.id; }).filter(function (i) { return i !== drag.id; }), at = ids.length;
    if (t.classList.contains('lp')) {
      var tid = +t.getAttribute('data-id');
      if (tid === drag.id) { clearMarks(); return; }
      at = ids.indexOf(tid) + (t.classList.contains('drop-after') ? 1 : 0);
    }
    ids.splice(at, 0, drag.id);
    state.reihenfolge[g.funktion] = ids; drag = null; clearMarks(); persist();
  });

  /* ---------- Ausblenden / Bearbeiten ---------- */
  gl.addEventListener('click', function (e) {
    var r = e.target.closest('.lp'); if (!r) return;
    var id = +r.getAttribute('data-id'), g = gruppen[+r.getAttribute('data-gi')];
    if (e.target.closest('[data-hide]')) {
      var key = id + '|' + g.funktion, i = state.ausgeblendet.indexOf(key);
      if (i >= 0) state.ausgeblendet.splice(i, 1); else state.ausgeblendet.push(key);
      persist(); return;
    }
    openKontakt(id);
  });

  /* ---------- Kontaktmaske (wie im Organigramm) ---------- */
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
        return load(true);
      })
      .then(function (ok) { if (ok === null) return; window.rubricaModalSchliessen(); setStatus('Kontakt gespeichert.'); })
      .catch(function () { setStatus('Speichern fehlgeschlagen.'); });
  });

  /* ---------- Kontakt hinzufügen ---------- */
  var qT = null;
  $('#q').addEventListener('input', function () {
    clearTimeout(qT); var q = this.value.trim();
    if (!q) { $('#res').innerHTML = ''; return; }
    qT = setTimeout(function () {
      fetch(ORG + '/suche?q=' + encodeURIComponent(q)).then(function (r) { return r.json(); }).then(function (d) {
        var drin = {}; gruppen.forEach(function (g) { g.personen.forEach(function (p) { drin[p.id] = true; }); });
        $('#res').innerHTML = d.kontakte.map(function (c) {
          return '<div class="rs' + (drin[c.id] ? ' schon' : '') + '" data-id="' + c.id + '"><span>' + esc(nameOf(c)) + (c.firma && (c.vorname || c.nachname) ? ' <small>' + esc(c.firma) + '</small>' : '') + '</span><span>' + (drin[c.id] ? 'in der Liste' : '+ hinzufügen') + '</span></div>';
        }).join('') || '<p class="hinweis">Nichts gefunden.</p>';
      });
    }, 250);
  });
  $('#res').addEventListener('click', function (e) {
    var r = e.target.closest('.rs'); if (!r || r.classList.contains('schon')) return;
    fetch(ORG + '/mitglied/' + r.getAttribute('data-id'), { method: 'POST' })
      .then(function (x) { if (!x.ok) throw new Error(x.status); $('#q').value = ''; $('#res').innerHTML = ''; return load(true); })
      .then(function () { setStatus('Kontakt wurde dem Ordner hinzugefügt.'); })
      .catch(function () { setStatus('Hinzufügen fehlgeschlagen.'); });
  });

  load(true).then(function () { setStatus('Änderungen werden automatisch gespeichert.'); }).catch(function () { setStatus('Daten konnten nicht geladen werden.'); });
})();
