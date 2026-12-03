import zipfile
from io import BytesIO

from fastapi.testclient import TestClient

from config import settings
from db import queries
from export import generator
from web.main import app


def _kontakt(**overrides) -> dict:
    # "kategorie"/"rolle" bleiben als bequeme Kurzform fuer EIN Funktion/Rolle-Paar
    # nutzbar (seit kontakt_funktionen die eigentliche Quelle, siehe generator.
    # _fuer_export_expandieren) - fuer mehrere Paare "funktionen" direkt uebergeben.
    kategorie = overrides.pop("kategorie", "Fachplaner")
    rolle = overrides.pop("rolle", "Bauleiterin")
    basis = {
        "id": 1, "vorname": "Anna", "nachname": "Muster", "firma": "Muster AG",
        "funktionen": [{"funktion": kategorie, "rolle": rolle}] if (kategorie or rolle) else [],
        "notizen": "Testnotiz",
        "telefonnummern": [{"typ": "mobil", "nummer": "079 123 45 67"}],
        "emails": [{"typ": "arbeit", "email": "anna@example.com"}],
        "adressen": [{"typ": "arbeit", "strasse": "Teststrasse 1", "plz": "8000",
                      "ort": "Zuerich", "region": "ZH", "land": "Schweiz"}],
        "urls": [{"typ": "homepage", "url": "https://example.com"}],
    }
    basis.update(overrides)
    return basis


def test_kontakte_csv_enthaelt_felder_und_kopfzeile():
    daten = generator.kontakte_csv([_kontakt()])
    text = daten.decode("utf-8-sig")
    zeilen = text.strip().splitlines()
    assert zeilen[0] == ";".join(generator.CSV_SPALTEN)
    assert "Anna" in zeilen[1]
    assert "Muster AG" in zeilen[1]
    assert "079 123 45 67" in zeilen[1]
    assert "anna@example.com" in zeilen[1]
    assert "Teststrasse 1" in zeilen[1]


def test_kontakte_csv_trennt_kategorien_in_eigene_spalten():
    kontakt = _kontakt(
        telefonnummern=[
            {"typ": "work", "nummer": "052 111 11 11"},
            {"typ": "cell", "nummer": "079 222 22 22"},
            {"typ": "main", "nummer": "052 333 33 33"},
        ],
        emails=[{"typ": "internet", "email": "direkt@firma.ch"}, {"typ": "home", "email": "privat@example.com"}],
        adressen=[
            {"typ": "work", "strasse": "Buerostrasse 1", "plz": "8000", "ort": "Zuerich", "region": "", "land": ""},
            {"typ": "home", "strasse": "Heimweg 2", "plz": "8001", "ort": "Zuerich", "region": "", "land": ""},
        ],
    )
    # private_email/adresse_zeigen=True: dieser Test prueft die Spaltenaufteilung
    # (Direkt/Privat/Handy), nicht die Sichtbarkeits-Flags selbst - siehe dafuer
    # test_kontakte_csv_privates_bleibt_ohne_flag_leer weiter unten.
    daten = generator.kontakte_csv([kontakt], private_email_zeigen=True, privatadresse_zeigen=True)
    # Richtig parsen statt per split(";"): eine Zelle kann mehrere Werte enthalten
    # und wird dann korrekt gequotet - naives Splitten zerlegte genau das falsch.
    import csv as _csv
    import io as _io
    zeilen = list(_csv.DictReader(_io.StringIO(daten.decode("utf-8-sig")), delimiter=";"))
    zeile = zeilen[0]

    assert zeile["Telefon Direkt"] == "052 111 11 11"
    # Mobilnummern haben seit 2026-08-06 eine eigene Spalte - eine geschaeftliche
    # Handynummer ist nicht mehr dasselbe wie eine private.
    assert zeile["Telefon Direkt Handy"] == "079 222 22 22"
    # "main" landet seit 2026-09-29 in der eigenen Allgemein-Spalte, nicht mehr
    # zusammen mit der Direktnummer in derselben Zelle.
    assert zeile["Telefon Allgemein"] == "052 333 33 33"
    assert zeile["E-Mail Direkt"] == "direkt@firma.ch"
    assert zeile["E-Mail Privat"] == "privat@example.com"
    assert zeile["Adresse Direkt"] == "Buerostrasse 1, 8000 Zuerich"
    assert zeile["Adresse Privat"] == "Heimweg 2, 8001 Zuerich"


def test_kontakte_csv_privates_bleibt_ohne_flag_leer():
    """Nutzer-Vorgabe: "die Darstellung der Exceliste sollen die Felder gleich sein
    wie im PDF" - ohne die jeweiligen Sichtbarkeits-Flags (Standard: aus, wie beim
    PDF) bleiben die Privat-Spalten leer, obwohl die Daten vorhanden sind. Die
    Spalten selbst bleiben bestehen (nur der Inhalt fehlt), damit die Kopfzeile
    unabhaengig von den Einstellungen gleich aussieht."""
    kontakt = _kontakt(
        telefonnummern=[{"typ": "privat", "nummer": "079 999 99 99"}],
        emails=[{"typ": "home", "email": "privat@example.com"}],
        adressen=[{"typ": "home", "strasse": "Heimweg 2", "plz": "8001", "ort": "Zuerich", "region": "", "land": ""}],
    )
    daten = generator.kontakte_csv([kontakt])
    text = daten.decode("utf-8-sig")
    assert ";".join(generator.CSV_SPALTEN) in text  # Kopfzeile unveraendert
    assert "079 999 99 99" not in text
    assert "privat@example.com" not in text
    assert "Heimweg 2" not in text


def test_kontakte_csv_privates_mit_flag_sichtbar():
    kontakt = _kontakt(
        telefonnummern=[{"typ": "privat", "nummer": "079 999 99 99"}],
        emails=[{"typ": "home", "email": "privat@example.com"}],
        adressen=[{"typ": "home", "strasse": "Heimweg 2", "plz": "8001", "ort": "Zuerich", "region": "", "land": ""}],
    )
    daten = generator.kontakte_csv(
        [kontakt], privates_telefon_zeigen=True, private_email_zeigen=True, privatadresse_zeigen=True,
    )
    text = daten.decode("utf-8-sig")
    assert "079 999 99 99" in text
    assert "privat@example.com" in text
    assert "Heimweg 2" in text


def test_kontakte_csv_leere_liste_nur_kopfzeile():
    daten = generator.kontakte_csv([])
    zeilen = daten.decode("utf-8-sig").strip().splitlines()
    assert len(zeilen) == 1


def test_kontakte_vcard_enthaelt_alle_kontakte():
    daten = generator.kontakte_vcard([_kontakt(id=1, vorname="Anna"), _kontakt(id=2, vorname="Bob")])
    text = daten.decode("utf-8")
    assert text.count("BEGIN:VCARD") == 2
    assert "FN:Anna Muster" in text
    assert "FN:Bob Muster" in text


def test_kontakte_pdf_erzeugt_gueltiges_pdf():
    daten = generator.kontakte_pdf("Testordner", [_kontakt()])
    assert daten.startswith(b"%PDF")
    assert len(daten) > 500


def test_kontakte_pdf_leere_liste_bricht_nicht_ab():
    daten = generator.kontakte_pdf("Leerer Ordner", [])
    assert daten.startswith(b"%PDF")


def test_kontakte_pdf_mit_firmenname_und_ungueltigem_logo_bricht_nicht_ab():
    # logo_pfad zeigt absichtlich auf eine nicht existierende Datei - darf den
    # Export nicht zum Absturz bringen (Best-effort wie beim Backup-Feature).
    daten = generator.kontakte_pdf("Testordner", [_kontakt()],
                                    firmenname="Muster Architektur AG", logo_pfad="/pfad/existiert/nicht.png")
    assert daten.startswith(b"%PDF")


def test_bkp_zellen_text_bricht_nach_der_nummer_um():
    assert generator._bkp_zellen_text("292 Bauingenieur/in") == "292<br/>Bauingenieur/in"
    assert generator._bkp_zellen_text("Bauherrschaft/Kundschaft") == "Bauherrschaft/Kundschaft"


def test_direktwahl_pdf_zeigt_geschaeftliches_handy():
    # Mobilnummern gelten als privat (Direkt/Privat/Allgemein-Kategorisierung) -
    # Umkehrung der frueheren Regel "Mobilnummern gelten als privat": es gibt jetzt
    # "Direkt Handy" und "Privat Handy" (siehe web/contacts.py TELEFON_TYPEN). Eine
    # geschaeftliche Mobilnummer gehoert auf die Projekt-Adressliste, eine private
    # bleibt ausgeblendet.
    kontakt = _kontakt(telefonnummern=[
        {"typ": "Direkt", "nummer": "052 123 45 67"},
        {"typ": "Direkt Handy", "nummer": "079 123 45 67"},
        {"typ": "Privat Handy", "nummer": "079 999 99 99"},
    ])
    assert generator._direktwahl_pdf(kontakt, privates_telefon_zeigen=False) == \
        "052 123 45 67<br/>079 123 45 67"
    assert "079 999 99 99" in generator._direktwahl_pdf(kontakt, privates_telefon_zeigen=True)


def test_direktwahl_pdf_erkennt_englische_apple_typen():
    """Alt-/Rohwerte aus vCards laufen ebenfalls durch: "home" bleibt privat,
    "cell" gilt als geschaeftliches Handy (siehe importer/vcard.py)."""
    # Reale Importe (Apple Kontakte.app) taggen meist englisch statt deutsch.
    kontakt = _kontakt(telefonnummern=[
        {"typ": "work", "nummer": "052 111 11 11"},
        {"typ": "cell", "nummer": "079 222 22 22"},
        {"typ": "home", "nummer": "052 333 33 33"},
    ])
    assert generator._direktwahl_pdf(kontakt, privates_telefon_zeigen=False) == \
        "052 111 11 11<br/>079 222 22 22"
    assert generator._direktwahl_pdf(kontakt, privates_telefon_zeigen=True) == "052 111 11 11<br/>079 222 22 22<br/>052 333 33 33"


def test_direktwahl_pdf_private_nummer_nur_mit_flag():
    kontakt = _kontakt(telefonnummern=[{"typ": "privat", "nummer": "052 999 99 99"}])
    assert generator._direktwahl_pdf(kontakt, privates_telefon_zeigen=False) == ""
    assert generator._direktwahl_pdf(kontakt, privates_telefon_zeigen=True) == "052 999 99 99"


def test_email_pdf_private_nur_mit_flag_generische_typen_immer_sichtbar():
    kontakt = _kontakt(emails=[
        {"typ": "internet", "email": "info@firma.ch"},  # Apple-Standardtyp, keine Unterscheidung moeglich
        {"typ": "home", "email": "privat@example.com"},
    ])
    ohne_privat = generator._email_pdf(kontakt, private_email_zeigen=False)
    assert "info@firma.ch" in ohne_privat
    assert "privat@example.com" not in ohne_privat
    mit_privat = generator._email_pdf(kontakt, private_email_zeigen=True)
    assert "privat@example.com" in mit_privat


def test_geburtstag_erscheint_nirgends_im_export():
    """Nutzer-Vorgabe: der Geburtstag soll in Rubrica und im Adressbuch (Kontakte.app)
    aufgefuehrt sein, aber NICHT im Export (PDF/CSV) sichtbar.

    Die CSV-Spaltenliste und die PDF-Spaltenueberschriften lassen sich direkt
    pruefen. Reportlab-PDFs sind dagegen komprimiert (kein direkter Text-Grep auf
    den erzeugten Bytes moeglich, siehe test_pdf_export_ignoriert_andere_ordner_
    zugehoerigkeit) - deshalb wie dort der Generator-Quellcode: "geburtstag" darf
    darin nirgends gelesen werden, dann kann es auch nirgends im PDF landen."""
    import inspect
    assert "geburtstag" not in [s.lower() for s in generator.CSV_SPALTEN]
    assert "geburtstag" not in [s.lower() for s in generator._TABELLEN_SPALTEN]
    quelle = inspect.getsource(generator)
    assert '"geburtstag"' not in quelle
    assert "'geburtstag'" not in quelle
    # Smoke-Test: ein Kontakt MIT Geburtstag im Datensatz bricht Export nicht ab.
    kontakt = _kontakt(geburtstag="1994-07-20")
    assert generator.kontakte_csv([kontakt]).decode("utf-8-sig")
    assert generator.kontakte_pdf("Testordner", [kontakt]).startswith(b"%PDF")


def test_tabellenspalte_heisst_rolle_nicht_funktion():
    """Die BKP-Nummer-Spalte zeigt bereits die Funktion (z.B. "292 Bauingenieur/
    in") - eine weitere Spalte mit demselben Namen "Funktion" wirkte wie eine
    Dopplung, obwohl darin die Rolle der Person steht (z.B. "Projektleitung").
    Nutzer-Vorgabe: die Spalte muss "Rolle" heissen, nicht "Funktion"."""
    assert "Rolle" in generator._TABELLEN_SPALTEN
    assert "Funktion" not in generator._TABELLEN_SPALTEN


def test_adresse_pdf_bricht_strasse_und_ort_auf_eigene_zeilen():
    """Nutzer-Vorgabe: Strasse und "PLZ Ort, Land" auf FESTEN eigenen Zeilen,
    nicht als Komma-Fliesstext, der reportlab ueberlaesst, wo er umbricht (frueher
    brach z.B. "Moosmattstr. 30, 8953 Dietikon," ab und "Schweiz" landete allein
    auf der naechsten Zeile)."""
    kontakt = _kontakt(adressen=[{"typ": "work", "strasse": "Moosmattstr. 30", "plz": "8953",
                                   "ort": "Dietikon", "region": "", "land": "Schweiz"}])
    text = generator._adresse_pdf(kontakt, privatadresse_zeigen=False)
    assert text == "Moosmattstr. 30<br/>8953 Dietikon, Schweiz"


def test_kopf_zeichner_zeigt_firmenname_nur_ohne_logo():
    """Nutzer-Vorgabe: mit Logo ist der zusaetzliche Firmenname-Schriftzug
    ueberfluessig ("das Logo reicht") - ohne Logo bleibt er der einzige Hinweis
    auf die Firma und muss weiterhin erscheinen."""
    class _FakeCanvas:
        def __init__(self):
            self.texte = []

        def saveState(self): pass
        def restoreState(self): pass
        def setFont(self, *a): pass
        def setFillColor(self, *a): pass
        def drawCentredString(self, x, y, text): self.texte.append(text)
        def drawString(self, x, y, text): self.texte.append(text)
        def drawRightString(self, x, y, text): self.texte.append(text)
        def drawImage(self, *a, **k): pass

    class _FakeDoc:
        pagesize = (100, 100)
        leftMargin = 0
        rightMargin = 0

    ohne_logo = _FakeCanvas()
    generator._kopf_zeichner("Muster AG", "")(ohne_logo, _FakeDoc())
    assert "Muster AG" in ohne_logo.texte

    mit_logo = _FakeCanvas()
    generator._kopf_zeichner("Muster AG", "/pfad/zu/logo.png")(mit_logo, _FakeDoc())
    assert "Muster AG" not in mit_logo.texte


def test_adresse_pdf_zeigt_keinen_typ_praefix_fuer_geschaeftsadresse():
    kontakt = _kontakt(adressen=[{"typ": "work", "strasse": "Teststrasse 1", "plz": "8000", "ort": "Zuerich", "region": "", "land": ""}])
    text = generator._adresse_pdf(kontakt, privatadresse_zeigen=False)
    assert "work" not in text.lower()
    assert "Teststrasse 1" in text


def test_adresse_pdf_privatadresse_nur_mit_flag_und_praefix():
    kontakt = _kontakt(adressen=[
        {"typ": "work", "strasse": "Buerostrasse 1", "plz": "8000", "ort": "Zuerich", "region": "", "land": ""},
        {"typ": "home", "strasse": "Heimweg 2", "plz": "8001", "ort": "Zuerich", "region": "", "land": ""},
    ])
    ohne_privat = generator._adresse_pdf(kontakt, privatadresse_zeigen=False)
    assert "Heimweg 2" not in ohne_privat
    mit_privat = generator._adresse_pdf(kontakt, privatadresse_zeigen=True)
    assert "Heimweg 2" in mit_privat
    assert "Privat:" in mit_privat


def test_tabellenzeilen_firmenzeile_getrennt_von_mitarbeiterzeilen():
    firmenkontakt = _kontakt(id=1, vorname="", nachname="", firma="Beispiel Bauingenieure AG",
                              kategorie="292 Bauingenieur/in", rolle="",
                              telefonnummern=[{"typ": "work", "nummer": "052 000 00 00"}],
                              emails=[{"typ": "internet", "email": "info@beispiel.ch"}])
    mitarbeiter = _kontakt(id=2, vorname="Astrid", nachname="Beispiel", firma="Beispiel Bauingenieure AG",
                            kategorie="292 Bauingenieur/in", rolle="Partnerin",
                            telefonnummern=[{"typ": "work", "nummer": "052 111 11 11"}],
                            emails=[{"typ": "internet", "email": "beispiel@beispiel.ch"}])
    zeilen, grenzen, verschachtelt = generator._tabellenzeilen(
        [firmenkontakt, mitarbeiter], privates_telefon_zeigen=False,
        private_email_zeigen=False, privatadresse_zeigen=False,
    )
    # Ohne spaltenbreiten (Default) bleiben die Zeilen lose statt verschachtelt.
    assert len(zeilen) == 3  # Kopfzeile + Firmenzeile + 1 Mitarbeiterzeile
    assert verschachtelt == []
    firmenzeile, mitarbeiterzeile = zeilen[1], zeilen[2]
    assert firmenzeile[2] == "" and firmenzeile[3] == ""  # Sachbearbeitung/Rolle leer
    assert mitarbeiterzeile[0] == "" and mitarbeiterzeile[1] == ""  # BKP/Unternehmen leer
    assert grenzen == [1]  # eine Firmengruppe -> Trennlinie beginnt bei Zeile 1


def test_tabellenzeilen_verschachtelt_firma_mit_mitarbeitern_als_eine_zeile():
    """Mit spaltenbreiten (wie im echten PDF-Export) wird eine Firma samt
    Mitarbeitern zu EINER unteilbaren Zeile verschachtelt - sonst reisst
    reportlab den Block an der Seitengrenze auseinander (Nutzer-Befund: die
    Firma blieb auf Seite 1, der erste Sachbearbeiter fiel allein auf Seite 2)."""
    firmenkontakt = _kontakt(id=1, vorname="", nachname="", firma="Beispiel Bauingenieure AG",
                              kategorie="292 Bauingenieur/in", rolle="",
                              telefonnummern=[{"typ": "work", "nummer": "052 000 00 00"}],
                              emails=[{"typ": "internet", "email": "info@beispiel.ch"}])
    mitarbeiter = _kontakt(id=2, vorname="Astrid", nachname="Beispiel", firma="Beispiel Bauingenieure AG",
                            kategorie="292 Bauingenieur/in", rolle="Partnerin",
                            telefonnummern=[{"typ": "work", "nummer": "052 111 11 11"}],
                            emails=[{"typ": "internet", "email": "beispiel@beispiel.ch"}])
    zeilen, grenzen, verschachtelt = generator._tabellenzeilen(
        [firmenkontakt, mitarbeiter], privates_telefon_zeigen=False,
        private_email_zeigen=False, privatadresse_zeigen=False,
        spaltenbreiten=[50, 50, 50, 50, 50, 50],
    )
    assert len(zeilen) == 2  # Kopfzeile + 1 verschachtelte Firmengruppen-Zeile
    assert verschachtelt == [1]
    assert grenzen == [1]

    innere_tabelle = zeilen[1][0]
    innere_zeilen = innere_tabelle._cellvalues
    assert len(innere_zeilen) == 2  # Firmenzeile + 1 Mitarbeiterzeile
    firmenzeile, mitarbeiterzeile = innere_zeilen
    assert firmenzeile[2] == "" and firmenzeile[3] == ""  # Sachbearbeitung/Rolle leer
    assert mitarbeiterzeile[0] == "" and mitarbeiterzeile[1] == ""  # BKP/Unternehmen leer


def test_tabellenzeilen_zu_grosser_block_faellt_auf_lose_zeilen_zurueck():
    """Regression (Nutzer-Meldung: "Alle Kontakte" exportieren ergab einen "Internal
    Server Error"): eine verschachtelte Firma-Tabelle, die selbst schon groesser als
    eine ganze Seite ist, kann reportlab auf KEINER Seite platzieren
    (reportlab.platypus.doctemplate.LayoutError). max_block_hoehe faengt genau das ab -
    ein winziger Schwellwert zwingt hier jeden Block in den Fallback, auch einen sonst
    problemlos verschachtelbaren."""
    firmenkontakt = _kontakt(id=1, vorname="", nachname="", firma="Beispiel Bauingenieure AG",
                              kategorie="292 Bauingenieur/in", rolle="",
                              telefonnummern=[{"typ": "work", "nummer": "052 000 00 00"}],
                              emails=[{"typ": "internet", "email": "info@beispiel.ch"}])
    mitarbeiter = _kontakt(id=2, vorname="Astrid", nachname="Beispiel", firma="Beispiel Bauingenieure AG",
                            kategorie="292 Bauingenieur/in", rolle="Partnerin",
                            telefonnummern=[{"typ": "work", "nummer": "052 111 11 11"}],
                            emails=[{"typ": "internet", "email": "beispiel@beispiel.ch"}])
    zeilen, grenzen, verschachtelt = generator._tabellenzeilen(
        [firmenkontakt, mitarbeiter], privates_telefon_zeigen=False,
        private_email_zeigen=False, privatadresse_zeigen=False,
        spaltenbreiten=[50, 50, 50, 50, 50, 50], max_block_hoehe=1,
    )
    assert verschachtelt == []
    assert len(zeilen) == 3  # Kopfzeile + Firmenzeile + 1 Mitarbeiterzeile, lose


def test_kontakte_pdf_riesige_firma_bricht_nicht_ab():
    """End-zu-Ende-Reproduktion des echten Absturzes: eine einzelne Firma mit sehr
    vielen Mitarbeitenden (deren verschachtelter Block dadurch hoeher als jede Seite
    ist) durfte den gesamten Export nicht mehr zum Absturz bringen."""
    mitarbeiter = [
        _kontakt(id=i, vorname=f"Max{i}", nachname=f"Muster{i}", firma="Grosse Firma AG",
                 telefonnummern=[{"typ": "work", "nummer": f"044 000 00 {i:02d}"}],
                 emails=[{"typ": "internet", "email": f"max{i}@firma.ch"}], adressen=[], urls=[])
        for i in range(80)
    ]
    daten = generator.kontakte_pdf("Testliste", mitarbeiter)
    assert daten.startswith(b"%PDF")


# ── Zentrale/allgemeine Telefonnummer bei einer/einem Mitarbeitenden statt bei einem
# eigenen namenlosen Firmenkontakt (Nutzer-Befund) ──────────────────────────────────

def test_zentralen_nummern_sammelt_ueber_alle_kontakte_und_dedupliziert():
    kontakte = [
        _kontakt(id=1, vorname="Anna", nachname="Eins", firma="Firma AG",
                 telefonnummern=[{"typ": "Zentrale", "nummer": "052 000 00 00"},
                                  {"typ": "Direkt", "nummer": "052 111 11 11"}]),
        _kontakt(id=2, vorname="Bob", nachname="Zwei", firma="Firma AG",
                 telefonnummern=[{"typ": "Zentrale", "nummer": "052 000 00 00"}]),  # Dublette
    ]
    assert generator._zentralen_nummern(kontakte) == ["052 000 00 00"]


def test_direktwahl_ohne_zentrale_pdf_schliesst_nur_zentrale_aus():
    """Regression: bei Peter Kunz standen seine eigene Direktnummer UND die
    Zentralennummer in derselben Zelle, weil eine als "Zentrale" getypte Nummer beim
    Telefon technisch als "Direkt" gilt (siehe _telefon_kategorie)."""
    kontakt = _kontakt(telefonnummern=[
        {"typ": "Zentrale", "nummer": "052 213 33 60"},
        {"typ": "Direkt", "nummer": "052 213 33 68"},
    ])
    ergebnis = generator._direktwahl_ohne_zentrale_pdf(kontakt, privates_telefon_zeigen=False)
    assert "052 213 33 68" in ergebnis
    assert "052 213 33 60" not in ergebnis


def test_firmengruppen_zeilen_zieht_zentrale_nummer_von_mitarbeiter_auf_firmenzeile():
    """Nutzer-Befund: die Zentralennummer war nur bei EINER Mitarbeiterin sichtbar
    (weil sie dort eingetragen ist), nicht auf der Firmenzeile "auf Hoehe der
    Webseite, ganz oben". Zusaetzlich darf sie danach nicht mehr in der eigenen Zeile
    dieser Person stehen."""
    mit_zentrale = _kontakt(id=1, vorname="Corinne", nachname="Beispiel", firma="Muster Bau AG",
                             telefonnummern=[{"typ": "Zentrale", "nummer": "052 213 33 60"},
                                              {"typ": "Direkt", "nummer": "052 214 20 24"}])
    andere = _kontakt(id=2, vorname="Reto", nachname="Muster", firma="Muster Bau AG",
                       telefonnummern=[{"typ": "Direkt", "nummer": "052 214 20 37"}])
    zeilen, _, _ = generator._tabellenzeilen(
        [mit_zentrale, andere], privates_telefon_zeigen=False, private_email_zeigen=False, privatadresse_zeigen=False,
    )
    firmenzeile = zeilen[1]
    beispiel_zeile = next(z for z in zeilen[2:] if "Corinne" in z[2].text)

    assert "052 213 33 60" in firmenzeile[4].text  # auf der Firmenzeile
    assert "052 213 33 60" not in beispiel_zeile[4].text  # nicht mehr bei ihr selbst
    assert "052 214 20 24" in beispiel_zeile[4].text  # ihre eigene Direktnummer bleibt


def test_tabellenzeilen_hat_sechs_spalten_keine_eigene_mobil_spalte():
    zeilen, _, _ = generator._tabellenzeilen(
        [_kontakt()], privates_telefon_zeigen=False, private_email_zeigen=False, privatadresse_zeigen=False,
    )
    assert len(zeilen[0]) == 6
    assert [str(p.text) for p in zeilen[0]] == generator._TABELLEN_SPALTEN


def test_webseite_erscheint_nur_auf_firmenzeile_nicht_bei_mitarbeitern():
    firmenkontakt = _kontakt(id=1, vorname="", nachname="", firma="Muster AG", urls=[])
    mitarbeiter = _kontakt(id=2, vorname="Sarina", nachname="Muster", firma="Muster AG",
                            urls=[{"typ": "homepage", "url": "www.muster.ch"}])
    zeilen, _, _ = generator._tabellenzeilen(
        [firmenkontakt, mitarbeiter], privates_telefon_zeigen=False,
        private_email_zeigen=False, privatadresse_zeigen=False,
    )
    firmenzeile, mitarbeiterzeile = zeilen[1], zeilen[2]
    assert "www.muster.ch" in firmenzeile[5].text
    assert mitarbeiterzeile[5] == "" or "www.muster.ch" not in getattr(mitarbeiterzeile[5], "text", "")


def test_bkp_sortier_schluessel_ordnet_numerisch_nicht_alphabetisch():
    # Alphabetisch waere "299" < "297", numerisch muss "297" zuerst kommen.
    schluessel_297 = generator._bkp_sortier_schluessel("297.0 Geometer")
    schluessel_299 = generator._bkp_sortier_schluessel("299 Visualisierung")
    assert schluessel_297 < schluessel_299


def test_bkp_sortier_schluessel_ohne_nummer_kommt_zuerst():
    ohne_nummer = generator._bkp_sortier_schluessel("Bauherrschaft/Kundschaft")
    mit_nummer = generator._bkp_sortier_schluessel("104 Baugespann")
    assert ohne_nummer < mit_nummer


def test_gruppiert_mehrere_personen_derselben_firma_in_einen_block():
    kontakte = [
        _kontakt(id=1, vorname="Astrid", nachname="Beispiel", firma="Beispiel Bauingenieure AG",
                 kategorie="292 Bauingenieur/in", rolle="Partnerin"),
        _kontakt(id=2, vorname="Michael", nachname="Suter", firma="Beispiel Bauingenieure AG",
                 kategorie="292 Bauingenieur/in", rolle="Projektleiter"),
        _kontakt(id=3, vorname="Corina", nachname="Kunz", firma="Beispiel Bauingenieure AG",
                 kategorie="292 Bauingenieur/in", rolle="Bauingenieurin"),
    ]
    gruppen = generator._gruppiere_fuer_export(kontakte)
    assert len(gruppen) == 1
    assert gruppen[0]["funktion"] == "292 Bauingenieur/in"
    assert len(gruppen[0]["firmen"]) == 1
    assert len(gruppen[0]["firmen"][0]["kontakte"]) == 3


def test_gruppiert_sortiert_funktionsgruppen_nach_bkp_nummer():
    kontakte = [
        _kontakt(id=1, firma="Firma A", kategorie="299 Visualisierung"),
        _kontakt(id=2, firma="Firma B", kategorie="104 Baugespann"),
        _kontakt(id=3, firma="Firma C", kategorie="297.0 Geometer"),
    ]
    gruppen = generator._gruppiere_fuer_export(kontakte)
    funktionen = [g["funktion"] for g in gruppen]
    assert funktionen == ["104 Baugespann", "297.0 Geometer", "299 Visualisierung"]


def test_kontakt_mit_zwei_funktionen_erscheint_in_beiden_gruppen():
    """Nutzer-Entscheid: hat jemand in einem Projekt zwei Funktionen (z.B. Architekt
    UND Bauleitung), erscheint er im Export unter BEIDEN - eine Adressliste wird
    ueber die Funktion durchsucht, nicht ueber den Namen."""
    kontakte = [_kontakt(id=1, vorname="Anna", nachname="Muster", firma="Muster AG", funktionen=[
        {"funktion": "291 Architekt/in", "rolle": "Projektleiterin"},
        {"funktion": "291 Bauleitung", "rolle": "Gestalterische Bauleitung"},
    ])]
    gruppen = generator._gruppiere_fuer_export(kontakte)
    funktionen = [g["funktion"] for g in gruppen]
    assert funktionen == ["291 Architekt/in", "291 Bauleitung"]
    # In jeder Gruppe steht die zu DIESER Funktion passende Rolle, nicht irgendeine.
    rolle_architekt = gruppen[0]["firmen"][0]["kontakte"][0]["rolle"]
    rolle_bauleitung = gruppen[1]["firmen"][0]["kontakte"][0]["rolle"]
    assert rolle_architekt == "Projektleiterin"
    assert rolle_bauleitung == "Gestalterische Bauleitung"

    # Auch in der CSV zweimal, mit je eigener Funktion/Rolle-Spalte.
    csv_text = generator.kontakte_csv(kontakte).decode("utf-8-sig")
    zeilen = [z for z in csv_text.strip().splitlines()[1:]]
    assert len(zeilen) == 2
    assert any("291 Architekt/in;Projektleiterin" in z for z in zeilen)
    assert any("291 Bauleitung;Gestalterische Bauleitung" in z for z in zeilen)


def test_export_route_nutzt_konfigurierten_firmennamen(tmp_db, monkeypatch):
    monkeypatch.setattr(settings, "_settings", {"export": {"firmenname": "Muster Architektur AG"}})
    queries.create_kontakt(tmp_db, {"vorname": "Anna", "nachname": "Muster"})

    # Genau ein Format ausgewaehlt -> direkt die PDF-Datei, kein Zip (siehe
    # test_export_einzelnes_format_liefert_datei_ohne_zip).
    r = TestClient(app).post("/export", data={"ordner_id": "", "formate": ["pdf"]})
    assert r.status_code == 200
    assert r.content.startswith(b"%PDF")


def test_export_einzelnes_format_liefert_datei_ohne_zip(tmp_db):
    queries.create_kontakt(tmp_db, {"vorname": "Anna", "nachname": "Muster"})
    client = TestClient(app)

    r_csv = client.post("/export", data={"ordner_id": "", "formate": ["csv"]})
    assert r_csv.headers["content-type"].startswith("text/csv")
    assert r_csv.content.decode("utf-8-sig").startswith(";".join(generator.CSV_SPALTEN))

    r_pdf = client.post("/export", data={"ordner_id": "", "formate": ["pdf"]})
    assert r_pdf.headers["content-type"] == "application/pdf"
    assert r_pdf.content.startswith(b"%PDF")


def test_export_mehrere_formate_liefert_zip(tmp_db):
    queries.create_kontakt(tmp_db, {"vorname": "Anna", "nachname": "Muster"})
    r = TestClient(app).post("/export", data={"ordner_id": "", "formate": ["pdf", "csv"]})
    assert r.headers["content-type"] == "application/zip"
    zf = zipfile.ZipFile(BytesIO(r.content))
    assert len(zf.namelist()) == 2


def test_export_fehler_bei_generierung_zeigt_meldung_statt_absturz(tmp_db, monkeypatch):
    """Nutzer-Meldung: Export von "Alle Kontakte" (kein Ordner gewaehlt) ergab einen
    nackten "Internal Server Error". Welcher genaue Datensatz das ausloest, liess sich
    lokal nicht nachstellen - hier daher zumindest abgesichert, dass ein Fehler
    waehrend der Generierung nicht mehr als rohe Stacktrace-Seite durchschlaegt,
    sondern als verstaendliche Meldung zurueckkommt (Traceback geht ins Server-Log,
    siehe web/export.py::export_erzeugen)."""
    import web.export as export_modul
    queries.create_kontakt(tmp_db, {"vorname": "Anna", "nachname": "Muster"})

    def _wirft(*a, **k):
        raise ValueError("kaputte Testdaten")

    monkeypatch.setattr(export_modul.generator, "kontakte_pdf", _wirft)

    r = TestClient(app).post("/export", data={"ordner_id": "", "formate": ["pdf"]}, follow_redirects=False)
    assert r.status_code == 303
    assert "fehler=generieren" in r.headers["location"]

    r2 = TestClient(app).get(r.headers["location"])
    assert "Export fehlgeschlagen" in r2.text


def test_pdf_export_ignoriert_andere_ordner_zugehoerigkeit():
    # Export ist bereits auf einen Ordner beschraenkt (Titel = Ordnername); ob ein
    # Kontakt noch weiteren Ordnern angehoert, darf im Export nicht auftauchen.
    # Da reportlab-PDFs komprimiert sind (kein direkter Text-Grep moeglich),
    # wird stattdessen der Generator-Quellcode geprueft: er darf das
    # "projekte"-Feld an keiner Stelle lesen/ausgeben.
    import inspect
    quelle = inspect.getsource(generator)
    assert '"projekte"' not in quelle
    assert "'projekte'" not in quelle
    # Smoke-Test: mit zusaetzlichem projekte-Feld im Dict bricht nichts ab.
    daten = generator.kontakte_pdf(
        "Mein Ordner", [_kontakt(projekte=[{"id": 1, "name": "Anderer Ordner"}])]
    )
    assert daten.startswith(b"%PDF")


def test_telefon_mit_typ_allgemein_landet_in_eigener_spalte():
    """Regression: eine als "Allgemein"/"Zentrale" getypte Nummer landete frueher
    zusammen mit der Direktnummer in "Telefon Direkt" - z.B. bei einer/einem
    Mitarbeitenden mit eigener Zentralen-Nummer standen dann zwei Nummern in
    derselben Zelle. Seit 2026-09-29 hat Telefon dafuer eine eigene Spalte,
    analog zu E-Mail/Adresse."""
    import csv as _csv
    import io as _io
    kontakt = _kontakt(telefonnummern=[
        {"typ": "Allgemein", "nummer": "052 999 99 99"},
        {"typ": "Direkt", "nummer": "052 111 11 11"},
    ])
    daten = generator.kontakte_csv([kontakt])
    zeile = list(_csv.DictReader(_io.StringIO(daten.decode("utf-8-sig")), delimiter=";"))[0]
    assert zeile["Telefon Allgemein"] == "052 999 99 99"
    assert zeile["Telefon Direkt"] == "052 111 11 11"


def test_privates_handy_bleibt_im_pdf_ausgeblendet():
    kontakt = _kontakt(telefonnummern=[{"typ": "Privat Handy", "nummer": "079 999 99 99"}])
    assert generator._direktwahl_pdf(kontakt, privates_telefon_zeigen=False) == ""


def test_eigene_privat_kategorie_bleibt_im_pdf_verborgen():
    """Kategorien sind seit /einstellungen/kategorien frei erweiterbar. Eine dort
    angelegte "Privat 2" darf nicht durch die Privatsphaere-Pruefung fallen -
    sonst stuende eine Privatnummer unbemerkt auf der Adressliste, die aus dem
    Haus geht."""
    from export import generator
    assert generator._ist_privat_typ("Privat 2") is True
    assert generator._ist_privat_typ("Privat Handy") is True
    assert generator._ist_privat_typ("Direkt Handy") is False
    assert generator._ist_privat_typ("Zentrale") is False


def test_unbekannte_kategorie_verschwindet_nicht_aus_dem_csv():
    """Fuer eine selbst angelegte Kategorie gibt es keine eigene CSV-Spalte - der
    Wert muss trotzdem irgendwo auftauchen statt still zu fehlen."""
    from export import generator
    kontakt = {"vorname": "Anna", "nachname": "Muster",
               "telefonnummern": [{"typ": "Zentrale", "nummer": "044 111 11 11"}],
               "emails": [], "adressen": [], "urls": []}
    csv_text = generator.kontakte_csv([kontakt]).decode("utf-8-sig")
    assert "044 111 11 11" in csv_text


# ── Darstellungs-Einstellungen (von /einstellungen hierher gezogen) ───────────
# Firmenname, Logo und die sichtbaren Felder wirken sich ausschliesslich auf den
# PDF-Export aus und stehen deshalb auf dieser Seite (Nutzer-Vorgabe).

def _leere_config(monkeypatch, tmp_path):
    config_pfad = tmp_path / "config.yaml"
    config_pfad.write_text("database:\n  path: rubrica.db\n")
    monkeypatch.setattr(settings, "_CONFIG_PATH", config_pfad)
    monkeypatch.setattr(settings, "_settings", {})


def test_export_speichert_firmenname(tmp_db, monkeypatch, tmp_path):
    _leere_config(monkeypatch, tmp_path)
    TestClient(app).post("/export/einstellungen", data={"export_firmenname": "Muster Architektur AG"})
    assert settings.get("export.firmenname") == "Muster Architektur AG"


def test_export_einstellungen_lassen_andere_abschnitte_unberuehrt(tmp_db, monkeypatch, tmp_path):
    """Regression: die allgemeine Einstellungen-Route speichert saemtliche
    Abschnitte auf einmal. Waeren die Export-Felder weiterhin Teil davon (oder
    umgekehrt), wuerde das Speichern hier die Mail-Zugangsdaten leeren."""
    _leere_config(monkeypatch, tmp_path)
    settings.save({"mail": {"host": "imap.beispiel.ch", "username": "rubrica@beispiel.ch"}})

    TestClient(app).post("/export/einstellungen", data={"export_firmenname": "Muster AG"})

    assert settings.get("mail.host") == "imap.beispiel.ch"
    assert settings.get("mail.username") == "rubrica@beispiel.ch"


def test_export_speichert_sichtbare_felder(tmp_db, monkeypatch, tmp_path):
    _leere_config(monkeypatch, tmp_path)
    client = TestClient(app)
    client.post("/export/einstellungen", data={
        "privates_telefon_zeigen": "on", "private_email_zeigen": "on", "privatadresse_zeigen": "on",
    })
    assert settings.get("export.privates_telefon_zeigen") is True
    assert settings.get("export.private_email_zeigen") is True
    assert settings.get("export.privatadresse_zeigen") is True

    # Nicht angehakt -> muss auf False zurueckgesetzt werden (nicht einfach fehlen)
    client.post("/export/einstellungen", data={})
    assert settings.get("export.privates_telefon_zeigen") is False


def test_export_seite_zeigt_checkbox_status(tmp_db, monkeypatch):
    monkeypatch.setattr(settings, "_settings", {"export": {"privates_telefon_zeigen": True}})
    r = TestClient(app).get("/export")
    assert r.status_code == 200
    assert "checked" in r.text.split('name="privates_telefon_zeigen"')[1][:20]


def test_export_seite_zeigt_sichtbare_spalten_immer_ausgeklappt(tmp_db):
    """Nutzer-Vorgabe: der Abschnitt (frueher "Darstellung der PDF-Liste") soll immer
    ausgeklappt sein, ohne Einklappoption - kein <details> mehr dafuer."""
    text = TestClient(app).get("/export").text
    assert "Sichtbare Spalten" in text
    assert "Darstellung der PDF-Liste" not in text
    # Die Felder (z.B. Firmenname) muessen direkt im HTML stehen, nicht hinter einem
    # <details>, das ohne Klick unsichtbar bliebe.
    assert 'name="export_firmenname"' in text
    abschnitt_start = text.index("Sichtbare Spalten")
    assert "<details" not in text[abschnitt_start - 200:abschnitt_start]


def test_logo_upload_wird_gespeichert_und_ausgeliefert(tmp_db, monkeypatch, tmp_path):
    _leere_config(monkeypatch, tmp_path)
    client = TestClient(app)
    bild_bytes = b"\x89PNG\r\n\x1a\n" + b"fake-png-inhalt"
    r = client.post("/export/einstellungen", data={},
                    files={"logo": ("mein-logo.png", bild_bytes, "image/png")}, follow_redirects=False)
    assert r.status_code == 303

    assert 'src="/export/logo"' in client.get("/export").text
    r = client.get("/export/logo")
    assert r.status_code == 200
    assert r.content == bild_bytes


def test_logo_upload_lehnt_unerlaubte_endung_ab(tmp_db, monkeypatch, tmp_path):
    _leere_config(monkeypatch, tmp_path)
    client = TestClient(app)
    client.post("/export/einstellungen", data={},
                files={"logo": ("script.exe", b"nicht ein bild", "application/octet-stream")})
    assert client.get("/export/logo").status_code == 404


def test_logo_entfernen(tmp_db, monkeypatch, tmp_path):
    _leere_config(monkeypatch, tmp_path)
    client = TestClient(app)
    client.post("/export/einstellungen", data={}, files={"logo": ("logo.png", b"echtbild", "image/png")})
    assert client.get("/export/logo").status_code == 200

    client.post("/export/logo/entfernen")
    assert client.get("/export/logo").status_code == 404


def test_bkp_zellen_text_bricht_lange_funktion_an_schraegstrich_statt_im_wort():
    from reportlab.pdfbase import pdfmetrics
    breite = 70  # schmale BKP-Spalte (inkl. 2 x 4 pt Zellenrand)
    text = generator._bkp_zellen_text("Bauherrschaft/Kundschaft", breite)
    assert text == "Bauherrschaft/<br/>Kundschaft"
    for zeile in text.split("<br/>"):
        assert pdfmetrics.stringWidth(zeile, "Helvetica", 8) <= breite - 8
    # passt in die Spalte: unveraendert; Nummer bleibt eine eigene Zeile
    assert generator._bkp_zellen_text("292 Bauingenieur/in", 200) == "292<br/>Bauingenieur/in"


def test_adressliste_dateiname_mit_projektnummer():
    from web.export import _adressliste_basisname
    assert _adressliste_basisname("215 Flurhofstrasse") == "215_Flurhofstrasse_Adressliste"
    assert _adressliste_basisname("Alle Kontakte") == "Alle_Kontakte_Adressliste"


# --- peoplefone Firmen-Telefonbuch (.xlsx ohne Kopfzeile, Spalten A-F) ---

def _xlsx_zeilen(daten: bytes) -> list:
    from openpyxl import load_workbook
    ws = load_workbook(BytesIO(daten)).active
    return [list(r) for r in ws.iter_rows(values_only=True)]


def test_telefon_e164_vereinheitlicht_schweizer_schreibweisen():
    assert generator.telefon_e164("079 123 45 67") == "+41791234567"
    assert generator.telefon_e164("044/123.45.67") == "+41441234567"
    assert generator.telefon_e164("0041 44 123 45 67") == "+41441234567"
    assert generator.telefon_e164("+41 (0)44 123 45 67") == "+41441234567"
    assert generator.telefon_e164("+49 30 1234567") == "+49301234567"
    assert generator.telefon_e164("0049 30 1234567") == "+49301234567"
    # Unklares bleibt unveraendert statt verfaelscht
    assert generator.telefon_e164("044 123 45 67 int. 12") == "044 123 45 67 int. 12"
    assert generator.telefon_e164("") == ""


def test_peoplefone_xlsx_ohne_kopfzeile_spalten_in_peoplefone_reihenfolge():
    kontakt = _kontakt(telefonnummern=[
        {"typ": "Direkt", "nummer": "044 111 11 11"},
        {"typ": "Direkt", "nummer": "044 222 22 22"},
        {"typ": "Direkt Handy", "nummer": "079 333 33 33"},
    ])
    [datei] = generator.kontakte_peoplefone_xlsx([kontakt])
    assert _xlsx_zeilen(datei) == [["Anna", "Muster", "Muster AG", "+41793333333", "+41441111111", None]]


def test_peoplefone_xlsx_zellen_sind_text():
    from openpyxl import load_workbook
    [datei] = generator.kontakte_peoplefone_xlsx([_kontakt()])
    ws = load_workbook(BytesIO(datei)).active
    assert ws.title == "Kontakte"
    assert ws["D1"].number_format == "@"
    assert ws["D1"].data_type == "s"


def test_peoplefone_als_direkt_erfasste_handynummer_kommt_in_mobil():
    kontakt = _kontakt(telefonnummern=[
        {"typ": "Direkt", "nummer": "079 111 11 11"},
        {"typ": "Direkt", "nummer": "044 222 22 22"},
    ])
    assert generator.peoplefone_zeilen([kontakt]) == [
        ["Anna", "Muster", "Muster AG", "+41791111111", "+41442222222", ""]]


def test_peoplefone_geschaeft_faellt_auf_zentrale_zurueck():
    firma = _kontakt(vorname="", nachname="", telefonnummern=[{"typ": "Zentrale", "nummer": "044 999 99 99"}])
    assert generator.peoplefone_zeilen([firma]) == [["", "", "Muster AG", "", "+41449999999", ""]]


def test_peoplefone_privates_handy_immer_privates_festnetz_nur_mit_freigabe():
    kontakt = _kontakt(telefonnummern=[
        {"typ": "Privat", "nummer": "044 555 55 55"},
        {"typ": "Privat Handy", "nummer": "078 666 66 66"},
    ])
    assert generator.peoplefone_zeilen([kontakt]) == [
        ["Anna", "Muster", "Muster AG", "+41786666666", "", ""]]
    assert generator.peoplefone_zeilen([kontakt], private_nummern=True) == [
        ["Anna", "Muster", "Muster AG", "+41786666666", "", "+41445555555"]]


def test_peoplefone_ohne_nummer_entfaellt_und_sortiert_nach_firma():
    ohne = _kontakt(id=2, telefonnummern=[{"typ": "Direkt", "nummer": "-"}])
    b = _kontakt(id=3, firma="Beta AG", telefonnummern=[{"typ": "Direkt", "nummer": "044 1"}])
    a = _kontakt(id=4, firma="alpha GmbH", telefonnummern=[{"typ": "Direkt", "nummer": "044 2"}])
    assert [z[2] for z in generator.peoplefone_zeilen([ohne, b, a])] == ["alpha GmbH", "Beta AG"]


def test_peoplefone_mehr_als_1000_kontakte_auf_mehrere_dateien(monkeypatch):
    monkeypatch.setattr(generator, "PEOPLEFONE_MAX_PRO_IMPORT", 2)
    kontakte = [_kontakt(id=i, firma=f"F{i}", telefonnummern=[{"typ": "Direkt", "nummer": f"044 00{i}"}])
                for i in range(5)]
    teile = generator.kontakte_peoplefone_xlsx(kontakte)
    assert [len(_xlsx_zeilen(d)) for d in teile] == [2, 2, 1]
    assert generator.kontakte_peoplefone_xlsx([]) and _xlsx_zeilen(generator.kontakte_peoplefone_xlsx([])[0]) == []


def test_export_route_peoplefone_liefert_xlsx(tmp_db):
    queries.create_kontakt(tmp_db, {"vorname": "Anna", "nachname": "Muster", "firma": "Muster AG",
                                    "telefonnummern": [{"typ": "Direkt", "nummer": "044 123 45 67"}]})
    r = TestClient(app).post("/export", data={"ordner_id": "", "formate": ["peoplefone"]})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert 'filename="peoplefone_Telefonbuch.xlsx"' in r.headers["content-disposition"]
    assert _xlsx_zeilen(r.content) == [["Anna", "Muster", "Muster AG", None, "+41441234567", None]]


def test_export_route_peoplefone_teilt_in_zip(tmp_db, monkeypatch):
    monkeypatch.setattr(generator, "PEOPLEFONE_MAX_PRO_IMPORT", 1)
    for n in ("Anna", "Beat"):
        queries.create_kontakt(tmp_db, {"vorname": n, "nachname": "X",
                                        "telefonnummern": [{"typ": "Direkt", "nummer": "044 123 45 67"}]})
    r = TestClient(app).post("/export", data={"ordner_id": "", "formate": ["peoplefone"]})
    assert r.headers["content-type"] == "application/zip"
    namen = zipfile.ZipFile(BytesIO(r.content)).namelist()
    assert namen == ["peoplefone_Telefonbuch_Teil1.xlsx", "peoplefone_Telefonbuch_Teil2.xlsx"]
    assert 'filename="peoplefone_Telefonbuch.zip"' in r.headers["content-disposition"]
