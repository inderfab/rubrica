"""Organigramm je Ordner (Export-Seite -> Button «Organigramm»): Seite zum Gestalten und als PDF
Drucken, plus kleine JSON-Schnittstelle fuer Daten, Autosave und Kontaktsuche. Es werden nur
Kontakte aus dem Adressbuch verwendet - der gespeicherte Stand referenziert Kontakt-IDs."""
from __future__ import annotations

import re
from typing import Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse

from config import settings
from db import queries
from db.connection import get_connection
from sync import radicale
from web.shared import templates

router = APIRouter()

_SCHLUESSEL = re.compile(r"^[a-z0-9_]{1,40}$")
_ZEILE = re.compile(r"^[tfp][0-9]{0,12}$")
_ANZEIGE = ("firma", "firma_ag", "rolle")
MAX_BYTES = 200_000


def _projekt(conn, projekt_id: int) -> Optional[dict]:
    row = conn.execute("SELECT id, name FROM projekte WHERE id = ?", (projekt_id,)).fetchone()
    return dict(row) if row else None


def _schluessel_liste(werte: object) -> Optional[list]:
    if not isinstance(werte, list):
        return None
    if not all(isinstance(w, str) and _SCHLUESSEL.match(w) for w in werte):
        return None
    return list(dict.fromkeys(werte))


def _bereinige(daten: object) -> Optional[dict]:
    """Prueft/normalisiert den vom Browser gesendeten Stand; None bei ungueltiger Form.
    Stand (v2): manuelle Zuordnung je Kontakt (ueberschreibt die Ableitung aus der Funktion), Reihenfolge je
    Box, ausgeblendete Boxen, Anzeige-Optionen und Zwischentexte. Kontakte nur ueber ihre ID."""
    if not isinstance(daten, dict):
        return None
    manuell, reihenfolge = daten.get("manuell", {}), daten.get("reihenfolge", {})
    anzeige, texte = daten.get("anzeige"), daten.get("texte", {})
    if not all(isinstance(x, dict) for x in (manuell, reihenfolge, anzeige, texte)):
        return None
    sauber_m = {}
    for kid, boxen in manuell.items():
        liste = _schluessel_liste(boxen)
        if not isinstance(kid, str) or not kid.isdigit() or len(kid) > 12 or liste is None:
            return None
        sauber_m[kid] = liste
    sauber_r = {}
    for box, ids in reihenfolge.items():
        if not isinstance(box, str) or not _SCHLUESSEL.match(box) or not isinstance(ids, list):
            return None
        if any(isinstance(i, bool) or not isinstance(i, int) for i in ids):
            return None
        sauber_r[box] = list(dict.fromkeys(ids))
    ausgeblendet = _schluessel_liste(daten.get("ausgeblendet", []))
    if ausgeblendet is None:
        return None
    sauber_a = {k: bool(anzeige.get(k)) for k in _ANZEIGE}
    # Zwischentexte: {box: {zeilen-schluessel: text}}, Schluessel «t» (Titel), «f<id>» (Firma), «p<id>» (Person)
    sauber_t = {}
    for box, zeilen in texte.items():
        if not isinstance(box, str) or not _SCHLUESSEL.match(box) or not isinstance(zeilen, dict):
            return None
        for key, text in zeilen.items():
            if not isinstance(key, str) or not _ZEILE.match(key) or not isinstance(text, str):
                return None
            if text.strip():
                sauber_t.setdefault(box, {})[key] = text.strip()[:300]
    weitere = daten.get("weitere")
    if weitere is not None and not isinstance(weitere, bool):
        return None
    return {"v": 2, "manuell": sauber_m, "reihenfolge": sauber_r, "ausgeblendet": ausgeblendet,
            "anzeige": sauber_a, "texte": sauber_t, "weitere": weitere}


@router.get("/export/organigramm/{projekt_id}")
def organigramm_seite(request: Request, projekt_id: int):
    conn = get_connection()
    try:
        projekt = _projekt(conn, projekt_id)
    finally:
        conn.close()
    if projekt is None:
        return RedirectResponse(url="/export", status_code=303)
    return templates.TemplateResponse("organigramm.html", {
        "request": request, "projekt": projekt,
        # Logo aus den Export-Einstellungen (Seite /export), erscheint oben rechts im Organigramm
        "logo_vorhanden": settings.logo_pfad() is not None,
    })


@router.get("/export/organigramm/{projekt_id}/daten")
def organigramm_daten(projekt_id: int):
    conn = get_connection()
    try:
        projekt = _projekt(conn, projekt_id)
        if projekt is None:
            return JSONResponse({"fehler": "Ordner nicht gefunden"}, status_code=404)
        stand = queries.get_organigramm(conn, projekt_id)
        kontakte = queries.organigramm_projekt_kontakte(conn, projekt_id)
        bekannt = {k["id"] for k in kontakte}
    finally:
        conn.close()
    for k in kontakte:
        k["im_projekt"] = k["id"] in bekannt
    return {"projekt": projekt, "stand": stand, "kontakte": kontakte}


@router.put("/export/organigramm/{projekt_id}/daten")
async def organigramm_speichern(request: Request, projekt_id: int):
    body = await request.body()
    if len(body) > MAX_BYTES:
        return JSONResponse({"fehler": "Zu gross"}, status_code=413)
    try:
        import json
        daten = _bereinige(json.loads(body))
    except ValueError:
        daten = None
    if daten is None:
        return JSONResponse({"fehler": "Ungueltige Daten"}, status_code=400)
    conn = get_connection()
    try:
        if _projekt(conn, projekt_id) is None:
            return JSONResponse({"fehler": "Ordner nicht gefunden"}, status_code=404)
        queries.save_organigramm(conn, projekt_id, daten)
    finally:
        conn.close()
    return {"ok": True}


@router.get("/export/organigramm/{projekt_id}/suche")
def organigramm_suche(projekt_id: int, q: str = ""):
    conn = get_connection()
    try:
        if _projekt(conn, projekt_id) is None:
            return JSONResponse({"fehler": "Ordner nicht gefunden"}, status_code=404)
        return {"kontakte": queries.organigramm_suche(conn, q.strip(), projekt_id)}
    finally:
        conn.close()


def _paare(daten: object) -> Optional[list]:
    if not isinstance(daten, dict) or not isinstance(daten.get("funktionen", []), list):
        return None
    paare = []
    for f in daten.get("funktionen", []):
        if not isinstance(f, dict) or not isinstance(f.get("funktion", ""), str) or not isinstance(f.get("rolle", ""), str):
            return None
        paare.append({"funktion": f.get("funktion", "")[:120], "rolle": f.get("rolle", "")[:120]})
    return paare[:10]


@router.put("/export/organigramm/{projekt_id}/kontakt/{kontakt_id}/funktionen")
async def organigramm_funktionen_setzen(request: Request, projekt_id: int, kontakt_id: int):
    """Funktion/Rolle eines Kontakts nur fuer dieses Projekt setzen (leere Liste = zurueck zur Voreinstellung)."""
    try:
        paare = _paare(await request.json())
    except ValueError:
        paare = None
    if paare is None:
        return JSONResponse({"fehler": "Ungueltige Daten"}, status_code=400)
    conn = get_connection()
    try:
        if _projekt(conn, projekt_id) is None:
            return JSONResponse({"fehler": "Ordner nicht gefunden"}, status_code=404)
        kontakt = queries.set_projekt_funktionen(conn, kontakt_id, projekt_id, paare)
    finally:
        conn.close()
    if kontakt is None:
        return JSONResponse({"fehler": "Kontakt nicht gefunden"}, status_code=404)
    return kontakt


@router.post("/export/organigramm/{projekt_id}/mitglied/{kontakt_id}")
def organigramm_mitglied_hinzufuegen(projekt_id: int, kontakt_id: int):
    """Ein ueber das Organigramm hinzugefuegter Adressbuch-Kontakt wird automatisch auch Mitglied
    des Ordners (inkl. Abgleich der Ordner-Gruppe mit Kontakte.app, wie beim Bearbeiten eines Kontakts)."""
    conn = get_connection()
    try:
        if _projekt(conn, projekt_id) is None:
            return JSONResponse({"fehler": "Ordner nicht gefunden"}, status_code=404)
        if conn.execute("SELECT 1 FROM kontakte WHERE id = ?", (kontakt_id,)).fetchone() is None:
            return JSONResponse({"fehler": "Kontakt nicht gefunden"}, status_code=404)
        with conn:
            conn.execute("INSERT OR IGNORE INTO kontakte_projekte (kontakt_id, projekt_id) VALUES (?, ?)",
                         (kontakt_id, projekt_id))
        radicale.push_projekt(conn, projekt_id)
    finally:
        conn.close()
    return {"ok": True}
