from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from config import settings


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _schweizer_telefonformat(nummer: str) -> str:
    """Normalisiert eine mit fuehrender 0 eingegebene Nummer (z.B. "079 123 45 67")
    auf das internationale Format mit Schweizer Landesvorwahl ("+41 79 123 45 67") -
    99% der Kontakte sind Schweizer Nummern (Nutzer-Vorgabe), Freitext-Eingabe ohne
    Vorwahl waere sonst der Normalfall. Bereits internationale Nummern (+.../00...)
    und Eingaben ohne fuehrende 0 (z.B. interne Kurzwahlen) bleiben unveraendert."""
    n = (nummer or "").strip()
    if not n or n.startswith("+") or n.startswith("00"):
        return n
    ziffern = re.sub(r"\D", "", n)
    if not ziffern.startswith("0") or len(ziffern) < 2:
        return n
    rest = ziffern[1:]
    if len(rest) == 9:
        return "+41 " + " ".join([rest[0:2], rest[2:5], rest[5:7], rest[7:9]])
    return "+41 " + rest


def _vergleichsform(text: str) -> str:
    """Kleingeschrieben, Mehrfach-Leerzeichen zusammengezogen - fuer den Vergleich,
    nie fuer die Anzeige. "Musterstrasse 1" und "musterstrasse  1" sind dieselbe
    Adresse und duerfen beim Zusammenfuehren nicht zweimal entstehen."""
    return " ".join((text or "").split()).lower()


def _nur_ziffern(nummer: str) -> str:
    return re.sub(r"\D", "", nummer or "")


def _nach_typ_reihenfolge_sortiert(rows: list[dict], reihenfolge: list[str]) -> list[dict]:
    """Sortiert Eintraege (Telefon/E-Mail/...) nach der in den Einstellungen
    konfigurierten Kategorie-Reihenfolge statt nach Eingabe-/DB-Reihenfolge -
    das ist dieselbe Reihenfolge, in der das Kontaktformular die Typen im
    Dropdown anbietet (Nutzer-Vorgabe: Liste soll "aufsteigend" sein, nicht
    zufaellig je nachdem, welcher Typ zuerst eingegeben wurde). Unbekannte
    Typen (z.B. inzwischen aus den Einstellungen entfernte) landen am Ende,
    Eintraege mit gleichem Typ behalten ihre bisherige Reihenfolge (id).
    """
    rang = {typ: i for i, typ in enumerate(reihenfolge)}
    return sorted(rows, key=lambda r: (rang.get(r["typ"], len(reihenfolge)), r["id"]))


def _kontakt_row_to_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    kontakt = dict(row)
    kontakt["telefonnummern"] = _nach_typ_reihenfolge_sortiert([
        dict(r) for r in conn.execute(
            "SELECT id, typ, nummer FROM telefonnummern WHERE kontakt_id = ? ORDER BY id", (row["id"],)
        )
    ], settings.telefon_typen())
    kontakt["emails"] = [
        dict(r) for r in conn.execute(
            "SELECT id, typ, email FROM emails WHERE kontakt_id = ? ORDER BY id", (row["id"],)
        )
    ]
    kontakt["adressen"] = [
        dict(r) for r in conn.execute(
            "SELECT id, typ, strasse, plz, ort, region, land FROM adressen WHERE kontakt_id = ? ORDER BY id",
            (row["id"],),
        )
    ]
    kontakt["urls"] = [
        dict(r) for r in conn.execute(
            "SELECT id, typ, url FROM urls WHERE kontakt_id = ? ORDER BY id", (row["id"],)
        )
    ]
    kontakt["projekte"] = [
        dict(r) for r in conn.execute(
            """SELECT p.id, p.name FROM projekte p
               JOIN kontakte_projekte kp ON kp.projekt_id = p.id
               WHERE kp.kontakt_id = ? ORDER BY p.name""",
            (row["id"],),
        )
    ]
    # Voreinstellung (projekt_id IS NULL) - die projektspezifische Zuweisung
    # (projekt_id gesetzt) kommt erst in einer Folgeversion dazu, siehe
    # db/migrations.py::2026-08-14_kontakt_funktionen. Loest kontakte.kategorie/
    # rolle ab (Nutzer-Vorgabe: mehrere Funktion/Rolle-PAARE statt je einem
    # einzelnen Wert) - die alten Spalten werden nicht mehr gelesen.
    kontakt["funktionen"] = [
        dict(r) for r in conn.execute(
            "SELECT id, funktion, rolle FROM kontakt_funktionen "
            "WHERE kontakt_id = ? AND projekt_id IS NULL ORDER BY id",
            (row["id"],),
        )
    ]
    # Projektspezifische Paare (projekt_id gesetzt): gelten im jeweiligen Ordner statt der
    # Voreinstellung (Export PDF/CSV, Organigramm) - siehe wende_projektfunktionen_an.
    kontakt["projekt_funktionen"] = [
        dict(r) for r in conn.execute(
            """SELECT kf.id, kf.projekt_id, p.name AS projekt_name, kf.funktion, kf.rolle
               FROM kontakt_funktionen kf JOIN projekte p ON p.id = kf.projekt_id
               WHERE kf.kontakt_id = ? ORDER BY p.name, kf.id""",
            (row["id"],),
        )
    ]
    return kontakt


def wende_projektfunktionen_an(kontakte: list[dict], projekt_id: "int | None") -> list[dict]:
    """Ersetzt bei jedem Kontakt die Voreinstellungs-Funktionen durch die projektspezifischen
    des Ordners, falls dort welche hinterlegt sind (sonst bleibt die Voreinstellung). Fuer den
    Export eines einzelnen Ordners; ohne Ordner ("Alle Kontakte") aendert sich nichts."""
    if not projekt_id:
        return kontakte
    ergebnis = []
    for k in kontakte:
        paare = [{"funktion": f["funktion"], "rolle": f["rolle"]}
                 for f in k.get("projekt_funktionen", []) if f["projekt_id"] == projekt_id]
        if paare:
            k = dict(k)
            k["funktionen"] = paare
        ergebnis.append(k)
    return ergebnis


def _replace_projekt_funktionen(conn: sqlite3.Connection, kontakt_id: int, eintraege: list[dict]) -> None:
    """Ersetzt ALLE projektspezifischen Paare eines Kontakts (Kontaktformular: Bereich
    «Projektspezifische Funktion»). Eintraege ohne Funktion oder ohne gueltigen Ordner entfallen."""
    conn.execute("DELETE FROM kontakt_funktionen WHERE kontakt_id = ? AND projekt_id IS NOT NULL", (kontakt_id,))
    for e in eintraege:
        funktion = (e.get("funktion") or "").strip()
        try:
            pid = int(e.get("projekt_id"))
        except (TypeError, ValueError):
            continue
        if not funktion or conn.execute("SELECT 1 FROM projekte WHERE id = ?", (pid,)).fetchone() is None:
            continue
        conn.execute(
            "INSERT INTO kontakt_funktionen (kontakt_id, projekt_id, funktion, rolle) VALUES (?, ?, ?, ?)",
            (kontakt_id, pid, funktion, (e.get("rolle") or "").strip()))


def list_kontakte(conn: sqlite3.Connection, suche: str = "", projekt_id: int | None = None,
                   kategorie: str = "") -> list[dict]:
    sql = "SELECT DISTINCT k.* FROM kontakte k"
    joins = []
    where = []
    params: list = []

    if projekt_id:
        joins.append("JOIN kontakte_projekte kp ON kp.kontakt_id = k.id")
        where.append("kp.projekt_id = ?")
        params.append(projekt_id)

    if suche:
        # Pro Wort eine eigene, UND-verknuepfte Klausel statt eines einzelnen LIKE
        # ueber den ganzen Suchstring - sonst faende "Anna Muster" nie etwas,
        # da Vor- und Nachname in getrennten Spalten stehen (Wortreihenfolge ist
        # dadurch auch egal, "Muster Anna" findet denselben Kontakt).
        for wort in suche.split():
            where.append("(k.vorname LIKE ? OR k.nachname LIKE ? OR k.firma LIKE ?)")
            like = f"%{wort}%"
            params.extend([like, like, like])

    if kategorie:
        where.append(
            "EXISTS (SELECT 1 FROM kontakt_funktionen kf "
            "WHERE kf.kontakt_id = k.id AND kf.projekt_id IS NULL AND kf.funktion = ?)"
        )
        params.append(kategorie)

    if joins:
        sql += " " + " ".join(joins)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY k.nachname, k.vorname"

    rows = conn.execute(sql, params).fetchall()
    return [_kontakt_row_to_dict(conn, r) for r in rows]


def get_kontakt(conn: sqlite3.Connection, kontakt_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM kontakte WHERE id = ?", (kontakt_id,)).fetchone()
    if row is None:
        return None
    return _kontakt_row_to_dict(conn, row)


def kontakt_id_von_apple_uid(conn: sqlite3.Connection, apple_uid: str) -> "int | None":
    """Fuer kontakte_app_intake.py: findet einen bereits bestehenden Rubrica-Kontakt
    ueber seine stabile Apple-UID - genutzt beim Bestaetigen eines Ordner-Vorschlags,
    um dessen Mitgliederliste (Apple-UIDs) gegen bereits bekannte Kontakte aufzuloesen."""
    row = conn.execute("SELECT id FROM kontakte WHERE apple_uid = ? LIMIT 1", (apple_uid,)).fetchone()
    return row["id"] if row else None


def create_kontakt(conn: sqlite3.Connection, daten: dict) -> int:
    # kontakte.rolle/kategorie bewusst NICHT mehr befuellt (bleiben auf ihrem
    # Spalten-Default '') - Funktion/Rolle stehen als Paare in kontakt_funktionen,
    # siehe _replace_funktionen.
    with conn:
        cur = conn.execute(
            """INSERT INTO kontakte (vorname, nachname, firma, geburtstag, notizen, apple_uid)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                daten.get("vorname", ""), daten.get("nachname", ""),
                daten.get("firma", ""), daten.get("geburtstag", ""),
                daten.get("notizen", ""), daten.get("apple_uid") or None,
            ),
        )
        kontakt_id = cur.lastrowid
        _replace_telefonnummern(conn, kontakt_id, daten.get("telefonnummern", []))
        _replace_emails(conn, kontakt_id, daten.get("emails", []))
        _replace_adressen(conn, kontakt_id, daten.get("adressen", []))
        _replace_urls(conn, kontakt_id, daten.get("urls", []))
        _replace_funktionen(conn, kontakt_id, daten.get("funktionen", []))
    return kontakt_id


# Verlauf/Historie fuer Kontaktaenderungen (Nutzer-Anlass: eine in Kontakte.app
# korrigierte Adresse stand nach einem Voll-Sync-Lauf wieder auf dem alten Wert,
# ohne dass sich das irgendwo nachvollziehen liess). "funktionen" (Funktion/Rolle-
# Paare, siehe kontakt_funktionen) ist ein Listenfeld wie Telefon/E-Mail/Adresse/
# URL, kein Scalar mehr - ein Kontakt kann mehrere Paare gleichzeitig haben.
VERLAUF_SKALARFELDER = ("vorname", "nachname", "firma", "geburtstag", "notizen")
VERLAUF_LISTENFELDER = ("telefonnummern", "emails", "adressen", "urls", "funktionen")
VERLAUF_FELD_BESCHRIFTUNG = {
    "vorname": "Vorname", "nachname": "Nachname", "firma": "Firma", "geburtstag": "Geburtstag",
    "notizen": "Notizen",
    "telefonnummern": "Telefon", "emails": "E-Mail", "adressen": "Adresse", "urls": "Web",
    "funktionen": "Funktion/Rolle",
}
VERLAUF_QUELLE_BESCHRIFTUNG = {
    "bearbeitung": "Bearbeitet im Browser",
    "kontakte_app": "Übernommen aus Kontakte.app",
    "zusammenfuehrung": "Zusammengeführt",
    "wiederherstellung": "Wiederhergestellt",
}
VERLAUF_VERGLEICH_SCHLUESSEL = {
    "telefonnummern": lambda e: _nur_ziffern(e.get("nummer", "")),
    "emails": lambda e: _vergleichsform(e.get("email", "")),
    "adressen": lambda e: tuple(_vergleichsform(e.get(f, "")) for f in ("strasse", "plz", "ort")),
    "urls": lambda e: _vergleichsform(e.get("url", "")).rstrip("/"),
    "funktionen": lambda e: (_vergleichsform(e.get("funktion", "")), _vergleichsform(e.get("rolle", ""))),
}


def _verlauf_lesbar(feld: str, wert) -> str:
    """Formatiert einen Feldwert fuer die Anzeige im Verlauf - bei Listenfeldern
    inklusive Kategorie, sonst zeigten zwei Zeilen "Musterstrasse 1" links wie
    rechts denselben Text, obwohl sich nur die Kategorie geaendert hat."""
    if isinstance(wert, list):
        teile = []
        for eintrag in wert:
            if not isinstance(eintrag, dict):
                continue
            if "nummer" in eintrag:
                text = eintrag.get("nummer", "")
            elif "email" in eintrag:
                text = eintrag.get("email", "")
            elif "url" in eintrag:
                text = eintrag.get("url", "")
            elif "funktion" in eintrag:
                text = f"{eintrag.get('funktion', '')} ({eintrag['rolle']})" if eintrag.get("rolle") \
                    else eintrag.get("funktion", "")
                teile.append(text)
                continue
            else:
                text = " ".join(str(eintrag.get(f, "")) for f in ("strasse", "plz", "ort", "land")).strip()
            typ = (eintrag.get("typ") or "").strip()
            if typ and text:
                teile.append(f"{typ}: {text}")
            elif text:
                teile.append(text)
        return ", ".join(teile)
    return str(wert or "")


def _verlauf_unterschiede(vorher: dict, nachher: dict) -> dict:
    """Vergleicht zwei Kontakt-Dicts (siehe get_kontakt) und liefert nur die
    abweichenden Felder als {feld: (alter_wert, neuer_wert)}."""
    unterschiede = {}
    for feld in VERLAUF_SKALARFELDER:
        alt = vorher.get(feld) or ""
        neu = nachher.get(feld) or ""
        if _vergleichsform(alt) == _vergleichsform(neu):
            continue
        unterschiede[feld] = (alt, neu)
    for feld in VERLAUF_LISTENFELDER:
        alt = vorher.get(feld) or []
        neu = nachher.get(feld) or []
        schluessel = VERLAUF_VERGLEICH_SCHLUESSEL[feld]
        if sorted(schluessel(e) for e in alt) == sorted(schluessel(e) for e in neu):
            continue
        unterschiede[feld] = (alt, neu)
    return unterschiede


def protokolliere_aenderung(conn: sqlite3.Connection, kontakt_id: int, vorher: dict, nachher: dict,
                            quelle: str) -> None:
    """Haelt jede tatsaechliche Feldaenderung eines Speicherns fest (siehe
    update_kontakt) - Grundlage fuer die Verlaufsanzeige und das Wiederherstellen
    eines frueheren Stands. Ohne Unterschied wird kein Ereignis angelegt, ein
    Speichern ohne Aenderung erzeugt also keinen Verlaufseintrag."""
    unterschiede = _verlauf_unterschiede(vorher, nachher)
    if not unterschiede:
        return
    cur = conn.execute(
        "INSERT INTO kontakt_verlauf_ereignisse (kontakt_id, quelle) VALUES (?, ?)",
        (kontakt_id, quelle),
    )
    ereignis_id = cur.lastrowid
    for feld, (alt, neu) in unterschiede.items():
        conn.execute(
            """INSERT INTO kontakt_verlauf (ereignis_id, feld, alt_wert, neu_wert, alt_lesbar, neu_lesbar)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                ereignis_id, feld, json.dumps(alt, ensure_ascii=False), json.dumps(neu, ensure_ascii=False),
                _verlauf_lesbar(feld, alt), _verlauf_lesbar(feld, neu),
            ),
        )


def kontakt_verlauf(conn: sqlite3.Connection, kontakt_id: int, limit: int = 50) -> list:
    """Verlauf eines Kontakts, neuestes Ereignis zuerst - fuer die Anzeige (nur
    lesbarer Text, siehe verlauf_ereignis fuer die strukturierten Werte)."""
    ereignisse = conn.execute(
        "SELECT * FROM kontakt_verlauf_ereignisse WHERE kontakt_id = ? "
        "ORDER BY created_at DESC, id DESC LIMIT ?",
        (kontakt_id, limit),
    ).fetchall()
    ergebnis = []
    for e in ereignisse:
        felder = conn.execute(
            "SELECT feld, alt_lesbar, neu_lesbar FROM kontakt_verlauf WHERE ereignis_id = ? ORDER BY id",
            (e["id"],),
        ).fetchall()
        ergebnis.append({
            "id": e["id"], "created_at": e["created_at"], "quelle": e["quelle"],
            "quelle_lesbar": VERLAUF_QUELLE_BESCHRIFTUNG.get(e["quelle"], e["quelle"]),
            "felder": [
                {"feld": f["feld"], "feld_lesbar": VERLAUF_FELD_BESCHRIFTUNG.get(f["feld"], f["feld"]),
                 "alt": f["alt_lesbar"], "neu": f["neu_lesbar"]}
                for f in felder
            ],
        })
    return ergebnis


def globaler_verlauf(conn: sqlite3.Connection, limit: int = 200) -> list:
    """Verlauf ueber ALLE Kontakte hinweg, neuestes Ereignis zuerst - Nutzer-Anlass:
    "ich brauche nur eine globale liste. ich will ueber alles sehen was geaendert
    wurde. nicht jeden einzelnen kontakt anwaehlen". Kein Datum-/Kontaktfilter in
    dieser ersten Version - bei taeglicher Nutzung reichen die letzten `limit`
    Ereignisse, um zu sehen, was sich kuerzlich getan hat. Kontakte, die
    zwischenzeitlich geloescht wurden, fallen automatisch heraus (ON DELETE CASCADE
    auf kontakt_verlauf_ereignisse.kontakt_id) - ihr Verlauf ergibt ohne den
    Kontakt selbst ohnehin keinen Ansatzpunkt zum Nachschauen oder Wiederherstellen."""
    ereignisse = conn.execute(
        "SELECT e.*, k.vorname, k.nachname, k.firma FROM kontakt_verlauf_ereignisse e "
        "JOIN kontakte k ON k.id = e.kontakt_id "
        "ORDER BY e.created_at DESC, e.id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    ergebnis = []
    for e in ereignisse:
        felder = conn.execute(
            "SELECT feld, alt_lesbar, neu_lesbar FROM kontakt_verlauf WHERE ereignis_id = ? ORDER BY id",
            (e["id"],),
        ).fetchall()
        ergebnis.append({
            "id": e["id"], "kontakt_id": e["kontakt_id"],
            "kontakt_name": (f"{e['vorname']} {e['nachname']}".strip() or e["firma"] or "(ohne Namen)"),
            "created_at": e["created_at"], "quelle": e["quelle"],
            "quelle_lesbar": VERLAUF_QUELLE_BESCHRIFTUNG.get(e["quelle"], e["quelle"]),
            "felder": [
                {"feld": f["feld"], "feld_lesbar": VERLAUF_FELD_BESCHRIFTUNG.get(f["feld"], f["feld"]),
                 "alt": f["alt_lesbar"], "neu": f["neu_lesbar"]}
                for f in felder
            ],
        })
    return ergebnis


def verlauf_ereignis(conn: sqlite3.Connection, ereignis_id: int) -> "dict | None":
    """Ein einzelnes Verlauf-Ereignis mit den STRUKTURIERTEN Werten (nicht nur dem
    lesbaren Text) - Grundlage fuers Wiederherstellen, das die alten Werte
    tatsaechlich zurueckschreiben muss."""
    e = conn.execute("SELECT * FROM kontakt_verlauf_ereignisse WHERE id = ?", (ereignis_id,)).fetchone()
    if e is None:
        return None
    felder = conn.execute(
        "SELECT feld, alt_wert, neu_wert FROM kontakt_verlauf WHERE ereignis_id = ? ORDER BY id",
        (ereignis_id,),
    ).fetchall()
    return {
        "id": e["id"], "kontakt_id": e["kontakt_id"], "created_at": e["created_at"], "quelle": e["quelle"],
        "felder": [
            {
                "feld": f["feld"],
                "alt_wert": json.loads(f["alt_wert"]) if f["alt_wert"] is not None else None,
                "neu_wert": json.loads(f["neu_wert"]) if f["neu_wert"] is not None else None,
            }
            for f in felder
        ],
    }


def update_kontakt(conn: sqlite3.Connection, kontakt_id: int, daten: dict, quelle: str = "bearbeitung") -> None:
    """`quelle` beschriftet den Verlauf-Eintrag (siehe protokolliere_aenderung) -
    Standard "bearbeitung" fuer den direkten Bearbeiten-Weg, abweichend gesetzt von
    Aufrufern, die ueber einen Vorschlag oder eine Wiederherstellung hierherkommen."""
    vorher = get_kontakt(conn, kontakt_id)
    with conn:
        conn.execute(
            """UPDATE kontakte SET vorname = ?, nachname = ?, firma = ?,
               geburtstag = ?, notizen = ?, updated_at = ? WHERE id = ?""",
            (
                daten.get("vorname", ""), daten.get("nachname", ""),
                daten.get("firma", ""), daten.get("geburtstag", ""),
                daten.get("notizen", ""), _now(), kontakt_id,
            ),
        )
        _replace_telefonnummern(conn, kontakt_id, daten.get("telefonnummern", []))
        _replace_emails(conn, kontakt_id, daten.get("emails", []))
        _replace_adressen(conn, kontakt_id, daten.get("adressen", []))
        _replace_urls(conn, kontakt_id, daten.get("urls", []))
        _replace_funktionen(conn, kontakt_id, daten.get("funktionen", []))
        if "projekt_funktionen" in daten:
            _replace_projekt_funktionen(conn, kontakt_id, daten["projekt_funktionen"])
        if vorher is not None:
            protokolliere_aenderung(conn, kontakt_id, vorher, daten, quelle)


# "rolle"/"kategorie" bewusst NICHT mehr hier drin - Funktion/Rolle sind seit
# kontakt_funktionen ein Paar, kein einzelner Scalar-Wert mehr (siehe
# bulk_funktion_rolle_setzen unten fuer den Sammel-Bearbeiten-Weg dafuer).
_ERLAUBTE_MEHRFACHFELDER = {"vorname", "nachname", "firma", "notizen"}


def update_kontakt_felder(conn: sqlite3.Connection, kontakt_id: int, felder: dict) -> None:
    """Partielles Update nur der uebergebenen Scalar-Spalten - fasst (anders als
    update_kontakt) Telefonnummern/E-Mails/Adressen/URLs nicht an. Fuer das
    Sammel-Bearbeiten mehrerer ausgewaehlter Kontakte."""
    spalten = [f for f in felder if f in _ERLAUBTE_MEHRFACHFELDER]
    if not spalten:
        return
    zuweisungen = ", ".join(f"{spalte} = ?" for spalte in spalten)
    werte = [felder[spalte] for spalte in spalten]
    with conn:
        conn.execute(
            f"UPDATE kontakte SET {zuweisungen}, updated_at = ? WHERE id = ?",
            (*werte, _now(), kontakt_id),
        )


def bulk_funktion_rolle_setzen(conn: sqlite3.Connection, kontakt_id: int, funktion: str, rolle: str) -> None:
    """Sammel-Bearbeiten-Gegenstueck zu update_kontakt_felder fuer Funktion/Rolle:
    ersetzt die Voreinstellung durch GENAU EIN Paar. Anders als beim einzelnen
    Bearbeiten (dort volle Paar-Liste aus dem Formular) gibt es im Sammel-Dialog nur
    ein Eingabefeldpaar fuer beliebig viele ausgewaehlte Kontakte - mehrere
    bestehende Paare liessen sich dort ohnehin nicht sinnvoll einzeln benennen.
    Eigenes with conn: noetig (anders als bei update_kontakt/create_kontakt, wo
    _replace_funktionen im with-Block des Aufrufers laeuft) - ohne das blieb der
    letzte Kontakt einer Sammel-Bearbeiten-Auswahl unbestaetigt und ging beim
    Schliessen der Verbindung wieder verloren (nur zufaellig durch den naechsten
    Kontakt in der Schleife "mitbestaetigt", der letzte Kontakt hat aber keinen
    Nachfolger mehr)."""
    with conn:
        _replace_funktionen(conn, kontakt_id, [{"funktion": funktion, "rolle": rolle}] if funktion else [])


_KATEGORIE_TABELLEN = {"telefon": "telefonnummern", "email": "emails", "adresse": "adressen"}


def kategorie_umstellen(conn: sqlite3.Connection, feld: str, kontakt_id: int, von: str, nach: str) -> None:
    """Stellt bei einem Kontakt alle Telefonnummern/E-Mails einer Kategorie
    (Direkt/Privat/Allgemein) auf eine andere um - fuer das Sammel-Bearbeiten
    mehrerer ausgewaehlter Kontakte, ohne die Werte selbst anzufassen (siehe
    docs/konzept.md: variable Anzahl Eintraege je Kontakt macht ein
    positionsbasiertes Bearbeiten der Werte selbst nicht sinnvoll)."""
    tabelle = _KATEGORIE_TABELLEN.get(feld)
    if not tabelle or not von or not nach:
        return
    with conn:
        conn.execute(f"UPDATE {tabelle} SET typ = ? WHERE kontakt_id = ? AND typ = ?", (nach, kontakt_id, von))


def kategorie_werte_uebersicht(conn: sqlite3.Connection, feld: str) -> list[dict]:
    """Alle tatsaechlich vergebenen Telefon-/E-Mail-Kategorien mit Anzahl Eintraege
    und betroffener Kontakte - Grundlage fuer die Kategorie-Verwaltung: zeigt, was
    eine Umbenennung anfassen wuerde und welche Werte im Bestand stehen, die gar
    nicht (mehr) zur konfigurierten Auswahl gehoeren."""
    tabelle = _KATEGORIE_TABELLEN.get(feld)
    if not tabelle:
        return []
    rows = conn.execute(
        f"SELECT typ AS wert, COUNT(*) AS anzahl, COUNT(DISTINCT kontakt_id) AS kontakte "
        f"FROM {tabelle} WHERE typ != '' GROUP BY typ ORDER BY typ COLLATE NOCASE"
    ).fetchall()
    return [dict(r) for r in rows]


def kategorie_global_umbenennen(conn: sqlite3.Connection, feld: str, alter_wert: str, neuer_wert: str) -> list[int]:
    """Benennt eine Telefon-/E-Mail-Kategorie im gesamten Bestand um. Ein bereits
    bestehender `neuer_wert` fuehrt die Eintraege zusammen (so raeumt man einen
    Ausreisser in eine der regulaeren Kategorien ein). Ein leerer `neuer_wert` ist
    bewusst wirkungslos - eine Nummer ohne Kategorie gibt es nicht. Gibt die
    betroffenen kontakt_ids zurueck, damit der Aufrufer sie neu pushen kann (die
    Kategorie steht als TYPE= in der vCard, siehe sync/radicale.py)."""
    tabelle = _KATEGORIE_TABELLEN.get(feld)
    if not tabelle or not alter_wert or not neuer_wert or alter_wert == neuer_wert:
        return []
    betroffene = [
        r["kontakt_id"] for r in conn.execute(
            f"SELECT DISTINCT kontakt_id FROM {tabelle} WHERE typ = ?", (alter_wert,)
        )
    ]
    if not betroffene:
        return []
    with conn:
        conn.execute(f"UPDATE {tabelle} SET typ = ? WHERE typ = ?", (neuer_wert, alter_wert))
    return betroffene


# "kategorie" (= Funktion, UI-Label) zeigt weiterhin auf die Spalte "funktion" -
# der Name der Tabellenspalte selbst heisst funktion, um sie von der Funktion/
# Rolle-PAARUNG als Ganzes zu unterscheiden. Seit kontakt_funktionen (siehe
# db/migrations.py) keine Spalte auf `kontakte` mehr, sondern auf der neuen
# Paar-Tabelle - ein Kontakt kann jetzt mehrere Funktion/Rolle-Paare haben.
_FELD_SPALTEN = {"kategorie": "funktion", "rolle": "rolle"}


def feld_werte_uebersicht(conn: sqlite3.Connection, feld: str) -> list[dict]:
    """Listet alle verwendeten Werte eines Funktion-/Rolle-Felds mit Anzahl
    betroffener Kontakte - Grundlage fuer die Verwaltungsseite (Tippfehler
    korrigieren, global umbenennen, loeschen+neu zuweisen)."""
    spalte = _FELD_SPALTEN.get(feld)
    if not spalte:
        return []
    rows = conn.execute(
        f"SELECT {spalte} AS wert, COUNT(DISTINCT kontakt_id) AS anzahl FROM kontakt_funktionen "
        f"WHERE {spalte} != '' GROUP BY {spalte} ORDER BY {spalte} COLLATE NOCASE"
    ).fetchall()
    return [dict(r) for r in rows]


def feld_wert_umbenennen(conn: sqlite3.Connection, feld: str, alter_wert: str, neuer_wert: str) -> list[int]:
    """Aendert einen Funktion-/Rolle-Wert bei ALLEN betroffenen Paaren auf einmal
    (ueber alle Geltungsbereiche - Voreinstellung wie spaeter auch projektspezifisch).
    Ein leerer `neuer_wert` entfernt bei "rolle" nur die Rolle (Funktion bleibt, Rolle
    ist optional) - bei "kategorie" (Funktion) waere das Paar danach ohne Funktion
    sinnlos, die Zeile faellt dann ganz weg (siehe _replace_funktionen). Ein bereits
    bestehender `neuer_wert` fuehrt Paare effektiv zusammen (z.B. beim Loeschen eines
    doppelten/falsch geschriebenen Werts). Gibt die betroffenen kontakt_ids zurueck,
    damit der Aufrufer sie erneut zu Radicale pushen kann."""
    spalte = _FELD_SPALTEN.get(feld)
    if not spalte or not alter_wert or alter_wert == neuer_wert:
        return []
    betroffene = sorted({
        r["kontakt_id"] for r in conn.execute(
            f"SELECT DISTINCT kontakt_id FROM kontakt_funktionen WHERE {spalte} = ?", (alter_wert,)
        )
    })
    if not betroffene:
        return []
    with conn:
        if spalte == "funktion" and not neuer_wert:
            conn.execute("DELETE FROM kontakt_funktionen WHERE funktion = ?", (alter_wert,))
        else:
            conn.execute(f"UPDATE kontakt_funktionen SET {spalte} = ? WHERE {spalte} = ?", (neuer_wert, alter_wert))
    return betroffene


def merge_kontakt(conn: sqlite3.Connection, kontakt_id: int, daten: dict) -> None:
    """Wie update_kontakt, aber fuer Vorschlaege: leere Felder ueberschreiben nichts,
    Telefonnummern/E-Mails/Adressen/URLs werden ergaenzt statt ersetzt (kein Datenverlust bei Dedup).
    Notizen werden angehaengt statt ersetzt, falls beide Seiten Text enthalten."""
    bestehend = get_kontakt(conn, kontakt_id)
    if bestehend is None:
        return

    neue_notizen = daten.get("notizen", "").strip()
    if neue_notizen and bestehend["notizen"] and neue_notizen != bestehend["notizen"]:
        notizen = bestehend["notizen"] + "\n---\n" + neue_notizen
    else:
        notizen = neue_notizen or bestehend["notizen"]

    with conn:
        conn.execute(
            """UPDATE kontakte SET vorname = ?, nachname = ?, firma = ?,
               geburtstag = ?, notizen = ?, apple_uid = ?, updated_at = ? WHERE id = ?""",
            (
                # Der NAME des bestehenden Kontakts gewinnt - anders als bei den
                # uebrigen Feldern. Ein Merge entsteht aus einem Duplikat-VERDACHT,
                # und der genuegt schon bei einer gemeinsamen Zentralennummer. Gewann
                # der Name aus dem Vorschlag, wurde beim Uebernehmen eines Vorschlags
                # fuer einen Kollegen derselben Firma stillschweigend der bestehende
                # Kontakt umbenannt - die urspruengliche Person war damit weg
                # (Nutzer-Meldung; dabei gingen mehrere Kontakte verloren). Ein
                # namenloser Firmeneintrag bekommt weiterhin den Namen aus dem
                # Vorschlag.
                bestehend["vorname"] or daten.get("vorname") or "",
                bestehend["nachname"] or daten.get("nachname") or "",
                bestehend["firma"] or daten.get("firma") or "",
                # Wie apple_uid: einmal gesetzt bleibt der bestehende Geburtstag
                # erhalten, ein Vorschlag fuellt ihn nur, wenn er noch leer ist.
                bestehend.get("geburtstag") or daten.get("geburtstag") or "",
                notizen,
                # Einmal gesetzte apple_uid bleibt erhalten (verlaesslicher Wiedererkennungs-
                # Anker) - wird nur befuellt, wenn der bestehende Kontakt noch keine hat.
                bestehend.get("apple_uid") or daten.get("apple_uid") or None,
                _now(), kontakt_id,
            ),
        )
        # Funktion/Rolle-Paare wie Telefon/E-Mail/Adresse/URL: ergaenzen statt
        # ersetzen, ein bereits vorhandenes Paar (Funktion UND Rolle gleich) kommt
        # nicht doppelt hinein.
        bestehende_funktionen = {
            (_vergleichsform(f["funktion"]), _vergleichsform(f["rolle"])) for f in bestehend["funktionen"]
        }
        for f in daten.get("funktionen", []):
            schluessel = (_vergleichsform(f.get("funktion", "")), _vergleichsform(f.get("rolle", "")))
            if f.get("funktion", "").strip() and schluessel not in bestehende_funktionen:
                conn.execute(
                    "INSERT INTO kontakt_funktionen (kontakt_id, projekt_id, funktion, rolle) VALUES (?, NULL, ?, ?)",
                    (kontakt_id, f["funktion"].strip(), f.get("rolle", "").strip()),
                )
        # Vergleich bewusst unempfindlich gegen Schreibweise: der Vorschlag kommt
        # aus einer anderen Quelle und schreibt dieselbe Angabe oft anders. Sonst
        # steht nach dem Zusammenfuehren dieselbe Adresse zweimal da, einmal gross
        # und einmal klein geschrieben (Nutzer-Meldung).
        bestehende_nummern = {_nur_ziffern(t["nummer"]) for t in bestehend["telefonnummern"]}
        for tel in daten.get("telefonnummern", []):
            if tel.get("nummer") and _nur_ziffern(tel["nummer"]) not in bestehende_nummern:
                conn.execute(
                    "INSERT INTO telefonnummern (kontakt_id, typ, nummer) VALUES (?, ?, ?)",
                    (kontakt_id, tel.get("typ", "mobil"), _schweizer_telefonformat(tel["nummer"])),
                )
        bestehende_mails = {_vergleichsform(e["email"]) for e in bestehend["emails"]}
        for mail in daten.get("emails", []):
            if mail.get("email") and _vergleichsform(mail["email"]) not in bestehende_mails:
                conn.execute(
                    "INSERT INTO emails (kontakt_id, typ, email) VALUES (?, ?, ?)",
                    (kontakt_id, mail.get("typ", "arbeit"), mail["email"]),
                )
        bestehende_adressen = {
            tuple(_vergleichsform(a[f]) for f in ("strasse", "plz", "ort"))
            for a in bestehend["adressen"]
        }
        for adr in daten.get("adressen", []):
            schluessel = tuple(_vergleichsform(adr.get(f, "")) for f in ("strasse", "plz", "ort"))
            if any(schluessel) and schluessel not in bestehende_adressen:
                conn.execute(
                    """INSERT INTO adressen (kontakt_id, typ, strasse, plz, ort, region, land)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (kontakt_id, adr.get("typ", "arbeit"), adr.get("strasse", ""),
                     adr.get("plz", ""), adr.get("ort", ""), adr.get("region", ""), adr.get("land", "")),
                )
        bestehende_urls = {_vergleichsform(u["url"]).rstrip("/") for u in bestehend["urls"]}
        for u in daten.get("urls", []):
            if u.get("url") and _vergleichsform(u["url"]).rstrip("/") not in bestehende_urls:
                conn.execute(
                    "INSERT INTO urls (kontakt_id, typ, url) VALUES (?, ?, ?)",
                    (kontakt_id, u.get("typ", "homepage"), u["url"]),
                )


def delete_kontakt(conn: sqlite3.Connection, kontakt_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM kontakte WHERE id = ?", (kontakt_id,))


def delete_alle_kontakte(conn: sqlite3.Connection) -> int:
    """Loescht ALLE Kontakte (fuer einen sauberen Neustart vor einem erneuten Import,
    siehe web/settings.py) - telefonnummern/emails/adressen/urls/kontakte_projekte sowie
    darauf verweisende vorschlaege-Eintraege werden per ON DELETE CASCADE automatisch mit
    entfernt. Ordner (projekte) bleiben bewusst erhalten. Gibt die Anzahl geloeschter
    Kontakte zurueck."""
    with conn:
        anzahl = conn.execute("SELECT COUNT(*) FROM kontakte").fetchone()[0]
        conn.execute("DELETE FROM kontakte")
    return anzahl


def _replace_telefonnummern(conn: sqlite3.Connection, kontakt_id: int, nummern: list[dict]) -> None:
    conn.execute("DELETE FROM telefonnummern WHERE kontakt_id = ?", (kontakt_id,))
    for tel in nummern:
        if tel.get("nummer"):
            conn.execute(
                "INSERT INTO telefonnummern (kontakt_id, typ, nummer) VALUES (?, ?, ?)",
                (kontakt_id, tel.get("typ", "mobil"), _schweizer_telefonformat(tel["nummer"])),
            )


def _replace_emails(conn: sqlite3.Connection, kontakt_id: int, mails: list[dict]) -> None:
    conn.execute("DELETE FROM emails WHERE kontakt_id = ?", (kontakt_id,))
    for mail in mails:
        if mail.get("email"):
            conn.execute(
                "INSERT INTO emails (kontakt_id, typ, email) VALUES (?, ?, ?)",
                (kontakt_id, mail.get("typ", "arbeit"), mail["email"]),
            )


def _replace_adressen(conn: sqlite3.Connection, kontakt_id: int, adressen: list[dict]) -> None:
    conn.execute("DELETE FROM adressen WHERE kontakt_id = ?", (kontakt_id,))
    for adr in adressen:
        if any(adr.get(f) for f in ("strasse", "plz", "ort")):
            conn.execute(
                """INSERT INTO adressen (kontakt_id, typ, strasse, plz, ort, region, land)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (kontakt_id, adr.get("typ", "arbeit"), adr.get("strasse", ""),
                 adr.get("plz", ""), adr.get("ort", ""), adr.get("region", ""), adr.get("land", "")),
            )


def _replace_urls(conn: sqlite3.Connection, kontakt_id: int, urls: list[dict]) -> None:
    conn.execute("DELETE FROM urls WHERE kontakt_id = ?", (kontakt_id,))
    for u in urls:
        if u.get("url"):
            conn.execute(
                "INSERT INTO urls (kontakt_id, typ, url) VALUES (?, ?, ?)",
                (kontakt_id, u.get("typ", "homepage"), u["url"]),
            )


def _replace_funktionen(conn: sqlite3.Connection, kontakt_id: int, funktionen: list[dict],
                         projekt_id: "int | None" = None) -> None:
    """Ersetzt die Funktion/Rolle-Paare eines Kontakts fuer einen Geltungsbereich
    (projekt_id NULL = Voreinstellung). Ein Paar ohne Funktion wird uebersprungen -
    eine Rolle allein ("Projektleiter") ohne zugehoerige Funktion waere ohne
    Aussagekraft; wer nur die Rolle kennt, traegt sie bei "Funktion" ein."""
    conn.execute(
        "DELETE FROM kontakt_funktionen WHERE kontakt_id = ? AND projekt_id IS ?",
        (kontakt_id, projekt_id),
    )
    for f in funktionen:
        if f.get("funktion", "").strip():
            conn.execute(
                "INSERT INTO kontakt_funktionen (kontakt_id, projekt_id, funktion, rolle) VALUES (?, ?, ?, ?)",
                (kontakt_id, projekt_id, f["funktion"].strip(), f.get("rolle", "").strip()),
            )


def set_kontakt_projekte(conn: sqlite3.Connection, kontakt_id: int, projekt_ids: list[int]) -> None:
    with conn:
        conn.execute("DELETE FROM kontakte_projekte WHERE kontakt_id = ?", (kontakt_id,))
        for pid in projekt_ids:
            conn.execute(
                "INSERT OR IGNORE INTO kontakte_projekte (kontakt_id, projekt_id) VALUES (?, ?)",
                (kontakt_id, pid),
            )


def add_kontakt_projekt(conn: sqlite3.Connection, kontakt_id: int, projekt_id: int) -> None:
    """Fuegt EIN Ordner zu einem Kontakt hinzu, ohne bestehende Zuordnungen zu
    entfernen (im Gegensatz zu set_kontakt_projekte, das die ganze Liste ersetzt).
    Fuer die Drag&Drop-Zuordnung in der Kontaktliste."""
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO kontakte_projekte (kontakt_id, projekt_id) VALUES (?, ?)",
            (kontakt_id, projekt_id),
        )


def list_projekte(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM projekte ORDER BY name")]


def get_or_create_projekt(conn: sqlite3.Connection, name: str) -> int:
    row = conn.execute("SELECT id FROM projekte WHERE name = ?", (name,)).fetchone()
    if row:
        return row["id"]
    with conn:
        cur = conn.execute("INSERT INTO projekte (name) VALUES (?)", (name,))
        return cur.lastrowid


def get_or_create_projekt_von_apple_gruppe(conn: sqlite3.Connection, apple_gruppe_uid: "str | None",
                                            name: str) -> int:
    """Wie get_or_create_projekt, aber bevorzugt die stabile Apple-Gruppen-UID (falls
    vorhanden) vor dem Namen - ein in Rubrica umbenannter Ordner wird beim naechsten
    Kontakte.app-Import dadurch weiterhin korrekt wiedererkannt, statt den alten
    Apple-Gruppennamen als zusaetzlichen neuen Ordner anzulegen (Nutzer-Feedback:
    "Import robuster machen"). Ein nur namensbasiert gefundener Ordner (aus einem
    Import VOR dieser Aenderung) bekommt die UID nachtraeglich ergaenzt (Backfill)."""
    if apple_gruppe_uid:
        row = conn.execute(
            "SELECT id FROM projekte WHERE apple_gruppe_uid = ?", (apple_gruppe_uid,)
        ).fetchone()
        if row:
            return row["id"]

    row = conn.execute("SELECT id FROM projekte WHERE name = ?", (name,)).fetchone()
    if row:
        if apple_gruppe_uid:
            with conn:
                conn.execute(
                    "UPDATE projekte SET apple_gruppe_uid = ? WHERE id = ?", (apple_gruppe_uid, row["id"])
                )
        return row["id"]

    with conn:
        cur = conn.execute(
            "INSERT INTO projekte (name, apple_gruppe_uid) VALUES (?, ?)", (name, apple_gruppe_uid)
        )
        return cur.lastrowid


def delete_projekt(conn: sqlite3.Connection, projekt_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM projekte WHERE id = ?", (projekt_id,))


def delete_alle_projekte(conn: sqlite3.Connection) -> int:
    """Loescht ALLE Ordner (fuer die "Auch alle Ordner loeschen"-Option bei
    "Alle Kontakte loeschen", siehe web/settings.py) - kontakte_projekte-Zuordnungen
    werden per ON DELETE CASCADE automatisch mit entfernt. Gibt die Anzahl
    geloeschter Ordner zurueck."""
    with conn:
        anzahl = conn.execute("SELECT COUNT(*) FROM projekte").fetchone()[0]
        conn.execute("DELETE FROM projekte")
    return anzahl


def rename_projekt(conn: sqlite3.Connection, projekt_id: int, neuer_name: str) -> None:
    with conn:
        conn.execute("UPDATE projekte SET name = ? WHERE id = ?", (neuer_name, projekt_id))


def offener_vorschlag_fuer_message_id(conn: sqlite3.Connection, message_id: str) -> "dict | None":
    """Der noch offene Vorschlag zu dieser message_id, sonst None. Gebraucht, um eine
    nachtraeglich in Kontakte.app korrigierte vCard in den bereits erfassten Vorschlag
    nachzuziehen, statt sie zu ueberspringen."""
    row = conn.execute(
        "SELECT * FROM vorschlaege WHERE message_id = ? AND status = 'offen' LIMIT 1", (message_id,)
    ).fetchone()
    if row is None:
        return None
    v = dict(row)
    v["rohdaten"] = json.loads(v["rohdaten"])
    return v


def offene_kontakte_app_apple_uids(conn: sqlite3.Connection) -> set:
    """Apple-UIDs aller Kontakte.app-Vorschlaege, ueber die noch nicht entschieden
    ist - Grundlage dafuer, deren Ordner-Zugehoerigkeit auf dem Server stehen zu
    lassen (siehe sync.radicale._offene_fremde_mitglieder)."""
    uids = set()
    for row in conn.execute(
        "SELECT rohdaten FROM vorschlaege WHERE status = 'offen' AND quelle = 'kontakte_app'"
    ):
        try:
            uid = (json.loads(row["rohdaten"]) or {}).get("apple_uid")
        except (TypeError, ValueError):
            continue
        if uid:
            uids.add(uid)
    return uids


def offene_aenderungs_vorschlaege(conn: sqlite3.Connection, kontakt_id: int) -> list:
    """Alle offenen Aenderungsvorschlaege zu einem Kontakt - Grundlage dafuer, einen
    hinfaellig gewordenen wieder zurueckzuziehen (siehe
    kontakte_app_intake.pruefe_kontakt_aenderungen)."""
    rows = conn.execute(
        "SELECT id, message_id FROM vorschlaege WHERE kontakt_id = ? AND status = 'offen' "
        "AND message_id LIKE 'kontakte-app-aenderung:%'",
        (kontakt_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def kontakte_ids_mit_offenen_aenderungen(conn: sqlite3.Connection) -> set:
    """Alle Kontakt-IDs mit einem offenen Aenderungsvorschlag aus Kontakte.app.

    Grundlage fuer sync_alle (siehe sync/radicale.py): ein Voll-Sync darf einen
    solchen Kontakt nicht aus der Datenbank zurueckpushen, solange die dort
    erkannte, noch unbestaetigte Aenderung offen ist - sonst wird sie im selben
    Durchlauf wieder mit dem alten Stand ueberschrieben, bevor im Buero jemand
    ueber den Vorschlag entscheiden konnte (Nutzer-Meldung: Adresse eines
    Kontakts "ist jetzt wieder alt")."""
    rows = conn.execute(
        "SELECT DISTINCT kontakt_id FROM vorschlaege WHERE status = 'offen' "
        "AND message_id LIKE 'kontakte-app-aenderung:%'"
    ).fetchall()
    return {r["kontakt_id"] for r in rows}


def setze_gepushte_vcard(conn: sqlite3.Connection, kontakt_id: int, vcard: str) -> None:
    """Haelt die zuletzt erfolgreich gepushte vCard fest - Referenzpunkt fuer die
    Erkennung von Feldaenderungen aus Kontakte.app (siehe
    kontakte_app_intake.pruefe_kontakt_aenderungen). Bewusst OHNE updated_at-
    Aktualisierung: das ist kein inhaltlicher Wechsel am Kontakt."""
    with conn:
        conn.execute("UPDATE kontakte SET zuletzt_gepushte_vcard = ? WHERE id = ?", (vcard, kontakt_id))


def hole_gepushte_vcard(conn: sqlite3.Connection, kontakt_id: int) -> "str | None":
    row = conn.execute(
        "SELECT zuletzt_gepushte_vcard FROM kontakte WHERE id = ?", (kontakt_id,)
    ).fetchone()
    return row["zuletzt_gepushte_vcard"] if row else None


def ueberwachungs_abdeckung(conn: sqlite3.Connection) -> dict:
    """Wie viele Kontakte haben einen Vergleichsstand und werden damit auf
    Aenderungen und Loeschungen aus Kontakte.app ueberwacht?

    Sichtbar gemacht, weil das Fehlen dieses Standes eine stille Ursache ist: ohne
    ihn wird eine in Kontakte.app geloeschte oder geaenderte Karte nicht erkannt.
    Den Stand bekommt ein Kontakt erst beim naechsten Push - nach einem Vollabgleich
    sind es alle."""
    row = conn.execute(
        "SELECT COUNT(*) AS gesamt, "
        "SUM(CASE WHEN zuletzt_gepushte_vcard IS NOT NULL THEN 1 ELSE 0 END) AS ueberwacht "
        "FROM kontakte"
    ).fetchone()
    return {"gesamt": row["gesamt"] or 0, "ueberwacht": row["ueberwacht"] or 0}


def kontakte_mit_gepushter_vcard(conn: sqlite3.Connection) -> list:
    """Alle Kontakte, fuer die ein Vergleichsstand existiert - nur diese kommen fuer
    die Aenderungserkennung in Frage."""
    return [
        {"id": r["id"], "vcard": r["zuletzt_gepushte_vcard"]}
        for r in conn.execute(
            "SELECT id, zuletzt_gepushte_vcard FROM kontakte WHERE zuletzt_gepushte_vcard IS NOT NULL"
        )
    ]


def setze_gepushte_mitglieder(conn: sqlite3.Connection, projekt_id: int,
                               kontakt_ids: "list[int] | None") -> None:
    """Haelt fest, welche Mitglieder zuletzt erfolgreich in die Gruppen-vCard
    gepusht wurden - Referenzpunkt fuer den Abgleich mit Kontakte.app (siehe
    kontakte_app_intake.pruefe_ordner_mitgliedschaften). None loescht den
    Referenzpunkt (Z-Ordner, dessen vCard entfernt wurde)."""
    wert = None if kontakt_ids is None else json.dumps(sorted(kontakt_ids))
    with conn:
        conn.execute(
            "UPDATE projekte SET zuletzt_gepushte_mitglieder = ? WHERE id = ?", (wert, projekt_id)
        )


def hole_gepushte_mitglieder(conn: sqlite3.Connection, projekt_id: int) -> "set[int] | None":
    """Gegenstueck zu setze_gepushte_mitglieder. None = kein Referenzpunkt
    vorhanden (nie gepusht, Z-Ordner, oder Ordner aus einer Installation von vor
    dieser Spalte) - der Abgleich muss solche Ordner ueberspringen, statt die
    Differenz einem Mac-Client zuzuschreiben."""
    row = conn.execute(
        "SELECT zuletzt_gepushte_mitglieder FROM projekte WHERE id = ?", (projekt_id,)
    ).fetchone()
    if row is None or row["zuletzt_gepushte_mitglieder"] is None:
        return None
    try:
        return {int(i) for i in json.loads(row["zuletzt_gepushte_mitglieder"])}
    except (ValueError, TypeError):
        return None


def setze_kontakt_projekt_zuordnungen(conn: sqlite3.Connection, projekt_id: int,
                                       kontakt_ids: "set[int]") -> None:
    """Setzt die Mitglieder eines Ordners auf genau diese Menge - genutzt vom
    Mitgliedschafts-Abgleich, der die Soll-Menge selbst aus Schnappschuss,
    Serverstand und Datenbank zusammenfuehrt. Beruehrt ausschliesslich
    kontakte_projekte, nie die Kontaktdaten selbst."""
    with conn:
        conn.execute("DELETE FROM kontakte_projekte WHERE projekt_id = ?", (projekt_id,))
        conn.executemany(
            "INSERT OR IGNORE INTO kontakte_projekte (kontakt_id, projekt_id) VALUES (?, ?)",
            [(kid, projekt_id) for kid in sorted(kontakt_ids)],
        )


def postfach_zuordnungen(conn: sqlite3.Connection) -> dict:
    """Postfach -> {projekt_id, name}, fuer alle aktuell zugeordneten Postfaecher."""
    rows = conn.execute(
        "SELECT pz.postfach AS postfach, p.id AS projekt_id, p.name AS name "
        "FROM postfach_zuordnung pz JOIN projekte p ON p.id = pz.projekt_id"
    ).fetchall()
    return {r["postfach"]: {"projekt_id": r["projekt_id"], "name": r["name"]} for r in rows}


def postfach_zuordnen(conn: sqlite3.Connection, postfach: str, projekt_id: "int | None") -> None:
    """Ordnet ein Postfach einem Ordner zu (projekt_id=None entfernt die Zuordnung)."""
    if not postfach:
        return
    with conn:
        if projekt_id is None:
            conn.execute("DELETE FROM postfach_zuordnung WHERE postfach = ?", (postfach,))
        else:
            conn.execute(
                "INSERT INTO postfach_zuordnung (postfach, projekt_id) VALUES (?, ?) "
                "ON CONFLICT(postfach) DO UPDATE SET projekt_id = excluded.projekt_id",
                (postfach, projekt_id),
            )


def list_vorschlaege(conn: sqlite3.Connection, status: str = "offen",
                      quelle: "str | list[str] | None" = None) -> list[dict]:
    sql = "SELECT * FROM vorschlaege WHERE status = ?"
    params: list = [status]
    if quelle:
        quellen = [quelle] if isinstance(quelle, str) else list(quelle)
        sql += f" AND quelle IN ({', '.join('?' for _ in quellen)})"
        params.extend(quellen)
    sql += " ORDER BY created_at"
    rows = conn.execute(sql, params).fetchall()
    result = []
    for row in rows:
        v = dict(row)
        v["rohdaten"] = json.loads(v["rohdaten"])
        if v["kontakt_id"]:
            v["bestehender_kontakt"] = get_kontakt(conn, v["kontakt_id"])
        result.append(v)
    return result


def _vorschlaege_faellig(conn: sqlite3.Connection, schwellwert_stunden: int, gesendet_feld: str) -> list[dict]:
    """Gemeinsame Grundlage fuer vorschlaege_faellig_fuer_erinnerung/_eskalation: offene
    Vorschlaege, die schon laenger als schwellwert_stunden unbeachtet liegen und fuer die
    gesendet_feld noch nicht gesetzt ist."""
    grenze = (datetime.now(timezone.utc) - timedelta(hours=schwellwert_stunden)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return [
        v for v in list_vorschlaege(conn, status="offen")
        if v["created_at"] <= grenze and not v.get(gesendet_feld)
    ]


def vorschlaege_faellig_fuer_erinnerung(conn: sqlite3.Connection, schwellwert_stunden: int) -> list[dict]:
    """Offene Vorschlaege, die schon laenger als schwellwert_stunden unbeachtet liegen und
    noch keine Erinnerungsmail ausgeloest haben (siehe mail_erinnerung.py). Nutzer-Meldung:
    Vorschlaege liegen teilweise lange unbemerkt herum. Jeder Vorschlag wird hoechstens
    EINMAL gemeldet - markiere_erinnerung_gesendet haelt das fest, auch wenn er danach noch
    tagelang offen bleibt (Nutzer-Vorgabe: keine taeglich wiederholte Mail, kein Spam bei
    mehreren gleichzeitig faelligen Vorschlaegen aus einem Kontakte.app-Schub)."""
    return _vorschlaege_faellig(conn, schwellwert_stunden, "erinnerung_gesendet_am")


def markiere_erinnerung_gesendet(conn: sqlite3.Connection, vorschlag_ids: list[int]) -> None:
    if not vorschlag_ids:
        return
    with conn:
        conn.executemany(
            "UPDATE vorschlaege SET erinnerung_gesendet_am = ? WHERE id = ?",
            [(_now(), vid) for vid in vorschlag_ids],
        )


def vorschlaege_faellig_fuer_eskalation(conn: sqlite3.Connection, schwellwert_stunden: int) -> list[dict]:
    """Wie vorschlaege_faellig_fuer_erinnerung, aber fuer die ZWEITE Erinnerung an eine
    optionale Ausweich-Adresse (Nutzer-Anlass: "wenn Empfänger 1 in den Ferien ist") - eigenes
    gesendet_feld (eskalation_gesendet_am), damit die erste und zweite Erinnerung sich nicht
    gegenseitig blockieren: ein Vorschlag kann die erste Erinnerung schon bekommen haben und
    trotzdem noch fuer die zweite faellig sein."""
    return _vorschlaege_faellig(conn, schwellwert_stunden, "eskalation_gesendet_am")


def markiere_eskalation_gesendet(conn: sqlite3.Connection, vorschlag_ids: list[int]) -> None:
    if not vorschlag_ids:
        return
    with conn:
        conn.executemany(
            "UPDATE vorschlaege SET eskalation_gesendet_am = ? WHERE id = ?",
            [(_now(), vid) for vid in vorschlag_ids],
        )


def list_import_zusammenfuehrungen(conn: sqlite3.Connection) -> list[dict]:
    """Alle Import-Vorschlaege, die NICHT als neuer Kontakt angelegt, sondern in einen
    bereits bestehenden Kontakt zusammengefuehrt wurden (kontakt_id gesetzt) - fuer die
    Nachvollziehbarkeit, welche Apple-Kontakte als Dubletten erkannt wurden (siehe
    web/imports.py, Nutzer-Wunsch nach einem groesseren Import: "sind das wirklich
    Dubletten oder noch ein Fehler?"). rohdaten = eingehende vCard-Daten,
    bestehender_kontakt = der aktuelle Kontakt, in den gemergt wurde - beides fuer den
    direkten Vergleich nebeneinander."""
    rows = conn.execute(
        "SELECT * FROM vorschlaege WHERE quelle = 'import' AND status = 'bestaetigt' "
        "AND kontakt_id IS NOT NULL ORDER BY created_at"
    ).fetchall()
    result = []
    for row in rows:
        v = dict(row)
        v["rohdaten"] = json.loads(v["rohdaten"])
        v["bestehender_kontakt"] = get_kontakt(conn, v["kontakt_id"])
        result.append(v)
    return result


def get_vorschlag(conn: sqlite3.Connection, vorschlag_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM vorschlaege WHERE id = ?", (vorschlag_id,)).fetchone()
    if row is None:
        return None
    v = dict(row)
    v["rohdaten"] = json.loads(v["rohdaten"])
    return v


def create_vorschlag(conn: sqlite3.Connection, rohdaten: dict, kontakt_id: int | None = None,
                      quelle: str = "import", message_id: str | None = None) -> int:
    with conn:
        cur = conn.execute(
            "INSERT INTO vorschlaege (kontakt_id, quelle, status, rohdaten, message_id) VALUES (?, ?, 'offen', ?, ?)",
            (kontakt_id, quelle, json.dumps(rohdaten, ensure_ascii=False), message_id),
        )
        return cur.lastrowid


def update_vorschlag_rohdaten(conn: sqlite3.Connection, vorschlag_id: int, rohdaten: dict) -> None:
    """Ersetzt die rohdaten eines noch offenen Vorschlags - genutzt beim Bearbeiten
    vor der Uebernahme (z.B. Mail-/Kontakte.app-Vorschlaege, siehe web/vorschlaege.py), damit
    dieselbe vorschlag_id (und damit derselbe Datensatz) bestaetigt wird, statt einen
    zusaetzlichen Vorschlag anzulegen und den urspruenglichen offen zu lassen."""
    with conn:
        conn.execute(
            "UPDATE vorschlaege SET rohdaten = ? WHERE id = ?",
            (json.dumps(rohdaten, ensure_ascii=False), vorschlag_id),
        )


def vorschlag_existiert_fuer_message_id(conn: sqlite3.Connection, message_id: str) -> bool:
    """Dublettenschutz fuer den Mail-Eingang (mail_intake.py): eine bereits verarbeitete
    Mail (gleiche Message-ID) soll bei jedem taeglichen/manuellen Check nicht erneut
    einen Vorschlag erzeugen."""
    return conn.execute(
        "SELECT 1 FROM vorschlaege WHERE message_id = ? LIMIT 1", (message_id,)
    ).fetchone() is not None


def set_vorschlag_status(conn: sqlite3.Connection, vorschlag_id: int, status: str) -> None:
    with conn:
        conn.execute("UPDATE vorschlaege SET status = ? WHERE id = ?", (status, vorschlag_id))


def bestaetige_vorschlag(conn: sqlite3.Connection, vorschlag_id: int,
                          ordner_ids: list[int] | None = None) -> int:
    """Uebernimmt den Vorschlag in kontakte (neu anlegen oder mergen) und markiert ihn bestaetigt.
    Gibt die betroffene kontakt_id zurueck. `ordner_ids` weist zusaetzlich zu den automatisch aus
    Apple-Gruppen erkannten Ordnern (gruppen_als_ordner) manuell ausgewaehlte, bestehende Ordner zu -
    ergaenzend, nicht ersetzend (analog zum Ordner-zuweisen-Button in der Kontaktliste)."""
    vorschlag = get_vorschlag(conn, vorschlag_id)
    if vorschlag is None:
        raise ValueError(f"Vorschlag {vorschlag_id} nicht gefunden")
    daten = vorschlag["rohdaten"]

    if vorschlag["kontakt_id"]:
        kontakt_id = vorschlag["kontakt_id"]
        merge_kontakt(conn, kontakt_id, daten)
    else:
        kontakt_id = create_kontakt(conn, daten)

    gruppen_apple_uids = daten.get("gruppen_apple_uids", {})
    for gruppe in daten.get("gruppen_als_ordner", []):
        apple_gruppe_uid = gruppen_apple_uids.get(gruppe)
        if apple_gruppe_uid:
            projekt_id = get_or_create_projekt_von_apple_gruppe(conn, apple_gruppe_uid, gruppe)
        else:
            projekt_id = get_or_create_projekt(conn, gruppe)
        with conn:
            conn.execute(
                "INSERT OR IGNORE INTO kontakte_projekte (kontakt_id, projekt_id) VALUES (?, ?)",
                (kontakt_id, projekt_id),
            )

    for projekt_id in ordner_ids or []:
        with conn:
            conn.execute(
                "INSERT OR IGNORE INTO kontakte_projekte (kontakt_id, projekt_id) VALUES (?, ?)",
                (kontakt_id, projekt_id),
            )

    set_vorschlag_status(conn, vorschlag_id, "bestaetigt")
    return kontakt_id




def offene_kontakte_app_zweitkarten(conn: sqlite3.Connection) -> set:
    """Dateinamen der Karteikarten, die bereits als Zweitkarte an einem offenen
    Vorschlag haengen (siehe kontakte_app_intake._gleicher_offener_vorschlag).
    Ohne diese Liste wuerde dieselbe Karte bei jedem Durchlauf erneut betrachtet."""
    namen = set()
    for row in conn.execute(
        "SELECT rohdaten FROM vorschlaege WHERE status = 'offen' AND quelle = 'kontakte_app'"
    ):
        try:
            rohdaten = json.loads(row["rohdaten"]) or {}
        except (TypeError, ValueError):
            continue
        namen.update(rohdaten.get("weitere_vcf_namen") or [])
    return namen


def loese_duplikat_verknuepfung(conn: sqlite3.Connection, vorschlag_id: int) -> None:
    """Loest die vermutete Verknuepfung eines Vorschlags zu einem bestehenden Kontakt.

    Danach legt das Uebernehmen einen eigenstaendigen Kontakt an, statt in den
    vermeintlichen Duplikat-Treffer hineinzumergen (siehe
    web/vorschlaege.py: vorschlag_uebernehmen_als_neu)."""
    with conn:
        conn.execute("UPDATE vorschlaege SET kontakt_id = NULL WHERE id = ?", (vorschlag_id,))


def _namensschluessel(vorname: str, nachname: str, firma: str) -> str:
    name = _vergleichsform(f"{vorname} {nachname}")
    return name or f"firma:{_vergleichsform(firma)}"


def aufraeum_erledigt(conn: sqlite3.Connection) -> set:
    return {r["schluessel"] for r in conn.execute("SELECT schluessel FROM aufraeum_erledigt")}


def setze_aufraeum_erledigt(conn: sqlite3.Connection, schluessel: str) -> None:
    """Merkt sich, dass ein Verdachtsfall geprueft und in Ordnung ist.

    Zwei Menschen koennen zufaellig gleich heissen, zwei Kollegen sich ein Postfach
    teilen - solche Faelle sollen nach dem Nachsehen aus der Liste verschwinden und
    nicht bei jedem Aufruf erneut Arbeit vortaeuschen (Nutzer-Meldung: "sind zwei
    personen die zufaellig gleich heissen. ist aber korrekt")."""
    with conn:
        conn.execute("INSERT OR REPLACE INTO aufraeum_erledigt (schluessel, erledigt_am) VALUES (?, ?)",
                     (schluessel, _now()))


def doppelte_kontakte(conn: sqlite3.Connection) -> list:
    """Kontakte, die denselben Namen tragen - Grundlage fuer die Aufraeumseite.

    Entsteht vor allem nach einem Wiederholungs-Import: wer denselben Bestand
    zweimal einliest, einmal mit und einmal ohne Zusammenfuehren, hat einen Teil
    danach doppelt (Nutzer-Meldung nach dem Wiederherstellen verlorener Kontakte)."""
    erledigt = aufraeum_erledigt(conn)
    gruppen: dict = {}
    for row in conn.execute("SELECT * FROM kontakte ORDER BY id"):
        gruppen.setdefault(_namensschluessel(row["vorname"], row["nachname"], row["firma"]), []).append(
            _kontakt_row_to_dict(conn, row))
    return [
        {"schluessel": f"name:{schluessel}", "kontakte": eintraege}
        for schluessel, eintraege in sorted(gruppen.items())
        if len(eintraege) > 1 and f"name:{schluessel}" not in erledigt
    ]


def mehrfach_verwendete_angaben(conn: sqlite3.Connection) -> list:
    """Telefonnummern und E-Mail-Adressen, die an mehr als einem Kontakt haengen.

    Manche davon sind echt (eine Firmenzentrale, ein gemeinsames Postfach eines
    Ehepaars), andere stammen aus einer falschen Zusammenfuehrung. Die Entscheidung
    kann nur der Mensch treffen - die Seite zeigt sie nebeneinander, damit sie
    ueberhaupt auffallen."""
    erledigt = aufraeum_erledigt(conn)
    treffer: dict = {}
    for tabelle, spalte, feld, normalisieren, brauchbar in (
        ("telefonnummern", "nummer", "Telefon", _nur_ziffern, lambda w: len(_nur_ziffern(w)) >= 5),
        ("emails", "email", "E-Mail", _vergleichsform, lambda w: "@" in (w or "")),
    ):
        for row in conn.execute(
            f"SELECT x.id, x.{spalte} AS wert, k.id AS kontakt_id, k.vorname, k.nachname, k.firma "
            f"FROM {tabelle} x JOIN kontakte k ON k.id = x.kontakt_id"
        ):
            # Platzhalter wie "-" oder "keine" stehen im Altbestand bei vielen
            # Kontakten und wuerden die Liste mit Scheintreffern fluten
            # (Nutzer-Meldung: ein Eintrag ohne erkennbaren Wert, vierfach gelistet).
            if not brauchbar(row["wert"]):
                continue
            schluessel = (feld, normalisieren(row["wert"]))
            treffer.setdefault(schluessel, []).append(dict(row))
    return [
        {"feld": feld, "wert": eintraege[0]["wert"], "eintraege": eintraege,
         "schluessel": f"{feld.lower()}:{normiert}"}
        for (feld, normiert), eintraege in sorted(treffer.items())
        if len({e["kontakt_id"] for e in eintraege}) > 1
        and f"{feld.lower()}:{normiert}" not in erledigt
    ]


def loesche_angabe(conn: sqlite3.Connection, feld: str, eintrag_id: int) -> "int | None":
    """Entfernt eine einzelne Telefonnummer oder E-Mail-Adresse von einem Kontakt -
    fuer die Aufraeumseite. Gibt die betroffene kontakt_id zurueck (fuer den Push)."""
    tabelle = {"Telefon": "telefonnummern", "E-Mail": "emails"}.get(feld)
    if not tabelle:
        return None
    row = conn.execute(f"SELECT kontakt_id FROM {tabelle} WHERE id = ?", (eintrag_id,)).fetchone()
    if row is None:
        return None
    with conn:
        conn.execute(f"DELETE FROM {tabelle} WHERE id = ?", (eintrag_id,))
    return row["kontakt_id"]



# --- Organigramm (Export-Seite) -------------------------------------------------
# Nur Kontakte aus dem Adressbuch (Nutzer-Vorgabe): der Organigramm-Stand referenziert
# ausschliesslich Kontakt-IDs. Liefert bewusst nur die fuers Organigramm noetigen
# Felder - keine Notizen, keine privaten Telefon-/E-Mail-/Adressangaben.

def _organigramm_kontakt(conn: sqlite3.Connection, row: sqlite3.Row, projekt_id: int) -> dict:
    # Projektspezifische Funktion/Rolle-Paare haben Vorrang, sonst die Voreinstellung.
    paare = [dict(r) for r in conn.execute(
        "SELECT funktion, rolle FROM kontakt_funktionen WHERE kontakt_id = ? AND projekt_id = ? ORDER BY id",
        (row["id"], projekt_id))]
    projekt_spezifisch = bool(paare)
    if not paare:
        paare = [dict(r) for r in conn.execute(
            "SELECT funktion, rolle FROM kontakt_funktionen WHERE kontakt_id = ? AND projekt_id IS NULL ORDER BY id",
            (row["id"],))]
    return {"id": row["id"], "vorname": row["vorname"], "nachname": row["nachname"],
            "firma": row["firma"], "funktionen": paare, "projekt_spezifisch": projekt_spezifisch}


def organigramm_projekt_kontakte(conn: sqlite3.Connection, projekt_id: int) -> list[dict]:
    rows = conn.execute(
        """SELECT DISTINCT k.id, k.vorname, k.nachname, k.firma FROM kontakte k
           JOIN kontakte_projekte kp ON kp.kontakt_id = k.id
           WHERE kp.projekt_id = ? ORDER BY k.nachname, k.vorname""", (projekt_id,)).fetchall()
    return [_organigramm_kontakt(conn, r, projekt_id) for r in rows]


def organigramm_kontakte_nach_ids(conn: sqlite3.Connection, ids: list[int], projekt_id: int) -> list[dict]:
    ids = [int(i) for i in ids]
    if not ids:
        return []
    rows = conn.execute(
        "SELECT id, vorname, nachname, firma FROM kontakte WHERE id IN (%s)" % ",".join("?" * len(ids)),
        ids).fetchall()
    return [_organigramm_kontakt(conn, r, projekt_id) for r in rows]


def organigramm_suche(conn: sqlite3.Connection, suche: str, projekt_id: int, limit: int = 30) -> list[dict]:
    where, params = [], []
    for wort in suche.split():
        where.append("(vorname LIKE ? OR nachname LIKE ? OR firma LIKE ?)")
        params.extend([f"%{wort}%"] * 3)
    sql = "SELECT id, vorname, nachname, firma FROM kontakte"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY nachname, vorname LIMIT ?"
    rows = conn.execute(sql, params + [limit]).fetchall()
    return [_organigramm_kontakt(conn, r, projekt_id) for r in rows]


def get_liste(conn: sqlite3.Connection, projekt_id: int) -> "dict | None":
    row = conn.execute("SELECT daten FROM listen WHERE projekt_id = ?", (projekt_id,)).fetchone()
    if row is None:
        return None
    try:
        return json.loads(row["daten"])
    except ValueError:
        return None


def save_liste(conn: sqlite3.Connection, projekt_id: int, daten: dict) -> None:
    with conn:
        conn.execute(
            """INSERT INTO listen (projekt_id, daten, geaendert) VALUES (?, ?, ?)
               ON CONFLICT(projekt_id) DO UPDATE SET daten = excluded.daten, geaendert = excluded.geaendert""",
            (projekt_id, json.dumps(daten, ensure_ascii=False), _now()))


def get_organigramm(conn: sqlite3.Connection, projekt_id: int) -> "dict | None":
    row = conn.execute("SELECT daten FROM organigramme WHERE projekt_id = ?", (projekt_id,)).fetchone()
    if row is None:
        return None
    try:
        return json.loads(row["daten"])
    except ValueError:
        return None


def save_organigramm(conn: sqlite3.Connection, projekt_id: int, daten: dict) -> None:
    with conn:
        conn.execute(
            """INSERT INTO organigramme (projekt_id, daten, geaendert) VALUES (?, ?, ?)
               ON CONFLICT(projekt_id) DO UPDATE SET daten = excluded.daten, geaendert = excluded.geaendert""",
            (projekt_id, json.dumps(daten, ensure_ascii=False), _now()))


def set_projekt_funktionen(conn: sqlite3.Connection, kontakt_id: int, projekt_id: int,
                            funktionen: list[dict]) -> "dict | None":
    """Setzt die Funktion/Rolle-Paare eines Kontakts nur fuer EIN Projekt (z.B. im einen
    Projekt Mitarbeiter, im anderen Projektleiter); die Voreinstellung (projekt_id NULL)
    bleibt unveraendert. Eine leere Liste entfernt die projektspezifische Zuweisung, es gilt
    dann wieder die Voreinstellung. Gibt den Kontakt im Organigramm-Format zurueck."""
    row = conn.execute("SELECT id, vorname, nachname, firma FROM kontakte WHERE id = ?", (kontakt_id,)).fetchone()
    if row is None:
        return None
    with conn:
        _replace_funktionen(conn, kontakt_id, funktionen, projekt_id)
    return _organigramm_kontakt(conn, row, projekt_id)
