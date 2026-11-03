"""Listen-Vorschau je Ordner (Export -> Reiter «Liste»): die PDF-Liste wird als echtes PDF in der Seite
gezeigt; daneben lassen sich Personen je Funktion per Drag & Drop umsortieren und ausblenden. Der Stand
(Reihenfolge, Ausgeblendete) liegt je Ordner in der Tabelle «listen» und referenziert nur Kontakt-IDs."""
from __future__ import annotations

import json
import re
from typing import Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from config import settings
from db import queries
from db.connection import get_connection
from export import generator
from web.export import _adressliste_basisname
from web.shared import templates

router = APIRouter()

_VERSTECKT = re.compile(r"^[0-9]{1,12}\|.{0,200}$", re.DOTALL)
MAX_BYTES = 200_000


def _projekt(conn, projekt_id: int) -> Optional[dict]:
    row = conn.execute("SELECT id, name FROM projekte WHERE id = ?", (projekt_id,)).fetchone()
    return dict(row) if row else None


def _bereinige(daten: object) -> Optional[dict]:
    """Stand: {"reihenfolge": {Funktion: [Kontakt-ID, ...]}, "ausgeblendet": ["<ID>|<Funktion>", ...]}."""
    if not isinstance(daten, dict):
        return None
    reihenfolge, ausgeblendet = daten.get("reihenfolge", {}), daten.get("ausgeblendet", [])
    if not isinstance(reihenfolge, dict) or not isinstance(ausgeblendet, list) or len(reihenfolge) > 500:
        return None
    sauber_r = {}
    for funktion, ids in reihenfolge.items():
        if not isinstance(funktion, str) or len(funktion) > 200 or not isinstance(ids, list) or len(ids) > 2000:
            return None
        if any(isinstance(i, bool) or not isinstance(i, int) for i in ids):
            return None
        sauber_r[funktion] = list(dict.fromkeys(ids))
    if len(ausgeblendet) > 5000 or not all(isinstance(a, str) and _VERSTECKT.match(a) for a in ausgeblendet):
        return None
    return {"reihenfolge": sauber_r, "ausgeblendet": list(dict.fromkeys(ausgeblendet))}


def kontakte_des_ordners(conn, projekt_id: int) -> list:
    kontakte = queries.list_kontakte(conn, projekt_id=projekt_id)
    return queries.wende_projektfunktionen_an(kontakte, projekt_id)


def pdf_fuer_ordner(conn, projekt: dict) -> bytes:
    """Das PDF der Liste mit Reihenfolge/Ausgeblendeten des gespeicherten Stands (sonst Standardsortierung)."""
    stand = queries.get_liste(conn, projekt["id"]) or {}
    logo = settings.logo_pfad()
    return generator.kontakte_pdf(
        projekt["name"], kontakte_des_ordners(conn, projekt["id"]),
        firmenname=settings.get("export.firmenname", "") or "",
        logo_pfad=str(logo) if logo else "",
        privates_telefon_zeigen=bool(settings.get("export.privates_telefon_zeigen", False)),
        private_email_zeigen=bool(settings.get("export.private_email_zeigen", False)),
        privatadresse_zeigen=bool(settings.get("export.privatadresse_zeigen", False)),
        reihenfolge=stand.get("reihenfolge"), ausgeblendet=stand.get("ausgeblendet"),
    )


@router.get("/export/liste/{projekt_id}")
def liste_seite(request: Request, projekt_id: int):
    conn = get_connection()
    try:
        projekt = _projekt(conn, projekt_id)
    finally:
        conn.close()
    if projekt is None:
        return RedirectResponse(url="/export", status_code=303)
    return templates.TemplateResponse("liste.html", {"request": request, "projekt": projekt})


@router.get("/export/liste/{projekt_id}/daten")
def liste_daten(projekt_id: int):
    conn = get_connection()
    try:
        projekt = _projekt(conn, projekt_id)
        if projekt is None:
            return JSONResponse({"fehler": "Ordner nicht gefunden"}, status_code=404)
        stand = queries.get_liste(conn, projekt_id) or {}
        kontakte = kontakte_des_ordners(conn, projekt_id)
    finally:
        conn.close()
    versteckt = set(stand.get("ausgeblendet") or [])
    gruppen = []
    for g in generator._gruppiere_fuer_export(kontakte, stand.get("reihenfolge")):
        personen = []
        for firma in g["firmen"]:
            for k in firma["kontakte"]:
                personen.append({
                    "id": k["id"], "vorname": k.get("vorname", ""), "nachname": k.get("nachname", ""),
                    "firma": k.get("firma", ""), "rolle": k.get("rolle", ""),
                    "versteckt": f"{k['id']}|{g['funktion']}" in versteckt,
                })
        gruppen.append({"funktion": g["funktion"], "personen": personen})
    return {"projekt": projekt, "stand": {"reihenfolge": stand.get("reihenfolge") or {},
                                          "ausgeblendet": stand.get("ausgeblendet") or []}, "gruppen": gruppen}


@router.put("/export/liste/{projekt_id}/daten")
async def liste_speichern(request: Request, projekt_id: int):
    body = await request.body()
    if len(body) > MAX_BYTES:
        return JSONResponse({"fehler": "Zu gross"}, status_code=413)
    try:
        daten = _bereinige(json.loads(body))
    except ValueError:
        daten = None
    if daten is None:
        return JSONResponse({"fehler": "Ungueltige Daten"}, status_code=400)
    conn = get_connection()
    try:
        if _projekt(conn, projekt_id) is None:
            return JSONResponse({"fehler": "Ordner nicht gefunden"}, status_code=404)
        queries.save_liste(conn, projekt_id, daten)
    finally:
        conn.close()
    return {"ok": True}


@router.get("/export/liste/{projekt_id}/pdf")
def liste_pdf(projekt_id: int, dl: str = ""):
    conn = get_connection()
    try:
        projekt = _projekt(conn, projekt_id)
        if projekt is None:
            return Response(status_code=404)
        inhalt = pdf_fuer_ordner(conn, projekt)
    finally:
        conn.close()
    art = "attachment" if dl else "inline"
    name = _adressliste_basisname(projekt["name"]) + ".pdf"
    return Response(content=inhalt, media_type="application/pdf",
                    headers={"Content-Disposition": f'{art}; filename="{name}"', "Cache-Control": "no-store"})
