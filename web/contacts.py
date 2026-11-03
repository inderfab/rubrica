from typing import List, Optional
from urllib.parse import quote

from fastapi import APIRouter, Form, Query, Request, Response
from fastapi.responses import RedirectResponse

from config import settings
from db import queries
from db.connection import get_connection
from importer.signatur import parse_signatur
from importer.vcard import finde_match
from sync import radicale
from web.shared import templates

router = APIRouter()

# Vordefinierte Funktionen (Fachrichtungen) fuer das Auswahlfeld - orientiert sich
# am Schweizer Baukostenplan (BKP), damit "Funktion" dieselbe Klassifizierung
# abbildet wie die Adresslisten, die Bauherren/Planer projektintern verwenden
# (Nutzer-Vorlage: "297.0 Geometer" usw.). Jeder Eintrag ist ein einzelner String
# "<BKP-Nummer> <Bezeichnung>" - die Combobox-Suche (app.js) filtert per
# Teilstring-Suche ueber den ganzen String, findet einen Eintrag also sowohl ueber
# die Nummer ("297") als auch ueber die Bezeichnung ("geometer"). Rollen ohne
# BKP-Klassierung (Bauherrschaft, Behoerde, intern) bleiben ohne Nummer. Freitext
# bleibt moeglich, die Liste ist nur Vorschlag, kein Zwang. Technisch im
# bestehenden Feld kontakte.kategorie gespeichert (UI-Label "Funktion").
FUNKTIONEN = [
    # Ohne BKP-Nummer (Rollen ohne Kostenklassierung)
    "Bauherrschaft/Kundschaft", "Bauherrenvertretung", "Behörde/Amt", "Lieferant/in", "intern",

    # BKP 1/2 - Vorbereitungs-, Bau- und Ausbauarbeiten (Unternehmer/Handwerker)
    "104 Baugespann",
    "111 Bodenuntersuchung/Baugrunduntersuchung",
    "149.1 Baumeisterarbeiten",
    "157 Fernwärme",
    "201 Baugrubenaushub inkl. Entsorgung",
    "211 Baumeisterarbeiten",
    "215.2 Fassadenbau",
    "221 Fenster, Aussentüren",
    "225 Metallbau",
    "226 Spenglerarbeiten",
    "227 Bedachungsarbeiten",
    "230 Starkstromanlagen",
    "231 Starkstromanlagen, Trafo",
    "232 Starkstromanlagen",
    "233 Schwachstromanlagen",
    "242 Heizungs- und Kälteanlagen",
    "244 Lufttechnische Anlagen",
    "250 Sanitäranlagen",
    "257 Sprinkleranlagen",
    "261 Aufzüge",
    "271 Bodenbeläge",
    "275 Türen, Tore",
    "276 Schreinerarbeiten",
    "359.1 Spez. Medien",
    "365 Hebeeinrichtungen",

    # BKP 29x - Planungs- und Ingenieurhonorare
    "290 Bauherrenberatung",
    "291 Generalplaner/in",
    "291 Bauleitung",
    "291 Architekt/in",
    "292 Bauingenieur/in",
    "293 Elektroingenieur/in",
    "294 HLK-Ingenieur/in",
    "295 Sanitäringenieur/in",
    "297.0 Geometer",
    "297.1 Geologe/in, Geotechniker/in",
    "297.3 Bauphysiker/in",
    "297.7 Fassadeningenieur/in",
    "298.3 Prüfingenieur/in",
    "298.5 Brandschutzingenieur/in",
    "298.6 Gaslager- und Gefahrenstoffexperte/in",
    "299 Sicherheitsbeauftragte/r",
    "299 Sicherheitsplaner/in",
    "299 Umweltberater/in",
    "299 Beleuchtungsplaner/in",
    "299 Visualisierung",

    # BKP 4 - Umgebung
    "496 Landschaftsarchitekt/in",

    # BKP 5 - Baunebenkosten
    "511 Bewilligungen, Gebühren",
    "511 Tiefbauamt",
    "512.1 Elektrizität",
    "512.4 Wasser",
    "525 Dokumentation",
    "532 Spezialversicherungen",
    "568 Baureklame",
    "598.0 Bauherrenberater",

    # Projektspezifische Sondernummern ausserhalb des Standard-BKP (aus der Praxis
    # uebernommen - Bueros vergeben teils eigene Nummern fuer Spezialfaelle)
    "601.1 Kardex-Liftsysteme",
    "601.2 Kleingüteraufzug",
    "701.1 Adaptive Solarfassade",
    "999 Nachbar",
]

# Scalar-Felder, die per Mehrfachauswahl gemeinsam bearbeitet werden koennen -
# Telefonnummern/E-Mails/Adressen/URLs/Ordner bleiben bewusst aussen vor (kein
# klares "gleich oder verschieden"-Konzept bei unterschiedlicher Anzahl je Kontakt).
# "rolle"/"kategorie" bewusst nicht mehr hier drin - seit kontakt_funktionen sind
# Funktion und Rolle ein Paar, das mehrfach vorkommen kann (siehe unten,
# _primaere_funktion_rolle/bulk_funktion_rolle_setzen).
FELDER_MEHRFACHBEARBEITUNG = ["vorname", "nachname", "firma", "notizen"]


def _primaere_funktion_rolle(kontakt: dict) -> tuple:
    """Erstes Funktion/Rolle-Paar eines Kontakts, oder ("", "") ohne Paar - fuer
    das Sammel-Bearbeiten, das (anders als das einzelne Bearbeiten) nur EIN
    Eingabefeldpaar fuer beliebig viele ausgewaehlte Kontakte anbietet."""
    funktionen = kontakt.get("funktionen") or []
    if not funktionen:
        return "", ""
    return funktionen[0].get("funktion", ""), funktionen[0].get("rolle", "")

# Kategorien fuer Telefon/E-Mail: reine Auswahl, kein Freitext. Die Listen selbst
# sind unter /einstellungen/kategorien konfigurierbar - hier stehen nur noch die
# Vorgabewerte fuer eine frische Installation (siehe config/settings.py).
# Telefon kennt bewusst kein "Allgemein" - eine allgemeine Nummer gehoert zum
# Firmenkontakt und ist dort "Direkt".
TELEFON_TYPEN = settings.TELEFON_TYPEN_STANDARD
EMAIL_TYPEN = settings.EMAIL_TYPEN_STANDARD


def _funktion_optionen(conn) -> list:
    """Vordefinierte Funktionen + bereits im Bestand vorkommende Zusatzwerte."""
    bestehende = {
        r["funktion"] for r in conn.execute(
            "SELECT DISTINCT funktion FROM kontakt_funktionen WHERE funktion != ''"
        )
    }
    return FUNKTIONEN + sorted(bestehende - set(FUNKTIONEN))


def _telefon_typ_optionen(conn) -> list:
    """Konfigurierte Liste - bewusst ohne die im Bestand vorkommenden Zusatzwerte,
    die frueher mitangeboten wurden und damit den Wildwuchs am Leben hielten.
    Altwerte sind per Migration abgebildet (siehe db/migrations.py), Ausreisser
    lassen sich unter /einstellungen/kategorien einsortieren."""
    return settings.telefon_typen()


def _email_typ_optionen(conn) -> list:
    return settings.email_typen()


def _adresse_typ_optionen(conn) -> list:
    return settings.adresse_typen()


def _parse_kontakt_form(form) -> dict:
    funktion_werte = form.getlist("funktion")
    funktion_rollen = form.getlist("funktion_rolle")
    telefon_typen = form.getlist("telefon_typ")
    telefon_nummern = form.getlist("telefon_nummer")
    email_typen = form.getlist("email_typ")
    email_adressen = form.getlist("email_adresse")
    adresse_typen = form.getlist("adresse_typ")
    adresse_strassen = form.getlist("adresse_strasse")
    adresse_plz = form.getlist("adresse_plz")
    adresse_orte = form.getlist("adresse_ort")
    adresse_regionen = form.getlist("adresse_region")
    adresse_laender = form.getlist("adresse_land")
    url_typen = form.getlist("url_typ")
    url_adressen = form.getlist("url_adresse")

    adressen = [
        {"typ": typ.strip() or "arbeit", "strasse": strasse.strip(), "plz": plz.strip(),
         "ort": ort.strip(), "region": region.strip(), "land": land.strip()}
        for typ, strasse, plz, ort, region, land in zip(
            adresse_typen, adresse_strassen, adresse_plz, adresse_orte, adresse_regionen, adresse_laender
        )
        if strasse.strip() or plz.strip() or ort.strip()
    ]

    projekt_funktionen = None
    if form.get("pf_marker"):  # nur das Bearbeiten-Formular sendet die projektspezifischen Zeilen mit
        projekt_funktionen = [
            {"projekt_id": pid, "funktion": f.strip(), "rolle": r.strip()}
            for pid, f, r in zip(form.getlist("pf_projekt"), form.getlist("pf_funktion"), form.getlist("pf_rolle"))
            if f.strip() and pid
        ]

    daten = {
        "vorname": form.get("vorname", "").strip(),
        "nachname": form.get("nachname", "").strip(),
        "firma": form.get("firma", "").strip(),
        "geburtstag": form.get("geburtstag", "").strip(),
        "notizen": form.get("notizen", "").strip(),
        "funktionen": [
            {"funktion": f.strip(), "rolle": r.strip()}
            for f, r in zip(funktion_werte, funktion_rollen) if f.strip()
        ],
        "telefonnummern": [
            {"typ": t.strip() or "Direkt", "nummer": n.strip()}
            for t, n in zip(telefon_typen, telefon_nummern) if n.strip()
        ],
        "emails": [
            {"typ": t.strip() or "Direkt", "email": e.strip()}
            for t, e in zip(email_typen, email_adressen) if e.strip()
        ],
        "adressen": adressen,
        "urls": [
            {"typ": t.strip() or "homepage", "url": u.strip()}
            for t, u in zip(url_typen, url_adressen) if u.strip()
        ],
    }
    if projekt_funktionen is not None:
        daten["projekt_funktionen"] = projekt_funktionen
    return daten


PFLICHTFELDER_LABELS = {
    "vorname": "Vorname", "nachname": "Nachname", "kategorie": "Funktion",
    "telefon": "Telefon", "email": "E-Mail", "ordner": "Ordner",
}


def _validiere_pflichtfelder(daten: dict, ordner_ids: list) -> dict:
    """Prueft die beim Kontakt-Anlegen/-Bearbeiten sowie beim Uebernehmen von
    Vorschlaegen (Mail-Eingang, Kontakte.app-Neuzugaenge, Archivio-Import - siehe
    web/vorschlaege.py, web/archivio.py) einheitlich geforderten Pflichtfelder. Gibt ein Dict
    {feldname: True} fuer jedes fehlende Feld zurueck, das die gemeinsamen
    Formular-Templates (_kontakt_felder.html, _kontakt_bearbeiten_form.html) zum
    roten Hervorheben der jeweiligen Eingabe nutzen."""
    fehlend = {}
    # Entweder ein Personenname ODER eine Firma - nicht zwingend beides.
    # Nutzer-Meldung: ein reiner Firmeneintrag (Zentrale, Sekretariat, Amt) liess
    # sich gar nicht anlegen, weil Vor- und Nachname verlangt wurden. Kontakte.app
    # kennt dafuer die Ankreuzbox "Firma" und setzt den Firmennamen als Namen ein;
    # in Rubrica bleibt das Namensfeld einfach leer.
    hat_namen = bool(daten.get("vorname", "").strip() and daten.get("nachname", "").strip())
    if not hat_namen and not daten.get("firma", "").strip():
        fehlend["vorname"] = True
        fehlend["nachname"] = True
        fehlend["firma"] = True
    if not daten.get("funktionen", []):
        fehlend["kategorie"] = True
    # Telefon, E-Mail, Adresse und Ordner sind bewusst KEINE Pflichtfelder mehr
    # (Nutzer-Vorgabe, 2026-10-30): Pflicht sind nur Name (bzw. Firma) und Funktion.
    return fehlend


@router.get("/kontakte")
def kontakte_liste(request: Request, suche: str = "", ordner_id: str = "", kategorie: str = "",
                    unvollstaendig: str = ""):
    ordner_id_int: Optional[int] = int(ordner_id) if ordner_id else None
    conn = get_connection()
    try:
        kontakte = queries.list_kontakte(conn, suche=suche, projekt_id=ordner_id_int, kategorie=kategorie)
        # Pflichtfelder-Check pro Kontakt (gleiche Definition wie beim Anlegen/Bearbeiten,
        # siehe _validiere_pflichtfelder) - fuer den Filter "Unvollständige Kontakte" und
        # das rote Hervorheben der fehlenden Angaben direkt in der Tabelle (Nutzer-Wunsch:
        # bereits importierte Kontakte mit noch nicht ausgefuellten Pflichtfeldern sichtbar
        # machen, ohne dafuer jeden einzeln oeffnen zu muessen).
        for k in kontakte:
            k["fehlende_felder"] = _validiere_pflichtfelder(k, [o["id"] for o in k["projekte"]])
        unvollstaendig_anzahl = sum(1 for k in kontakte if k["fehlende_felder"])
        if unvollstaendig:
            kontakte = [k for k in kontakte if k["fehlende_felder"]]
        ordner = queries.list_projekte(conn)
        for o in ordner:
            o["anzahl_kontakte"] = conn.execute(
                "SELECT COUNT(*) FROM kontakte_projekte WHERE projekt_id = ?", (o["id"],)
            ).fetchone()[0]
        kategorien = sorted({
            r["funktion"] for r in conn.execute(
                "SELECT DISTINCT funktion FROM kontakt_funktionen WHERE projekt_id IS NULL AND funktion != ''"
            )
        })
    finally:
        conn.close()
    return templates.TemplateResponse("contacts_list.html", {
        "request": request, "kontakte": kontakte, "ordner": ordner,
        "kategorien": kategorien, "suche": suche, "ordner_id": ordner_id_int, "kategorie": kategorie,
        "unvollstaendig": unvollstaendig, "unvollstaendig_anzahl": unvollstaendig_anzahl,
    })


@router.post("/kontakte/{kontakt_id}/ordner/{ordner_id}/hinzufuegen")
def kontakt_ordner_hinzufuegen(kontakt_id: int, ordner_id: int):
    """Fuegt einen Kontakt einem Ordner hinzu (Drag&Drop in der Kontaktliste) -
    ergaenzt bestehende Ordner-Zuordnungen, ersetzt sie nicht."""
    conn = get_connection()
    try:
        queries.add_kontakt_projekt(conn, kontakt_id, ordner_id)
        radicale.push_kontakt(conn, kontakt_id)
        radicale.push_projekt(conn, ordner_id)
    finally:
        conn.close()
    return Response(status_code=204)


@router.get("/kontakte/neu")
def kontakt_neu_form(request: Request):
    conn = get_connection()
    try:
        ordner = queries.list_projekte(conn)
        funktionen = _funktion_optionen(conn)
        telefon_typen = _telefon_typ_optionen(conn)
        email_typen = _email_typ_optionen(conn)
        adresse_typen = _adresse_typ_optionen(conn)
    finally:
        conn.close()
    return templates.TemplateResponse("contact_new.html", {
        "request": request, "ordner": ordner, "funktionen": funktionen,
        "telefon_typen": telefon_typen, "email_typen": email_typen,
        "adresse_typen": adresse_typen,
        "kontakt": None, "ausgewaehlte_ordner": [],
    })


@router.post("/kontakte/signatur-parsen")
async def kontakt_signatur_parsen(request: Request):
    """htmx-Endpoint: nimmt eine hineinkopierte Signatur, gibt das vorbefuellte
    Feld-Fragment zurueck (wird ins Formular eingeschwenkt)."""
    form = await request.form()
    daten = parse_signatur(form.get("signatur", ""))
    conn = get_connection()
    try:
        ordner = queries.list_projekte(conn)
        funktionen = _funktion_optionen(conn)
        telefon_typen = _telefon_typ_optionen(conn)
        email_typen = _email_typ_optionen(conn)
        adresse_typen = _adresse_typ_optionen(conn)
    finally:
        conn.close()
    return templates.TemplateResponse("_kontakt_felder.html", {
        "request": request, "kontakt": daten, "ordner": ordner,
        "funktionen": funktionen, "telefon_typen": telefon_typen, "email_typen": email_typen,
        "adresse_typen": adresse_typen,
        "ausgewaehlte_ordner": [],
    })


@router.post("/kontakte/neu")
async def kontakt_neu_speichern(request: Request):
    form = await request.form()
    daten = _parse_kontakt_form(form)
    ordner_ids = [int(o) for o in form.getlist("ordner_ids")]
    conn = get_connection()
    try:
        fehlende_felder = _validiere_pflichtfelder(daten, ordner_ids)
        if fehlende_felder:
            return templates.TemplateResponse("contact_new.html", {
                "request": request, "ordner": queries.list_projekte(conn),
                "funktionen": _funktion_optionen(conn),
                "telefon_typen": _telefon_typ_optionen(conn), "email_typen": _email_typ_optionen(conn),
                "adresse_typen": _adresse_typ_optionen(conn),
                "kontakt": daten, "ausgewaehlte_ordner": ordner_ids,
                "fehlende_felder": fehlende_felder,
            })
        if not form.get("dublette_bestaetigt"):
            dublette_id = finde_match(conn, daten)
            if dublette_id is not None:
                return templates.TemplateResponse("contact_new.html", {
                    "request": request, "ordner": queries.list_projekte(conn),
                    "funktionen": _funktion_optionen(conn),
                    "telefon_typen": _telefon_typ_optionen(conn), "email_typen": _email_typ_optionen(conn),
                "adresse_typen": _adresse_typ_optionen(conn),
                    "kontakt": daten, "ausgewaehlte_ordner": ordner_ids,
                    "dublette": queries.get_kontakt(conn, dublette_id),
                })
        kontakt_id = queries.create_kontakt(conn, daten)
        queries.set_kontakt_projekte(conn, kontakt_id, ordner_ids)
        radicale.push_kontakt(conn, kontakt_id)
        for oid in ordner_ids:
            radicale.push_projekt(conn, oid)
    finally:
        conn.close()
    return RedirectResponse(url="/kontakte", status_code=303)


def _liste_url(zurueck_ordner_id: str) -> str:
    """Baut die URL zur Kontaktliste, die zu einem zuvor aktiven Ordner-Filter
    zurueckkehrt statt immer auf "Alle Kontakte" zu springen."""
    if zurueck_ordner_id:
        return f"/kontakte?ordner_id={zurueck_ordner_id}"
    return "/kontakte"


@router.get("/kontakte/{kontakt_id}/bearbeiten")
def kontakt_bearbeiten_form(request: Request, kontakt_id: int, ordner_id: str = "", fehler: str = ""):
    conn = get_connection()
    try:
        kontakt = queries.get_kontakt(conn, kontakt_id)
        ordner = queries.list_projekte(conn)
        funktionen = _funktion_optionen(conn)
        telefon_typen = _telefon_typ_optionen(conn)
        email_typen = _email_typ_optionen(conn)
        adresse_typen = _adresse_typ_optionen(conn)
        verlauf = queries.kontakt_verlauf(conn, kontakt_id)
    finally:
        conn.close()
    return templates.TemplateResponse("contact_form.html", {
        "request": request, "kontakt": kontakt, "ordner": ordner, "funktionen": funktionen,
        "telefon_typen": telefon_typen, "email_typen": email_typen,
        "adresse_typen": adresse_typen, "verlauf": verlauf, "fehler": fehler,
        "action": f"/kontakte/{kontakt_id}/bearbeiten", "modal": False,
        "zurueck_ordner_id": ordner_id,
    })


@router.get("/kontakte/{kontakt_id}/bearbeiten-flyover")
def kontakt_bearbeiten_flyover(request: Request, kontakt_id: int, ordner_id: str = ""):
    """Wie kontakt_bearbeiten_form, liefert aber nur das Formular-Fragment fuer
    den Flyover (htmx laedt es in ein Overlay statt die Seite zu wechseln)."""
    conn = get_connection()
    try:
        kontakt = queries.get_kontakt(conn, kontakt_id)
        ordner = queries.list_projekte(conn)
        funktionen = _funktion_optionen(conn)
        telefon_typen = _telefon_typ_optionen(conn)
        email_typen = _email_typ_optionen(conn)
        adresse_typen = _adresse_typ_optionen(conn)
    finally:
        conn.close()
    return templates.TemplateResponse("kontakt_bearbeiten_modal.html", {
        "request": request, "kontakt": kontakt, "ordner": ordner, "funktionen": funktionen,
        "telefon_typen": telefon_typen, "email_typen": email_typen,
        "adresse_typen": adresse_typen,
        "action": f"/kontakte/{kontakt_id}/bearbeiten", "modal": True,
        "zurueck_ordner_id": ordner_id,
    })


@router.post("/kontakte/{kontakt_id}/bearbeiten")
async def kontakt_bearbeiten_speichern(request: Request, kontakt_id: int):
    form = await request.form()
    daten = _parse_kontakt_form(form)
    ordner_ids = [int(o) for o in form.getlist("ordner_ids")]
    zurueck_ordner_id = form.get("zurueck_ordner_id", "").strip()
    conn = get_connection()
    try:
        fehlende_felder = _validiere_pflichtfelder(daten, ordner_ids)
        if fehlende_felder:
            pseudo_kontakt = dict(daten)
            pseudo_kontakt["projekte"] = [{"id": oid} for oid in ordner_ids]
            return templates.TemplateResponse("contact_form.html", {
                "request": request, "kontakt": pseudo_kontakt, "ordner": queries.list_projekte(conn),
                "funktionen": _funktion_optionen(conn),
                "telefon_typen": _telefon_typ_optionen(conn), "email_typen": _email_typ_optionen(conn),
                "adresse_typen": _adresse_typ_optionen(conn),
                "action": f"/kontakte/{kontakt_id}/bearbeiten", "modal": False,
                "zurueck_ordner_id": zurueck_ordner_id, "fehlende_felder": fehlende_felder,
            })
        alte_ordner_ids = {o["id"] for o in queries.get_kontakt(conn, kontakt_id)["projekte"]}
        queries.update_kontakt(conn, kontakt_id, daten)
        queries.set_kontakt_projekte(conn, kontakt_id, ordner_ids)
        radicale.push_kontakt(conn, kontakt_id)
        for oid in alte_ordner_ids | set(ordner_ids):
            radicale.push_projekt(conn, oid)
    finally:
        conn.close()
    return RedirectResponse(url=_liste_url(zurueck_ordner_id), status_code=303)


# Die Markierung im gemeinsamen Formular (_kontakt_bearbeiten_form.html) erwartet
# bei Listenfeldern die KURZEN Namen ("telefon" statt "telefonnummern") - dieselbe
# Abkuerzung wie in web/vorschlaege.py::_LISTENFELDER, damit beide Vorschauen (
# Zusammenfuehren und Wiederherstellen) dieselbe Markierung ansprechen.
_VERLAUF_MARKIERUNGS_NAME = {
    "telefonnummern": "telefon", "emails": "email", "adressen": "adresse", "urls": "url",
    "funktionen": "kategorie",
}


def _wiederherstellen_vorschau(kontakt: dict, ereignis: dict) -> tuple:
    """Baut das Ergebnis eines Wiederherstellens (Verlauf-Ereignis auf den
    aktuellen Kontakt angewendet) und dazu, Feld fuer Feld, die Markierung fuer
    dieselbe gruen/orange-Vorschau wie beim Zusammenfuehren: "bestehend" fuer
    alles, was bereits so dasteht, "neu" fuer alles, was sich durchs
    Wiederherstellen aendern wuerde."""
    ergebnis = dict(kontakt)
    status: dict = {}
    for f in ereignis["felder"]:
        feld = f["feld"]
        alt = f["alt_wert"]
        if feld in queries.VERLAUF_LISTENFELDER:
            schluessel = queries.VERLAUF_VERGLEICH_SCHLUESSEL[feld]
            aktuelle_schluessel = {schluessel(e) for e in (kontakt.get(feld) or [])}
            neue_liste = alt or []
            ergebnis[feld] = neue_liste
            status[_VERLAUF_MARKIERUNGS_NAME[feld]] = [
                "bestehend" if schluessel(e) in aktuelle_schluessel else "neu" for e in neue_liste
            ]
        else:
            ergebnis[feld] = alt or ""
            unveraendert = queries._vergleichsform(alt or "") == queries._vergleichsform(kontakt.get(feld) or "")
            status[feld] = "bestehend" if unveraendert else "neu"
    return ergebnis, status


@router.get("/kontakte/{kontakt_id}/verlauf/{ereignis_id}/wiederherstellen-flyover")
def kontakt_verlauf_wiederherstellen_flyover(request: Request, kontakt_id: int, ereignis_id: int):
    """Zeigt das ERGEBNIS des Wiederherstellens, bevor es geschieht - dasselbe
    Prinzip wie bei der Zusammenfuehrung: erst sehen, was sich aendert, dann
    entscheiden (siehe web/vorschlaege.py::vorschlag_zusammenfuehren_flyover)."""
    conn = get_connection()
    try:
        ereignis = queries.verlauf_ereignis(conn, ereignis_id)
        kontakt = queries.get_kontakt(conn, kontakt_id)
        if ereignis is None or kontakt is None or ereignis["kontakt_id"] != kontakt_id:
            return Response(status_code=404)
        ergebnis, status = _wiederherstellen_vorschau(kontakt, ereignis)
        return templates.TemplateResponse("kontakt_wiederherstellen_modal.html", {
            "request": request, "kontakt": ergebnis, "ordner": queries.list_projekte(conn),
            "funktionen": _funktion_optionen(conn),
            "telefon_typen": _telefon_typ_optionen(conn),
            "email_typen": _email_typ_optionen(conn),
            "adresse_typen": _adresse_typ_optionen(conn),
            "action": f"/kontakte/{kontakt_id}/verlauf/{ereignis_id}/wiederherstellen",
            "modal": True, "zurueck_ordner_id": "", "feld_status": status,
        })
    finally:
        conn.close()


@router.post("/kontakte/{kontakt_id}/verlauf/{ereignis_id}/wiederherstellen")
async def kontakt_verlauf_wiederherstellen_speichern(request: Request, kontakt_id: int, ereignis_id: int):
    form = await request.form()
    daten = _parse_kontakt_form(form)
    ordner_ids = [int(o) for o in form.getlist("ordner_ids")]
    conn = get_connection()
    try:
        fehlende_felder = _validiere_pflichtfelder(daten, ordner_ids)
        if fehlende_felder:
            return RedirectResponse(
                url=f"/kontakte/{kontakt_id}/bearbeiten?fehler="
                    f"{quote('Wiederherstellen abgebrochen: Pflichtfelder waeren danach leer. Bitte von Hand nachtragen.')}",
                status_code=303,
            )
        queries.update_kontakt(conn, kontakt_id, daten, quelle="wiederherstellung")
        queries.set_kontakt_projekte(conn, kontakt_id, ordner_ids)
        radicale.push_kontakt_mit_ordnern(conn, kontakt_id)
    finally:
        conn.close()
    return RedirectResponse(url=f"/kontakte/{kontakt_id}/bearbeiten", status_code=303)


@router.post("/kontakte/{kontakt_id}/loeschen")
def kontakt_loeschen(kontakt_id: int, zurueck_ordner_id: str = Form("")):
    conn = get_connection()
    try:
        betroffene_ordner_ids = {o["id"] for o in queries.get_kontakt(conn, kontakt_id)["projekte"]}
        queries.delete_kontakt(conn, kontakt_id)
        radicale.delete_kontakt(kontakt_id)
        for oid in betroffene_ordner_ids:
            radicale.push_projekt(conn, oid)
    finally:
        conn.close()
    return RedirectResponse(url=_liste_url(zurueck_ordner_id), status_code=303)


@router.get("/kontakte/bulk-bearbeiten-flyover")
def kontakte_bulk_bearbeiten_flyover(request: Request, ids: List[int] = Query(...), ordner_id: str = ""):
    """Sammel-Bearbeiten fuer mehrere ausgewaehlte Kontakte: fuer jedes Scalar-Feld
    wird geprueft, ob alle ausgewaehlten Kontakte denselben Wert haben (vorausgefuellt,
    editierbar) oder ob sich die Werte unterscheiden ("Unterschiedliche Werte" -
    Feld bleibt leer, ein __gemischt-Flag merkt sich das fuer die Auswertung beim
    Speichern: nur explizit ausgefuellte Felder werden dann fuer alle uebernommen)."""
    conn = get_connection()
    try:
        kontakte = [queries.get_kontakt(conn, kid) for kid in ids]
        ordner = queries.list_projekte(conn)
        funktionen = _funktion_optionen(conn)
        telefon_typen = _telefon_typ_optionen(conn)
        email_typen = _email_typ_optionen(conn)
        adresse_typen = _adresse_typ_optionen(conn)
    finally:
        conn.close()

    felder = {}
    for feld in FELDER_MEHRFACHBEARBEITUNG:
        werte = {k[feld] for k in kontakte}
        if len(werte) == 1:
            felder[feld] = {"wert": werte.pop(), "gemischt": False}
        else:
            felder[feld] = {"wert": "", "gemischt": True}

    # Funktion/Rolle: nur das jeweils ERSTE Paar je Kontakt fliesst in den
    # gleich-oder-gemischt-Vergleich ein - hat ein Kontakt bereits mehrere Paare,
    # gilt er hier als "gemischt" (die Rueckfrage "welches der mehreren Paare
    # meinst du" liesse sich in einem einzigen Textfeld nicht sinnvoll beantworten).
    primaere = [_primaere_funktion_rolle(k) for k in kontakte]
    mehrfach = any(len(k.get("funktionen") or []) > 1 for k in kontakte)
    for feld, index in (("kategorie", 0), ("rolle", 1)):
        werte = {p[index] for p in primaere}
        if not mehrfach and len(werte) == 1:
            felder[feld] = {"wert": werte.pop(), "gemischt": False}
        else:
            felder[feld] = {"wert": "", "gemischt": True}

    return templates.TemplateResponse("kontakt_bulk_bearbeiten_modal.html", {
        "request": request, "kontakte": kontakte, "ids": ids, "felder": felder,
        "ordner": ordner, "funktionen": funktionen, "zurueck_ordner_id": ordner_id,
        "telefon_typen": telefon_typen, "email_typen": email_typen,
        "adresse_typen": adresse_typen,
    })


@router.post("/kontakte/bulk-bearbeiten")
async def kontakte_bulk_bearbeiten_speichern(request: Request):
    form = await request.form()
    ids = [int(i) for i in form.getlist("ids")]
    zurueck_ordner_id = form.get("zurueck_ordner_id", "").strip()

    felder = {}
    for feld in FELDER_MEHRFACHBEARBEITUNG:
        war_gemischt = form.get(f"{feld}__gemischt", "") == "1"
        wert = form.get(feld, "").strip()
        if war_gemischt and not wert:
            continue  # unangetastetes "Unterschiedliche Werte"-Feld: nichts aendern
        felder[feld] = wert

    # Funktion/Rolle bewusst getrennt behandelt: ein ausgefuelltes Feld ERSETZT bei
    # jedem ausgewaehlten Kontakt saemtliche Funktion/Rolle-Paare durch dieses eine -
    # anders als bei den uebrigen Feldern gibt es hier keine additive Option.
    funktion_gemischt = form.get("kategorie__gemischt", "") == "1"
    funktion_wert = form.get("kategorie", "").strip()
    rolle_wert = form.get("rolle", "").strip()
    funktion_setzen = not (funktion_gemischt and not funktion_wert)

    conn = get_connection()
    try:
        betroffene_ordner_ids = set()
        for kontakt_id in ids:
            if felder:
                queries.update_kontakt_felder(conn, kontakt_id, felder)
            if funktion_setzen:
                queries.bulk_funktion_rolle_setzen(conn, kontakt_id, funktion_wert, rolle_wert)
            betroffene_ordner_ids |= {o["id"] for o in queries.get_kontakt(conn, kontakt_id)["projekte"]}
            radicale.push_kontakt(conn, kontakt_id)
        for oid in betroffene_ordner_ids:
            radicale.push_projekt(conn, oid)
    finally:
        conn.close()
    return RedirectResponse(url=_liste_url(zurueck_ordner_id), status_code=303)


@router.post("/kontakte/bulk-kategorie-umstellen")
async def kontakte_bulk_kategorie_umstellen(request: Request):
    """Stellt bei allen ausgewaehlten Kontakten Telefonnummern/E-Mails einer
    Kategorie (Direkt/Privat/Allgemein) auf eine andere um - bewusst getrennt
    vom generischen Sammel-Bearbeiten oben: Telefonnummern/E-Mails haben pro
    Kontakt unterschiedlich viele Eintraege, ein positionsbasiertes Bearbeiten
    der Werte selbst ergibt dort keinen klaren Sinn (siehe docs/konzept.md)."""
    form = await request.form()
    ids = [int(i) for i in form.getlist("ids")]
    zurueck_ordner_id = form.get("zurueck_ordner_id", "").strip()
    feld = form.get("feld", "").strip()
    von = form.get(f"{feld}_von", "").strip()
    nach = form.get(f"{feld}_nach", "").strip()

    if feld in ("telefon", "email") and von and nach and von != nach:
        conn = get_connection()
        try:
            for kontakt_id in ids:
                queries.kategorie_umstellen(conn, feld, kontakt_id, von, nach)
                radicale.push_kontakt(conn, kontakt_id)
        finally:
            conn.close()
    return RedirectResponse(url=_liste_url(zurueck_ordner_id), status_code=303)


@router.get("/einstellungen/funktionen-rollen")
def funktionen_rollen_uebersicht(request: Request):
    """Verwaltungsseite fuer die Funktion-/Rolle-Werte quer ueber alle Kontakte -
    Tippfehler korrigieren, global umbenennen oder loeschen+zusammenfuehren, ohne
    jeden betroffenen Kontakt einzeln oeffnen zu muessen."""
    conn = get_connection()
    try:
        funktionen = queries.feld_werte_uebersicht(conn, "kategorie")
        rollen = queries.feld_werte_uebersicht(conn, "rolle")
        funktion_optionen = _funktion_optionen(conn)
    finally:
        conn.close()
    return templates.TemplateResponse("funktionen_rollen.html", {
        "request": request, "funktionen": funktionen, "rollen": rollen,
        "funktion_optionen": funktion_optionen,
    })


@router.post("/einstellungen/funktionen-rollen/umbenennen")
async def funktionen_rollen_umbenennen(request: Request):
    form = await request.form()
    feld = form.get("feld", "").strip()
    alter_wert = form.get("alter_wert", "").strip()
    neuer_wert = form.get("neuer_wert", "").strip()

    if feld in ("kategorie", "rolle") and alter_wert:
        conn = get_connection()
        try:
            betroffene = queries.feld_wert_umbenennen(conn, feld, alter_wert, neuer_wert)
            for kontakt_id in betroffene:
                radicale.push_kontakt(conn, kontakt_id)
        finally:
            conn.close()
    return RedirectResponse(url="/einstellungen/funktionen-rollen", status_code=303)
