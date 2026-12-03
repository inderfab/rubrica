"""Phase 3: Export einer Kontaktliste (Ordner) als PDF/CSV/vCard, gebuendelt in einem ZIP."""
from __future__ import annotations

import logging
import re
import zipfile
from io import BytesIO
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, RedirectResponse, Response

from config import settings
from db import queries
from db.connection import get_connection
from export import generator
from web.shared import templates

router = APIRouter()
log = logging.getLogger(__name__)


def _dateiname_sicher(text: str) -> str:
    text = re.sub(r"[^\w\- ]", "", text, flags=re.UNICODE).strip().replace(" ", "_")
    return text or "Export"


def _adressliste_basisname(ordner_name: str) -> str:
    """PrjNr_PrjName_Adressliste; die Projektnummer ist das erste Wort des Ordnernamens, falls es mit einer Ziffer beginnt."""
    m = re.match(r"\s*(\d[\w.-]*)\s+(.+)$", ordner_name)
    nr, name = (m.group(1), m.group(2)) if m else ("", ordner_name)
    teile = [_dateiname_sicher(t) for t in (nr, name) if t]
    return "_".join(teile + ["Adressliste"])


LOGO_ERLAUBTE_ENDUNGEN = {".png", ".jpg", ".jpeg", ".gif"}


def _logo_entfernen() -> None:
    for alte_datei in settings.daten_verzeichnis().glob(f"{settings.LOGO_STAMM}.*"):
        alte_datei.unlink(missing_ok=True)


@router.get("/export")
def export_form(request: Request, fehler: str = "", gespeichert: str = ""):
    conn = get_connection()
    try:
        ordner = queries.list_projekte(conn)
    finally:
        conn.close()
    return templates.TemplateResponse("export.html", {
        "request": request, "ordner": ordner, "fehler": fehler,
        "gespeichert": bool(gespeichert),
        # Darstellungs-Einstellungen stehen hier statt unter /einstellungen
        # (Nutzer-Vorgabe): sie wirken sich ausschliesslich auf diesen Export aus.
        "export_firmenname": settings.get("export.firmenname", "") or "",
        "logo_vorhanden": settings.logo_pfad() is not None,
        "privates_telefon_zeigen": bool(settings.get("export.privates_telefon_zeigen", False)),
        "private_email_zeigen": bool(settings.get("export.private_email_zeigen", False)),
        "privatadresse_zeigen": bool(settings.get("export.privatadresse_zeigen", False)),
    })


@router.get("/export/logo")
def export_logo():
    pfad = settings.logo_pfad()
    if pfad is None:
        return Response(status_code=404)
    return FileResponse(pfad)


@router.post("/export/logo/entfernen")
def export_logo_entfernen():
    _logo_entfernen()
    return RedirectResponse(url="/export?gespeichert=1", status_code=303)


@router.post("/export/einstellungen")
async def export_einstellungen_speichern(request: Request):
    """Bewusst eine eigene Route und nicht die allgemeine Einstellungen-Route: die
    speichert saemtliche Abschnitte auf einmal und wuerde die hier nicht
    vorhandenen Felder (Mail, Archivio, Backup) mit Leerwerten ueberschreiben."""
    form = await request.form()

    logo = form.get("logo")
    if logo is not None and getattr(logo, "filename", ""):
        endung = Path(logo.filename).suffix.lower()
        if endung in LOGO_ERLAUBTE_ENDUNGEN:
            _logo_entfernen()
            ziel = settings.daten_verzeichnis() / f"{settings.LOGO_STAMM}{endung}"
            ziel.write_bytes(await logo.read())

    settings.save({"export": {
        "firmenname": (form.get("export_firmenname") or "").strip(),
        "privates_telefon_zeigen": form.get("privates_telefon_zeigen") is not None,
        "private_email_zeigen": form.get("private_email_zeigen") is not None,
        "privatadresse_zeigen": form.get("privatadresse_zeigen") is not None,
    }})
    return RedirectResponse(url="/export?gespeichert=1", status_code=303)


@router.post("/export")
async def export_erzeugen(request: Request):
    form = await request.form()
    ordner_id = (form.get("ordner_id") or "").strip()
    formate = form.getlist("formate")

    if not formate:
        return RedirectResponse(url="/export?fehler=formate", status_code=303)

    conn = get_connection()
    try:
        ordner_id_int = int(ordner_id) if ordner_id else None
        if ordner_id_int:
            row = conn.execute("SELECT name FROM projekte WHERE id = ?", (ordner_id_int,)).fetchone()
            ordner_name = row["name"] if row else "Ordner"
        else:
            ordner_name = "Alle Kontakte"
        kontakte = queries.list_kontakte(conn, projekt_id=ordner_id_int)
        # Projektspezifische Funktion/Rolle des Ordners hat im Export Vorrang vor der Voreinstellung
        kontakte = queries.wende_projektfunktionen_an(kontakte, ordner_id_int)
        liste_stand = (queries.get_liste(conn, ordner_id_int) if ordner_id_int else None) or {}
    finally:
        conn.close()

    basisname = _adressliste_basisname(ordner_name)

    firmenname = settings.get("export.firmenname", "") or ""
    logo = settings.logo_pfad()

    try:
        dateien = {}
        if "pdf" in formate:
            dateien[f"{basisname}.pdf"] = (
                generator.kontakte_pdf(
                    ordner_name, kontakte, firmenname=firmenname,
                    logo_pfad=str(logo) if logo else "",
                    privates_telefon_zeigen=bool(settings.get("export.privates_telefon_zeigen", False)),
                    private_email_zeigen=bool(settings.get("export.private_email_zeigen", False)),
                    privatadresse_zeigen=bool(settings.get("export.privatadresse_zeigen", False)),
                    reihenfolge=liste_stand.get("reihenfolge"), ausgeblendet=liste_stand.get("ausgeblendet"),
                ),
                "application/pdf",
            )
        if "csv" in formate:
            dateien[f"{basisname}.csv"] = (
                generator.kontakte_csv(
                    kontakte,
                    privates_telefon_zeigen=bool(settings.get("export.privates_telefon_zeigen", False)),
                    private_email_zeigen=bool(settings.get("export.private_email_zeigen", False)),
                    privatadresse_zeigen=bool(settings.get("export.privatadresse_zeigen", False)),
                ),
                "text/csv",
            )
        if "peoplefone" in formate:
            name = "peoplefone_Telefonbuch" if not ordner_id_int else f"{_dateiname_sicher(ordner_name)}_peoplefone"
            teile = generator.kontakte_peoplefone_xlsx(
                kontakte, privates_telefon_zeigen=bool(settings.get("export.privates_telefon_zeigen", False)))
            for nr, inhalt in enumerate(teile, 1):
                # Mehr als 1000 Kontakte: je Import eine Datei, zusammen im Zip
                endung = f"_Teil{nr}" if len(teile) > 1 else ""
                dateien[f"{name}{endung}.xlsx"] = (
                    inhalt, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        if "vcard" in formate:
            dateien[f"{basisname}.vcf"] = (generator.kontakte_vcard(kontakte), "text/vcard")
    except Exception:
        # Nutzer-Meldung: "Alle Kontakte" (kein Ordner gewaehlt) ergab einen nackten
        # "Internal Server Error" ohne jeden Anhaltspunkt. Vollstaendiger Traceback
        # geht ins Server-Log (server.log, siehe menubar/app.py) - dort bei einem
        # erneuten Auftreten nachschauen statt zu raten; hier nur eine verstaendliche
        # Meldung statt der rohen Stacktrace-Seite.
        log.exception("Export fehlgeschlagen (Ordner=%r, %d Kontakte, Formate=%r)",
                      ordner_name, len(kontakte), formate)
        return RedirectResponse(url="/export?fehler=generieren", status_code=303)

    # Bei genau EINEM gewaehlten Format direkt die Datei ausliefern statt eines
    # Zip mit nur einem Eintrag (Nutzer-Vorgabe) - das Zip lohnt sich erst, wenn
    # tatsaechlich mehrere Dateien zusammengefasst werden muessen.
    if len(dateien) == 1:
        dateiname, (inhalt, media_type) = next(iter(dateien.items()))
        return Response(
            content=inhalt, media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{dateiname}"'},
        )

    puffer = BytesIO()
    with zipfile.ZipFile(puffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for dateiname, (inhalt, _media_type) in dateien.items():
            zf.writestr(dateiname, inhalt)

    # Nur peoplefone gewaehlt, aber in mehrere Teile aufgeteilt: Zip nach dem Telefonbuch
    # benennen statt "..._Adressliste.zip"
    zip_name = name if formate == ["peoplefone"] else basisname
    dateiname = f"{zip_name}.zip"
    return Response(
        content=puffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{dateiname}"'},
    )
