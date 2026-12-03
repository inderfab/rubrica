"""Phase 3: Export einer Kontaktliste (eines Ordners) als CSV, PDF und/oder vCard.
Nimmt ueberall die bereits angereicherten Kontakt-Dicts aus db.queries.list_kontakte()
entgegen (inkl. telefonnummern/emails/adressen/urls)."""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

from sync.radicale import kontakt_zu_vcard

# Telefon/E-Mail/Adresse haben je eine "Allgemein"-Spalte fuer Zentralen-/Sammel-
# nummern usw. (seit 2026-09-29 auch Telefon - vorher fiel eine als "Zentrale"
# hinterlegte Nummer in "Telefon Direkt", was z.B. bei einer/einem Mitarbeitenden
# mit eigener Zentralen-Nummer zu zwei Nummern in derselben Spalte fuehrte).
CSV_SPALTEN = [
    "Vorname", "Nachname", "Firma", "Funktion", "Rolle",
    "Telefon Direkt", "Telefon Direkt Handy", "Telefon Privat", "Telefon Privat Handy",
    "Telefon Allgemein",
    "E-Mail Direkt", "E-Mail Privat", "E-Mail Allgemein",
    "Adresse Direkt", "Adresse Privat", "Adresse Allgemein",
    "Homepage", "Notizen",
]

# Altwerte bleiben in der Zuordnung enthalten: der Export laeuft auch ueber Daten,
# die (noch) nicht durch die Migration gegangen sind, etwa aus einem gerade
# eingelesenen Vorschlag. "zentrale" ergaenzt (Nutzer-Befund): eine Zentralennummer
# wird in der Praxis oft direkt bei einer/einem Mitarbeitenden mit diesem Typ
# eingetragen statt bei einem eigenen namenlosen Firmenkontakt (siehe
# _zentralen_nummern).
_PRIVAT_TYPEN = {"private", "home"}
_ALLGEMEIN_TYPEN = {"allgemein", "main", "zentrale"}
_HANDY_TYPEN = {"cell", "mobil", "mobile", "iphone", "natel"}


def _ist_privat_typ(typ: str) -> bool:
    """Privat = im PDF nur auf Wunsch sichtbar. "Direkt Handy" ist ausdruecklich
    NICHT privat - eine geschaeftliche Mobilnummer gehoert auf die Adressliste.

    Bewusst ueber den Wortanfang statt ueber eine feste Liste: die Kategorien sind
    seit /einstellungen/kategorien frei erweiterbar, und eine dort neu angelegte
    "Privat 2" muss ebenfalls als privat gelten - sonst stuende eine Privatnummer
    unbemerkt auf der Adressliste, die aus dem Haus geht."""
    return _normalisiert(typ).startswith("privat") or _normalisiert(typ) in _PRIVAT_TYPEN


def _normalisiert(typ: str) -> str:
    return (typ or "").strip().lower()


def _ist_handy_typ(typ: str) -> bool:
    t = _normalisiert(typ)
    return "handy" in t or t in _HANDY_TYPEN


def _kategorie_von_typ(typ: str) -> str:
    """Ordnet einen (ggf. noch nicht migrierten/alten oder frei angelegten) Typwert
    einer der festen Exportspalten zu. Beruecksichtigt die Handy-Kategorien, damit
    eine Mobilnummer nicht in der Festnetzspalte landet. Eine eigene, unbekannte
    Kategorie landet unter "Direkt" - sie soll im Export sichtbar sein, auch wenn
    es keine passende Spalte gibt."""
    if _normalisiert(typ) in _ALLGEMEIN_TYPEN:
        return "Allgemein"
    handy = _ist_handy_typ(typ)
    if _ist_privat_typ(typ):
        return "Privat Handy" if handy else "Privat"
    return "Direkt Handy" if handy else "Direkt"


def _telefon_kategorie_text(kontakt: dict, kategorie: str) -> str:
    return "; ".join(
        t["nummer"] for t in kontakt.get("telefonnummern", []) if _kategorie_von_typ(t.get("typ", "")) == kategorie
    )


def _email_kategorie_text(kontakt: dict, kategorie: str) -> str:
    return "; ".join(
        e["email"] for e in kontakt.get("emails", []) if _kategorie_von_typ(e.get("typ", "")) == kategorie
    )


def _adresse_kategorie_text(kontakt: dict, kategorie: str) -> str:
    zeilen = []
    for a in kontakt.get("adressen", []):
        if _kategorie_von_typ(a.get("typ", "")) != kategorie:
            continue
        teile = [a.get("strasse", ""), f"{a.get('plz', '')} {a.get('ort', '')}".strip()]
        teile = [t for t in teile if t]
        if a.get("land"):
            teile.append(a["land"])
        if teile:
            zeilen.append(", ".join(teile))
    return "; ".join(zeilen)


def _ist_firmenkontakt(kontakt: dict) -> bool:
    """Ein Kontakt ohne Vor-/Nachname repraesentiert in der Praxis oft die Firma
    selbst (allgemeine Nummer/Mail, z.B. ein Sekretariat) statt einer Person -
    genau dieses Muster kommt im echten Bestand vor. Dessen Kontaktdaten werden
    im Export als "allgemeine" Firmenzeile gezeigt statt als Mitarbeiter-Zeile."""
    return not (kontakt.get("vorname", "").strip() or kontakt.get("nachname", "").strip())


def _direktwahl_pdf(kontakt: dict, privates_telefon_zeigen: bool) -> str:
    """Kategorien Direkt/Allgemein immer sichtbar, Privat (inkl. Mobilnummern -
    gelten als privat) nur wenn in den Export-Einstellungen aktiviert."""
    ergebnis = [
        t["nummer"] for t in kontakt.get("telefonnummern", [])
        if not (_ist_privat_typ(t.get("typ", "")) and not privates_telefon_zeigen)
    ]
    return "<br/>".join(escape(n) for n in ergebnis)


def _direktwahl_ohne_zentrale_pdf(kontakt: dict, privates_telefon_zeigen: bool) -> str:
    """Wie _direktwahl_pdf, aber ohne als "Allgemein"/"Zentrale" getypte Nummern - die
    erscheinen stattdessen einmalig auf der Firmenzeile (siehe _zentralen_nummern),
    nicht zusaetzlich bei der einzelnen Person. Nutzer-Befund: bei einem Kontakt standen
    seine eigene Direktnummer UND die Zentralennummer der Firma in derselben Zelle,
    weil eine als "Zentrale" getypte Nummer als "Allgemein" kategorisiert wird und
    diese Zeile hier gezielt herausfiltert."""
    ergebnis = [
        t["nummer"] for t in kontakt.get("telefonnummern", [])
        if not (_ist_privat_typ(t.get("typ", "")) and not privates_telefon_zeigen)
        and _kategorie_von_typ(t.get("typ", "")) != "Allgemein"
    ]
    return "<br/>".join(escape(n) for n in ergebnis)


def _zentralen_nummern(alle_kontakte: list[dict]) -> list[str]:
    """Alle als "Allgemein"/"Zentrale" getypten Telefonnummern innerhalb einer
    Firmengruppe (unabhaengig davon, an welchem Kontakt sie haengen - siehe
    _ALLGEMEIN_TYPEN), dedupliziert und in der Reihenfolge des ersten Auftretens.
    Rohe Liste statt fertigem HTML-Text, weil sie in _firmengruppen_zeilen noch mit
    den Nummern des Firmenkontakts zusammengefuehrt/erneut entduplifiziert wird, bevor
    daraus eine einzelne Zelle wird. Nutzer-Befund: eine Zentralennummer wird in der
    Praxis oft direkt bei einer/einem Mitarbeitenden eingetragen statt bei einem
    eigenen namenlosen Firmenkontakt - ohne diese Sammlung waere sie nur zufaellig bei
    genau der einen Person sichtbar gewesen, die sie eingetragen hat, statt auf der
    Firmenzeile (auf Hoehe der Webseite, ganz oben)."""
    gesehen = []
    for k in alle_kontakte:
        for t in k.get("telefonnummern", []):
            if _kategorie_von_typ(t.get("typ", "")) == "Allgemein" and t["nummer"] not in gesehen:
                gesehen.append(t["nummer"])
    return gesehen


def _email_pdf(kontakt: dict, private_email_zeigen: bool) -> str:
    """Geschaeftliche/allgemeine E-Mails immer, private nur wenn aktiviert.
    Reale vCard-Importe taggen E-Mails fast immer generisch (Apple: "internet")
    - nur explizit als privat/home markierte Eintraege werden ausgeblendet,
    damit unklar getaggte Adressen nicht faelschlich verschwinden. Die
    Webseite ist bewusst NICHT Teil dieser Funktion (siehe _firmen_webseiten_pdf) -
    sie gilt firmenweit und erscheint nur einmal auf der Firmenzeile, nicht bei
    jedem Mitarbeiter."""
    ergebnis = [
        e["email"] for e in kontakt.get("emails", [])
        if not (_ist_privat_typ(e.get("typ", "")) and not private_email_zeigen)
    ]
    return "<br/>".join(escape(t) for t in ergebnis)


def _firmen_webseiten_pdf(alle_kontakte: list[dict]) -> str:
    """Sammelt alle Webseiten-URLs innerhalb einer Firmengruppe (unabhaengig
    davon, an welchem einzelnen Kontakt sie haengen) und entfernt Duplikate -
    die Webseite gilt firmenweit und wird nur einmal auf der Firmenzeile
    gezeigt, nicht bei jedem Mitarbeiter wiederholt."""
    gesehen = []
    for k in alle_kontakte:
        for u in k.get("urls", []):
            if u["url"] not in gesehen:
                gesehen.append(u["url"])
    return "<br/>".join(escape(u) for u in gesehen)


def _adresse_pdf(kontakt: dict, privatadresse_zeigen: bool) -> str:
    """Standardmaessig nur die geschaeftliche Adresse, ohne Typ-Praefix (kein
    "work"/"arbeit" im Ausdruck - der Nutzer wollte diesen Praefix nicht
    sehen). Die private Adresse erscheint nur, wenn in den Export-
    Einstellungen aktiviert, dann mit "Privat:"-Praefix zur Unterscheidung.

    Strasse und Ort/Land stehen auf FESTEN eigenen Zeilen (<br/> statt Komma-
    Fliesstext) - dem reportlab-Zeilenumbruch ueberlassen, brach eine lange
    Adresse mitten im Komma um (z.B. "Moosmattstr. 30, 8953 Dietikon," auf
    einer Zeile, das einzelne Wort "Schweiz" verwaist auf der naechsten -
    Nutzer-Befund anhand echter Adresslisten)."""
    bloecke = []
    for a in kontakt.get("adressen", []):
        privat = _ist_privat_typ(a.get("typ", ""))
        if privat and not privatadresse_zeigen:
            continue
        ort_teile = [f"{a.get('plz', '')} {a.get('ort', '')}".strip()]
        if a.get("land"):
            ort_teile.append(a["land"])
        zeilen = [t for t in (a.get("strasse", ""), ", ".join(t for t in ort_teile if t)) if t]
        if not zeilen:
            continue
        block = "<br/>".join(escape(z) for z in zeilen)
        if privat:
            block = f"Privat:<br/>{block}"
        bloecke.append(block)
    return "<br/>".join(bloecke)


def _url_text(kontakt: dict) -> str:
    return "; ".join(u["url"] for u in kontakt.get("urls", []))


def _bkp_sortier_schluessel(kategorie: str) -> tuple:
    """Sortiert BKP-klassifizierte Funktionen ("297.0 Geometer") numerisch nach
    Nummer statt alphabetisch (sonst wuerde z.B. "299" vor "297" einsortiert).
    Eintraege ohne fuehrende BKP-Nummer (z.B. "Bauherrschaft/Kundschaft") kommen
    zuerst, alphabetisch - passt zur Adressliste-Konvention, in der die
    Bauherrschaft ohne BKP-Nummer erscheint."""
    treffer = re.match(r"^(\d+)(?:\.(\d+))?\s", kategorie.strip() + " ")
    if not treffer:
        return (0, 0, 0, kategorie)
    return (1, int(treffer.group(1)), int(treffer.group(2) or 0), kategorie)


def _fuer_export_expandieren(kontakte: list[dict]) -> list[dict]:
    """Baut aus jedem Kontakt eine Kopie je Funktion/Rolle-Paar (siehe
    kontakt_funktionen) - hat jemand in einem Projekt mehrere Funktionen (z.B.
    "291 Architekt/in" UND "291 Bauleitung"), erscheint er im Export unter BEIDEN
    (Nutzer-Entscheid: eine Adressliste wird ueber die Funktion durchsucht, nicht
    ueber den Namen). Ein Kontakt ganz ohne Funktion erscheint einmal, mit leerer
    Funktion/Rolle - unveraendertes Verhalten. "kategorie"/"rolle" bleiben als
    Scalar-Schluessel bestehen, damit der uebrige Sortier-/Gruppier-/PDF-Code
    unveraendert bleibt - er kennt nur diese beiden Kontakt-Kopien, nie die
    urspruengliche Paar-Liste."""
    ergebnis = []
    for k in kontakte:
        for f in (k.get("funktionen") or [{}]):
            kopie = dict(k)
            kopie["kategorie"] = f.get("funktion", "")
            kopie["rolle"] = f.get("rolle", "")
            ergebnis.append(kopie)
    return ergebnis


def _sortiere_fuer_export(kontakte: list[dict], reihenfolge: "dict | None" = None,
                          ausgeblendet: "list | None" = None) -> list[dict]:
    """Sortiert Kontakte fuer den Export nach Funktion (BKP-Nummer aufsteigend),
    innerhalb derselben Funktion nach Firma - Personen derselben Firma landen
    dadurch direkt nebeneinander. reihenfolge ({Funktion: [Kontakt-IDs]}, gespeichert
    in der Listen-Vorschau) ueberschreibt die Reihenfolge innerhalb einer Funktion;
    Personen, die dort fehlen, folgen danach in der Standardsortierung. ausgeblendet
    enthaelt Eintraege "<Kontakt-ID>|<Funktion>", die nicht ausgegeben werden."""
    reihenfolge = reihenfolge or {}
    versteckt = set(ausgeblendet or [])

    def schluessel(k: dict) -> tuple:
        funktion = k.get("kategorie", "")
        ids = reihenfolge.get(funktion) or []
        pos = ids.index(k.get("id")) if k.get("id") in ids else None
        return (_bkp_sortier_schluessel(funktion), 0 if pos is not None else 1, pos or 0,
                k.get("firma", ""), k.get("nachname", ""))

    return sorted(
        (k for k in _fuer_export_expandieren(kontakte)
         if f"{k.get('id')}|{k.get('kategorie', '')}" not in versteckt),
        key=schluessel,
    )


def _gruppiere_fuer_export(kontakte: list[dict], reihenfolge: "dict | None" = None,
                           ausgeblendet: "list | None" = None) -> list[dict]:
    """Gruppiert Kontakte fuer den PDF-Export: zuerst nach Funktion (BKP-Nummer
    aufsteigend sortiert), innerhalb einer Funktion nach Firma - mehrere Personen
    derselben Firma erscheinen dann als ein gemeinsamer Firmenblock (Firmenname/
    -adresse nur einmal), analog zur vom Nutzer bereitgestellten Beispiel-
    Adressliste (Firma einmal oben, mehrere Sachbearbeiter darunter)."""
    sortiert = _sortiere_fuer_export(kontakte, reihenfolge, ausgeblendet)

    gruppen: list[dict] = []
    for k in sortiert:
        funktion = k.get("kategorie", "")
        firma = k.get("firma", "")
        if (gruppen and gruppen[-1]["funktion"] == funktion
                and gruppen[-1]["firmen"] and gruppen[-1]["firmen"][-1]["firma"] == firma):
            gruppen[-1]["firmen"][-1]["kontakte"].append(k)
        elif gruppen and gruppen[-1]["funktion"] == funktion:
            gruppen[-1]["firmen"].append({"firma": firma, "kontakte": [k]})
        else:
            gruppen.append({"funktion": funktion, "firmen": [{"firma": firma, "kontakte": [k]}]})
    return gruppen


def kontakte_csv(
    kontakte: list[dict], privates_telefon_zeigen: bool = False, private_email_zeigen: bool = False,
    privatadresse_zeigen: bool = False,
) -> bytes:
    """Erzeugt eine Excel-kompatible CSV (UTF-8 mit BOM, Semikolon als Trennzeichen -
    Standard-Spracheinstellung Excel DE verwendet Komma als Dezimaltrennzeichen und
    interpretiert Kommas in CSV sonst falsch). Telefon/E-Mail/Adresse haben je
    eine eigene Spalte pro Kategorie (Direkt/Privat/Allgemein) statt einer
    zusammengefassten Spalte - leichter in Excel weiterzuverarbeiten. Zeilen
    sortiert wie der PDF-Export (nach Funktion/BKP-Nummer, dann Firma), fuer
    eine konsistente Reihenfolge in beiden Formaten.

    Dieselben drei Sichtbarkeits-Flags wie beim PDF-Export (Nutzer-Vorgabe: "die
    Darstellung der Exceliste sollen die Felder gleich sein wie im PDF") - bei
    deaktiviertem Flag bleiben die jeweiligen Privat-Spalten leer statt befuellt.
    Die Spalten selbst bleiben immer bestehen (nur der Inhalt wird ausgelassen),
    damit die Kopfzeile unabhaengig von den Einstellungen immer gleich aussieht."""
    puffer = io.StringIO()
    writer = csv.writer(puffer, delimiter=";")
    writer.writerow(CSV_SPALTEN)
    for k in _sortiere_fuer_export(kontakte):
        writer.writerow([
            k.get("vorname", ""), k.get("nachname", ""), k.get("firma", ""),
            k.get("kategorie", ""), k.get("rolle", ""),
            _telefon_kategorie_text(k, "Direkt"), _telefon_kategorie_text(k, "Direkt Handy"),
            _telefon_kategorie_text(k, "Privat") if privates_telefon_zeigen else "",
            _telefon_kategorie_text(k, "Privat Handy") if privates_telefon_zeigen else "",
            _telefon_kategorie_text(k, "Allgemein"),
            _email_kategorie_text(k, "Direkt"),
            _email_kategorie_text(k, "Privat") if private_email_zeigen else "",
            _email_kategorie_text(k, "Allgemein"),
            _adresse_kategorie_text(k, "Direkt"),
            _adresse_kategorie_text(k, "Privat") if privatadresse_zeigen else "",
            _adresse_kategorie_text(k, "Allgemein"),
            _url_text(k), k.get("notizen", ""),
        ])
    return puffer.getvalue().encode("utf-8-sig")


# peoplefone Firmen-Telefonbuch (.xlsx = "Excel-Datei 2007"). Der Portal-Import zeigt nach
# dem Hochladen eine Zuordnungs-Maske (Firma, Vorname*, Nachname*, Telefon Privat, Telefon
# Mobile, Telefon Geschaeft), in der man jedem Feld eine Spalte "Column A".."Column F" zuweist.
# Die Spalten stehen in genau dieser Reihenfolge, damit A-F der Maske von oben nach unten
# entsprechen. KEINE Kopfzeile: der Import nimmt jede Zeile als Kontakt, eine Kopfzeile kam
# als fehlerhafter Eintrag "Firma | Vorname | Nachname" an (Nutzer-Befund 1.42.2, sonst
# liefen alle 1365 Kontakte in einem Durchgang durch). Limit: 2000 Kontakte insgesamt; der
# Import haengt an (im Portal vorher "Alle Kontakte loeschen").
PEOPLEFONE_SPALTEN = ["Firma", "Vorname", "Nachname", "Telefon Privat", "Telefon Mobile", "Telefon Geschäft"]
PEOPLEFONE_MAX_KONTAKTE = 2000


def telefon_e164(nummer: str) -> str:
    """Schweizer Schreibweisen einheitlich als +41...: so erkennt die Telefonanlage
    bei einem eingehenden Anruf die Nummer im Telefonbuch wieder. Enthaelt die Nummer
    etwas anderes als Ziffern und Trennzeichen (z.B. eine Durchwahl "ext. 12"), bleibt
    sie unveraendert - lieber unformatiert als verfaelscht."""
    roh = (nummer or "").strip()
    kompakt = re.sub(r"[\s\-./()]", "", roh.replace("(0)", ""))
    if not re.fullmatch(r"\+?\d{4,}", kompakt):
        return roh
    if kompakt.startswith("+"):
        return kompakt
    if kompakt.startswith("00"):
        return "+" + kompakt[2:]
    if kompakt.startswith("0"):
        return "+41" + kompakt[1:]
    return kompakt


def _ist_ch_handynummer(e164: str) -> bool:
    """Schweizer Mobilnetz: 075-079. Im Bestand sind viele Handynummern bloss als
    "Direkt" erfasst - ohne diese Erkennung landeten sie in der Spalte Geschaeft."""
    return re.match(r"\+417[5-9]\d{7}$", e164) is not None


def _nummern(kontakt: dict, kategorie: str, handy: "bool | None" = None) -> list:
    """Nummern einer Kategorie als +41..., in der Reihenfolge des Kontakts. handy=True/False
    filtert zusaetzlich nach Schweizer Mobilnetz. Eintraege ohne Ziffer (z.B. "-") fehlen."""
    ergebnis = []
    for t in kontakt.get("telefonnummern", []):
        if _kategorie_von_typ(t.get("typ", "")) != kategorie or not re.search(r"\d", t.get("nummer") or ""):
            continue
        n = telefon_e164(t["nummer"])
        if handy is None or _ist_ch_handynummer(n) == handy:
            ergebnis.append(n)
    return ergebnis


def _erste(*listen: list) -> str:
    for liste in listen:
        if liste:
            return liste[0]
    return ""


def peoplefone_zeilen(kontakte: list[dict], private_nummern: bool = False) -> list[list[str]]:
    """Je Kontakt eine Zeile [Firma, Vorname, Nachname, Privat, Mobil, Geschaeft];
    peoplefone kennt nur EINE Nummer je Feld.
    Mobil = geschaeftliches Handy (Typ "Direkt Handy" oder eine als "Direkt" erfasste
    Schweizer Handynummer), sonst das als "Privat Handy" erfasste Handy - IMMER, nicht nur
    mit Freigabe: im Bestand sind fast alle Handynummern so erfasst (auch die von
    Handwerkern und Planern), und das bisherige, von Hand gepflegte peoplefone-Telefonbuch
    fuehrt sie ebenfalls (Nutzer-Screenshot). Das Telefonbuch ist nur intern sichtbar.
    Geschaeft = erste Direktnummer, die keine Handynummer ist, sonst Zentrale/Allgemein.
    Privat = private Festnetznummer, nur mit private_nummern (Export-Freigabe
    "Private Telefonnummer").
    Kontakte ganz ohne Nummer fehlen - im Telefonbuch waeren sie nutzlos."""
    zeilen = []
    for k in sorted(kontakte, key=lambda k: ((k.get("firma") or "").lower(),
                                              (k.get("nachname") or "").lower(),
                                              (k.get("vorname") or "").lower())):
        mobil = _erste(_nummern(k, "Direkt Handy"), _nummern(k, "Direkt", handy=True),
                       _nummern(k, "Privat Handy"))
        geschaeft = _erste(_nummern(k, "Direkt", handy=False), _nummern(k, "Allgemein"))
        privat = _erste(_nummern(k, "Privat")) if private_nummern else ""
        if not (mobil or geschaeft or privat):
            continue
        vorname, nachname = (k.get("vorname") or "").strip(), (k.get("nachname") or "").strip()
        firma = (k.get("firma") or "").strip()
        if not (vorname or nachname):
            # Vor- und Nachname sind im Portal Pflichtfelder; ein reiner Firmenkontakt
            # (Zentrale) erscheint deshalb mit der Firma als Nachname.
            nachname = firma
        zeilen.append([firma, vorname, nachname, privat, mobil, geschaeft])
    return zeilen


def kontakte_peoplefone_xlsx(kontakte: list[dict], privates_telefon_zeigen: bool = False) -> bytes:
    """Excel-Datei fuer den Import ins peoplefone Firmen-Telefonbuch: je Kontakt eine Zeile
    in der Spaltenfolge PEOPLEFONE_SPALTEN, ohne Kopfzeile. Alle Zellen als Text, damit
    Excel beim Oeffnen keine Nummer in eine Zahl umwandelt (fuehrende Null, "+" oder
    Exponentenschreibweise)."""
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Kontakte"
    for zeile in peoplefone_zeilen(kontakte, privates_telefon_zeigen):
        ws.append(zeile)
    for reihe in ws.iter_rows():
        for zelle in reihe:
            zelle.number_format = "@"
    for buchstabe, breite in zip("ABCDEF", (30, 16, 20, 18, 18, 18)):
        ws.column_dimensions[buchstabe].width = breite
    puffer = io.BytesIO()
    wb.save(puffer)
    return puffer.getvalue()


def kontakte_vcard(kontakte: list[dict]) -> bytes:
    """Eine einzelne .vcf-Datei mit allen Kontakten (Mehrfach-vCard) - direkt per
    Doppelklick in Kontakte.app importierbar."""
    return "".join(kontakt_zu_vcard(k) for k in kontakte).encode("utf-8")


_STYLES = getSampleStyleSheet()
_STIL_TITEL = ParagraphStyle("OrdnerTitel", parent=_STYLES["Title"], alignment=0, spaceAfter=3 * mm)
_STIL_ZELLE = ParagraphStyle("Zelle", parent=_STYLES["Normal"], fontSize=8, leading=10)
_STIL_KOPFZELLE = ParagraphStyle(
    "Kopfzelle", parent=_STIL_ZELLE, fontName="Helvetica-Bold", textColor=colors.white,
)

_TABELLEN_SPALTEN = ["BKP Nummer", "Unternehmen", "Sachbearbeitung", "Rolle", "Telefon", "E-Mail/Webseite"]
_SPALTEN_ANTEILE = [0.13, 0.20, 0.16, 0.16, 0.16, 0.19]
_RAND = 10 * mm  # wie der Seitenrand des Organigramm-Drucks (gleicher Plankopf)


_FUSS_Y = 10 * mm + 3  # Grundlinie der untersten Fusszeile (Plankopf, gleich wie im Organigramm)


class _NumberedCanvas(Canvas):
    """Speichert jede Seite zwischen, statt sie sofort zu schreiben - beim
    finalen save() ist die Gesamt-Seitenzahl bekannt, erst dann kann "Seite X
    von Y" gezeichnet werden (reportlab kennt sie waehrend des normalen
    Seitenaufbaus noch nicht, da es nur einen Durchlauf macht)."""

    def __init__(self, *args, **kwargs):
        Canvas.__init__(self, *args, **kwargs)
        self._gespeicherte_seiten = []

    def showPage(self):
        self._gespeicherte_seiten.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        gesamt = len(self._gespeicherte_seiten)
        for zustand in self._gespeicherte_seiten:
            self.__dict__.update(zustand)
            self.saveState()
            self.setFont("Helvetica", 9)
            self.setFillColor(colors.HexColor("#111111"))
            self.drawString(_RAND, _FUSS_Y, f"Seite {self.getPageNumber()} von {gesamt}")
            self.restoreState()
            Canvas.showPage(self)
        Canvas.save(self)


def _bkp_zellen_text(funktion: str, breite: "float | None" = None) -> str:
    """Bricht "292 Bauingenieur/in" nach der Nummer um ("292<br/>Bauingenieur/in")
    statt die lange Bezeichnung mitten im Wort umbrechen zu lassen (reportlab
    trennt sonst harte Wortumbrueche, sobald ein Wort allein nicht in die enge
    BKP-Spalte passt). Ist die Spaltenbreite bekannt und ein Teil zu breit fuer die
    Zelle ("Bauherrschaft/Kundschaft"), wird er an "/" und "-" umbrochen, sodass kein
    einzelner Buchstabe allein auf der Folgezeile steht."""
    teile = funktion.split(" ", 1)
    if breite:
        nutzbar = breite - 2 * _BKP_ZELLEN_PADDING
        teile = [t for part in teile for t in _bruch_nach_breite(part, nutzbar)]
    return "<br/>".join(escape(t) for t in teile)


_LOGO_B, _LOGO_H = 40 * mm, 15 * mm  # Logo-Feld oben rechts (Liste und Organigramm gleich)
_BKP_ZELLEN_PADDING = 4  # entspricht LEFTPADDING/RIGHTPADDING der Tabelle in kontakte_pdf


def _bruch_nach_breite(text: str, nutzbar: float) -> list[str]:
    if pdfmetrics.stringWidth(text, _STIL_ZELLE.fontName, _STIL_ZELLE.fontSize) <= nutzbar:
        return [text]
    segmente = re.split(r"(?<=[/-])", text)
    zeilen, aktuell = [], ""
    for seg in segmente:
        if aktuell and pdfmetrics.stringWidth(aktuell + seg, _STIL_ZELLE.fontName, _STIL_ZELLE.fontSize) > nutzbar:
            zeilen.append(aktuell)
            aktuell = seg
        else:
            aktuell += seg
    if aktuell:
        zeilen.append(aktuell)
    return zeilen


def _kopf_zeichner(firmenname: str, logo_pfad: str, projekt_name: str = ""):
    """Plankopf, pro Seite als Canvas-Callback gezeichnet (Flowables wiederholen
    sich nicht ueber Seiten): Logo oben rechts, unten rechts Projekt und Datum -
    identisch zum Organigramm-Druck. "Seite X von Y" links unten zeichnet
    _NumberedCanvas. Der Firmenname mittig oben erscheint nur, wenn KEIN Logo
    hinterlegt ist (Nutzer-Vorgabe: "das Logo reicht")."""
    def zeichnen(canvas, doc):
        breite, hoehe = doc.pagesize
        canvas.saveState()
        if firmenname and not logo_pfad:
            canvas.setFont("Helvetica-Bold", 11)
            canvas.setFillColor(colors.black)
            canvas.drawCentredString(breite / 2, hoehe - 12 * mm, firmenname)
        if logo_pfad:
            try:
                canvas.drawImage(
                    logo_pfad, breite - _RAND - _LOGO_B, hoehe - _RAND - _LOGO_H,
                    width=_LOGO_B, height=_LOGO_H, preserveAspectRatio=True, anchor="ne", mask="auto",
                )
            except Exception:
                pass  # fehlerhafte/fehlende Logo-Datei darf den Export nie abbrechen
        canvas.setFont("Helvetica", 9)
        canvas.setFillColor(colors.HexColor("#111111"))
        canvas.drawRightString(breite - _RAND, _FUSS_Y, datetime.now().strftime("%d.%m.%Y"))
        if projekt_name:
            canvas.drawRightString(breite - _RAND, _FUSS_Y + 13, projekt_name)
        canvas.restoreState()
    return zeichnen


def _firmen_adresse_pdf(alle_kontakte: list[dict], privatadresse_zeigen: bool) -> str:
    return next((a for a in (_adresse_pdf(k, privatadresse_zeigen) for k in alle_kontakte) if a), "")


def _mitarbeiter_zeile(
    kontakt: dict, privates_telefon_zeigen: bool, private_email_zeigen: bool, bkp_zelle="",
    zentrale_ausschliessen: bool = False,
) -> list:
    """zentrale_ausschliessen=True innerhalb einer Firmengruppe (siehe
    _firmengruppen_zeilen): eine als "Zentrale" getypte Nummer erscheint dort schon
    auf der Firmenzeile (_zentralen_nummern) und soll nicht doppelt bei der
    einzelnen Person stehen. False fuer BKP-lose Einzelkontakte ohne Firma - dort gibt
    es keine Firmenzeile, auf die eine Zentralennummer ausweichen koennte."""
    name = f"{kontakt.get('vorname', '')} {kontakt.get('nachname', '')}".strip()
    telefon = (
        _direktwahl_ohne_zentrale_pdf(kontakt, privates_telefon_zeigen) if zentrale_ausschliessen
        else _direktwahl_pdf(kontakt, privates_telefon_zeigen)
    )
    email = _email_pdf(kontakt, private_email_zeigen)
    return [
        bkp_zelle,
        "",
        Paragraph(escape(name), _STIL_ZELLE) if name else "",
        Paragraph(escape(kontakt["rolle"]), _STIL_ZELLE) if kontakt.get("rolle") else "",
        Paragraph(telefon, _STIL_ZELLE) if telefon else "",
        Paragraph(email, _STIL_ZELLE) if email else "",
    ]


def _firmengruppen_zeilen(
    firma: str, alle_kontakte: list[dict], privates_telefon_zeigen: bool,
    private_email_zeigen: bool, privatadresse_zeigen: bool, bkp_zelle,
) -> list[list]:
    """Baut die Zeilen fuer EINE Firma (oder fuer BKP-lose Einzelkontakte ohne
    Firma) - siehe _tabellenzeilen fuer das Gesamtbild. Pro Firma gibt es IMMER
    eine eigene "Firmenzeile" (BKP-Nummer/Gewerk, Firmenname+Adresse, allgemeine
    Nummer/Mail/Webseite falls vorhanden - Sachbearbeitung/Rolle bleiben dort
    leer), gefolgt von je einer Zeile pro Mitarbeiter (Name/Rolle/Direktwahl) -
    exakt das Muster aus der Nutzer-Vorlage. Die "allgemeine Nummer/Mail"
    stammt von einem Kontakt ohne Namen in derselben Firma, falls vorhanden
    (siehe _ist_firmenkontakt) - gibt es keinen, bleiben die Felder leer. Die
    Webseite gilt firmenweit (siehe _firmen_webseiten_pdf) und erscheint
    deshalb NUR auf der Firmenzeile, nie bei einzelnen Mitarbeitern. Kontakte
    ohne Firma bekommen keine eigene Firmenzeile, die BKP-Nummer steht dann
    direkt auf der ersten Personenzeile."""
    zeilen = []
    if firma:
        firmenkontakt = next((k for k in alle_kontakte if _ist_firmenkontakt(k)), None)
        mitarbeiter = [k for k in alle_kontakte if k is not firmenkontakt]

        adresse = _firmen_adresse_pdf(alle_kontakte, privatadresse_zeigen)
        unternehmen_teile = [f"<b>{escape(firma)}</b>"]
        if adresse:
            unternehmen_teile.append(adresse)
        unternehmen_zelle = Paragraph("<br/>".join(unternehmen_teile), _STIL_ZELLE)

        # Allgemeine Nummer: entweder vom namenlosen Firmenkontakt (alle seine
        # Nummern gelten als allgemein, unabhaengig vom Typ - er steht ja nur fuer
        # die Firma selbst) ODER als "Allgemein"/"Zentrale" getypte Nummer(n) bei
        # echten Mitarbeitenden (haeufigere reale Praxis, Nutzer-Befund) - beide
        # Quellen zusammen, dedupliziert. Nur auf der Firmenzeile, nie zusaetzlich
        # bei der einzelnen Person (siehe _mitarbeiter_zeile zentrale_ausschliessen).
        firmenkontakt_nummern = [
            n["nummer"] for n in firmenkontakt.get("telefonnummern", [])
            if privates_telefon_zeigen or not _ist_privat_typ(n.get("typ", ""))
        ] if firmenkontakt else []
        allg_nummern = list(dict.fromkeys(firmenkontakt_nummern + _zentralen_nummern(mitarbeiter)))
        allg_telefon = "<br/>".join(escape(n) for n in allg_nummern)
        allg_email = _email_pdf(firmenkontakt, private_email_zeigen) if firmenkontakt else ""
        allg_web = _firmen_webseiten_pdf(alle_kontakte)
        allg_email_zelle = "<br/>".join(t for t in (allg_email, allg_web) if t)
        zeilen.append([
            bkp_zelle, unternehmen_zelle, "", "",
            Paragraph(allg_telefon, _STIL_ZELLE) if allg_telefon else "",
            Paragraph(allg_email_zelle, _STIL_ZELLE) if allg_email_zelle else "",
        ])

        for k in mitarbeiter:
            zeilen.append(_mitarbeiter_zeile(
                k, privates_telefon_zeigen, private_email_zeigen, zentrale_ausschliessen=True,
            ))
    else:
        for i, k in enumerate(alle_kontakte):
            zeilen.append(_mitarbeiter_zeile(
                k, privates_telefon_zeigen, private_email_zeigen, bkp_zelle=bkp_zelle if i == 0 else "",
            ))
    return zeilen


_INNERE_TABELLEN_STIL = TableStyle([
    ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ("LEFTPADDING", (0, 0), (-1, -1), 4),
    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ("TOPPADDING", (0, 0), (-1, -1), 3),
    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
])


def _tabellenzeilen(
    kontakte: list[dict], privates_telefon_zeigen: bool, private_email_zeigen: bool, privatadresse_zeigen: bool,
    spaltenbreiten: list[float] | None = None, max_block_hoehe: float | None = None,
    reihenfolge: "dict | None" = None, ausgeblendet: "list | None" = None,
) -> tuple[list[list], list[int], list[int]]:
    """Baut die Datenzeilen der Kontakttabelle (siehe _firmengruppen_zeilen fuer
    eine einzelne Firma). Eine Firma MIT Mitarbeiterzeilen wird als EINE
    verschachtelte, in sich unteilbare Tabelle eingefuegt (spaltenbreiten =
    dieselben Spaltenbreiten wie die aeussere Tabelle) statt als lose Einzel-
    zeilen - sonst reisst reportlab den Block an der Seitengrenze auseinander
    (Firma bleibt auf Seite 1, die erste Sachbearbeitung faellt allein auf
    Seite 2 - Nutzer-Befund anhand echter mehrseitiger Adresslisten). Ohne
    spaltenbreiten (z.B. in bestehenden Tests) bleiben die Zeilen lose, wie vor
    dieser Verschachtelung.

    max_block_hoehe (die verfuegbare Rahmenhoehe einer Seite, siehe kontakte_pdf):
    eine verschachtelte, unteilbare Tabelle, die selbst schon groesser als eine
    GANZE Seite ist, kann reportlab auf KEINER Seite platzieren und bricht mit
    einem LayoutError komplett ab (Nutzer-Meldung: "Alle Kontakte" exportieren
    ergab einen "Internal Server Error" - eine einzelne, sehr grosse Firma mit
    vielen Mitarbeitenden war schlicht zu hoch fuer eine einzelne Seite). Deshalb
    wird jede verschachtelte Tabelle vorab vermessen (Table.wrap) - passt sie nicht
    auf eine leere Seite, faellt dieser EINE Block auf lose Zeilen zurueck (reisst
    dann zwar ueber den Seitenumbruch, aber der Export bricht nicht mehr komplett
    ab). Ohne max_block_hoehe (z.B. in bestehenden Tests) entfaellt diese Pruefung.

    Gibt zusaetzlich die Zeilenindizes zurueck, an denen eine neue Firma
    beginnt (fuer die Trennlinie zwischen den Bloecken), sowie die Indizes der
    verschachtelten Zeilen (muessen ueber alle 6 Spalten verschmolzen werden,
    da die Firma-Tabelle selbst schon alle 6 Spalten abbildet)."""
    zeilen = [[Paragraph(s, _STIL_KOPFZELLE) for s in _TABELLEN_SPALTEN]]
    gruppengrenzen = []
    verschachtelte_zeilen = []

    for gruppe in _gruppiere_fuer_export(kontakte, reihenfolge, ausgeblendet):
        for firmen_gruppe in gruppe["firmen"]:
            firma = firmen_gruppe["firma"]
            alle_kontakte = firmen_gruppe["kontakte"]
            bkp_zelle = Paragraph(_bkp_zellen_text(gruppe["funktion"], spaltenbreiten[0] if spaltenbreiten else None), _STIL_ZELLE) if gruppe["funktion"] else ""
            block_zeilen = _firmengruppen_zeilen(
                firma, alle_kontakte, privates_telefon_zeigen, private_email_zeigen, privatadresse_zeigen, bkp_zelle,
            )
            gruppengrenzen.append(len(zeilen))

            innere = None
            if firma and len(block_zeilen) > 1 and spaltenbreiten:
                innere = Table(block_zeilen, colWidths=spaltenbreiten)
                innere.setStyle(_INNERE_TABELLEN_STIL)
                if max_block_hoehe is not None:
                    _, innere_hoehe = innere.wrap(sum(spaltenbreiten), 0xFFFFFF)
                    if innere_hoehe > max_block_hoehe:
                        innere = None  # passt auf keine Seite - lose Zeilen statt Absturz
            if innere is not None:
                verschachtelte_zeilen.append(len(zeilen))
                zeilen.append([innere, "", "", "", "", ""])
            else:
                zeilen.extend(block_zeilen)
    return zeilen, gruppengrenzen, verschachtelte_zeilen


def kontakte_pdf(
    ordner_name: str, kontakte: list[dict], firmenname: str = "", logo_pfad: str = "",
    privates_telefon_zeigen: bool = False, private_email_zeigen: bool = False, privatadresse_zeigen: bool = False,
    reihenfolge: "dict | None" = None, ausgeblendet: "list | None" = None,
) -> bytes:
    """firmenname/logo_pfad sowie die drei zeige_*-Flags kommen aus den
    Einstellungen (web/export.py). Firmenname/Logo/Datum erscheinen auf jeder
    Seite oben/unten (Firmenname mittig, Logo rechts). Standardmaessig werden
    nur geschaeftliche Kontaktdaten gezeigt (Mobil-/Privat-Nummern, private
    E-Mail und Heimadresse sind Opt-in) - so bleibt der Export kompakt, auch
    wenn im Bestand teils private Daten hinterlegt sind. Der Ordnername bleibt
    der alleinige Titel der Liste (z.B. Projektname) - andere Ordner, denen
    ein Kontakt sonst noch angehoert, werden nirgends aufgefuehrt."""
    puffer = io.BytesIO()
    doc = SimpleDocTemplate(
        puffer, pagesize=landscape(A4),
        topMargin=28 * mm, bottomMargin=16 * mm, leftMargin=_RAND, rightMargin=_RAND,
        title=f"Rubrica – {ordner_name}",
    )
    elemente = [Paragraph(escape(ordner_name), _STIL_TITEL)]

    if kontakte:
        spaltenbreiten = [doc.width * anteil for anteil in _SPALTEN_ANTEILE]
        zeilen, gruppengrenzen, verschachtelte_zeilen = _tabellenzeilen(
            kontakte, privates_telefon_zeigen, private_email_zeigen, privatadresse_zeigen, spaltenbreiten,
            max_block_hoehe=doc.height, reihenfolge=reihenfolge, ausgeblendet=ausgeblendet,
        )
        tabelle = Table(zeilen, colWidths=spaltenbreiten, repeatRows=1)
        stil = [
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2f3437")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]
        # Eine duenne Trennlinie zwischen den Firmen-/BKP-Bloecken statt eines
        # vollen Gitternetzes (Nutzer-Vorgabe: "zwischen jeder BKP eine Linie") -
        # keine Linien zwischen den Mitarbeiter-Zeilen derselben Firma.
        for zeilenindex in gruppengrenzen:
            stil.append(("LINEABOVE", (0, zeilenindex), (-1, zeilenindex), 0.5, colors.HexColor("#bbbbbb")))
        # Verschachtelte Firma-Zeilen tragen die volle 6-Spalten-Tabelle bereits in
        # der ersten Zelle - ueber alle Spalten verschmelzen und die Aussen-
        # Polsterung fuer genau diese Zeile aufheben (die innere Tabelle bringt
        # ihre eigene mit), sonst verschiebt sich die BKP-Spalte gegenueber den
        # nicht-verschachtelten Zeilen um die doppelte Polsterung.
        for zeilenindex in verschachtelte_zeilen:
            stil.append(("SPAN", (0, zeilenindex), (-1, zeilenindex)))
            for eigenschaft in ("LEFTPADDING", "RIGHTPADDING", "TOPPADDING", "BOTTOMPADDING"):
                stil.append((eigenschaft, (0, zeilenindex), (-1, zeilenindex), 0))
        tabelle.setStyle(TableStyle(stil))
        elemente.append(tabelle)
    else:
        elemente.append(Paragraph("Dieser Ordner enthält keine Kontakte.", _STIL_ZELLE))

    zeichnen = _kopf_zeichner(firmenname, logo_pfad, ordner_name)
    doc.build(elemente, onFirstPage=zeichnen, onLaterPages=zeichnen, canvasmaker=_NumberedCanvas)
    return puffer.getvalue()
