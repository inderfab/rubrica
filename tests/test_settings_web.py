import bcrypt
from fastapi.testclient import TestClient

from config import settings
from sync import htpasswd
from web.main import app


def test_einstellungen_formular_zeigt_aktuellen_wert(tmp_db, monkeypatch):
    monkeypatch.setattr(settings, "_settings", {"archivio": {"signatur_db_path": "/pfad/archivio.db", "min_mails": 3}})
    r = TestClient(app).get("/einstellungen")
    assert r.status_code == 200
    assert "/pfad/archivio.db" in r.text
    assert 'value="3"' in r.text


def test_ca_zertifikat_download_ohne_datei_ist_404(tmp_db):
    r = TestClient(app).get("/einstellungen/ca-zertifikat")
    assert r.status_code == 404


def test_ca_zertifikat_download_liefert_datei(tmp_db):
    tls_dir = settings.daten_verzeichnis() / "radicale-tls"
    tls_dir.mkdir(parents=True, exist_ok=True)
    (tls_dir / "ca-cert.pem").write_text("-----BEGIN CERTIFICATE-----\ndummy\n-----END CERTIFICATE-----\n",
                                          encoding="utf-8")

    r = TestClient(app).get("/einstellungen/ca-zertifikat")
    assert r.status_code == 200
    assert b"BEGIN CERTIFICATE" in r.content


def test_einstellungen_seite_zeigt_download_link_nur_wenn_zertifikat_vorhanden(tmp_db):
    r = TestClient(app).get("/einstellungen")
    assert "/einstellungen/ca-zertifikat" not in r.text

    tls_dir = settings.daten_verzeichnis() / "radicale-tls"
    tls_dir.mkdir(parents=True, exist_ok=True)
    (tls_dir / "ca-cert.pem").write_text("dummy", encoding="utf-8")

    r2 = TestClient(app).get("/einstellungen")
    assert "/einstellungen/ca-zertifikat" in r2.text


def test_radicale_sync_button_ohne_konfiguration_meldet_inaktiv(tmp_db, monkeypatch):
    monkeypatch.setattr(settings, "_settings", {"radicale": {"base_url": ""}})
    r = TestClient(app).post("/einstellungen/radicale-sync", follow_redirects=False)
    assert r.status_code == 303
    assert "sync=" in r.headers["location"]


def test_alle_kontakte_loeschen_entfernt_alle_kontakte_behaelt_ordner(tmp_db, monkeypatch):
    from db import queries
    monkeypatch.setattr(settings, "_settings", {"radicale": {"base_url": ""}})
    ordner_id = queries.get_or_create_projekt(tmp_db, "Testordner")
    k1 = queries.create_kontakt(tmp_db, {"vorname": "Anna", "nachname": "Muster"})
    queries.create_kontakt(tmp_db, {"vorname": "Bob", "nachname": "Beispiel"})
    queries.set_kontakt_projekte(tmp_db, k1, [ordner_id])

    r = TestClient(app).post("/einstellungen/alle-kontakte-loeschen", follow_redirects=False)
    assert r.status_code == 303
    assert "reset=" in r.headers["location"]

    assert queries.list_kontakte(tmp_db) == []
    assert len(queries.list_projekte(tmp_db)) == 1  # Ordner bleibt erhalten

    r2 = TestClient(app).get(r.headers["location"])
    assert "2 Kontakte gelöscht" in r2.text


def test_alle_kontakte_loeschen_mit_auch_ordner_entfernt_auch_ordner(tmp_db, monkeypatch):
    from db import queries
    monkeypatch.setattr(settings, "_settings", {"radicale": {"base_url": ""}})
    queries.get_or_create_projekt(tmp_db, "Testordner")
    queries.create_kontakt(tmp_db, {"vorname": "Anna", "nachname": "Muster"})

    r = TestClient(app).post("/einstellungen/alle-kontakte-loeschen", data={"auch_ordner": "1"},
                              follow_redirects=False)
    assert r.status_code == 303

    assert queries.list_kontakte(tmp_db) == []
    assert queries.list_projekte(tmp_db) == []

    r2 = TestClient(app).get(r.headers["location"])
    assert "1 Kontakte und 1 Ordner gelöscht" in r2.text


def test_mail_test_ohne_konfiguration_meldet_kein_server(tmp_db, monkeypatch):
    monkeypatch.setattr(settings, "_settings", {"mail": {"host": ""}})
    r = TestClient(app).post("/einstellungen/mail-test", follow_redirects=False)
    assert r.status_code == 303
    assert "mail=" in r.headers["location"]

    r2 = TestClient(app).get(r.headers["location"])
    assert "Kein IMAP-Server konfiguriert" in r2.text


def test_mail_pruefen_ruft_mail_intake_auf(tmp_db, monkeypatch):
    import web.settings as settings_modul

    monkeypatch.setattr(settings_modul.mail_intake, "pruefe_mail_eingang", lambda conn: {
        "aktiv": True, "gefunden": 3, "neu": 2, "fehler": 1,
    })

    r = TestClient(app).post("/einstellungen/mail-pruefen", follow_redirects=False)
    assert r.status_code == 303
    r2 = TestClient(app).get(r.headers["location"])
    assert "2 neue" in r2.text
    assert "1 Nachrichten übersprungen" in r2.text


def test_einstellungen_speichern_schreibt_config(tmp_db, monkeypatch, tmp_path):
    config_pfad = tmp_path / "config.yaml"
    config_pfad.write_text("database:\n  path: rubrica.db\n")
    monkeypatch.setattr(settings, "_CONFIG_PATH", config_pfad)
    monkeypatch.setattr(settings, "_settings", {})

    r = TestClient(app).post("/einstellungen", data={
        "archivio_signatur_db_path": "/neuer/pfad/archivio.db",
        "archivio_min_mails": "5",
        "backup_pfad": "/Volumes/NAS/Rubrica-Backup",
    }, follow_redirects=False)
    assert r.status_code == 303
    assert "gespeichert=1" in r.headers["location"]

    assert settings.get("archivio.signatur_db_path") == "/neuer/pfad/archivio.db"
    assert settings.get("archivio.min_mails") == 5
    assert settings.get("backup.pfad") == "/Volumes/NAS/Rubrica-Backup"


def test_einstellungen_formular_zeigt_radicale_werte_im_klartext(tmp_db, monkeypatch):
    # Benutzername/Adressbuch-Pfad sind fest verdrahtet (siehe sync/radicale.py) -
    # die Seite zeigt immer "rubrica", unabhaengig davon, was (noch) in config.yaml
    # steht (z.B. Reste einer alten Installation).
    from web import settings as settings_modul
    monkeypatch.setattr(settings_modul, "_hostname_local", lambda: "windows.local")
    monkeypatch.setattr(settings, "_settings", {"radicale": {
        "base_url": "https://127.0.0.1:8443", "username": "contact", "password": "geheim123",
    }})
    r = TestClient(app).get("/einstellungen")
    assert r.status_code == 200
    assert "https://127.0.0.1:8443" in r.text
    assert "/rubrica/kontakte/" in r.text
    assert "geheim123" in r.text
    assert "contact" not in r.text
    # Regression: die fuer Kontakte.app relevante Adresse (Rechnername) soll
    # sichtbar sein, nicht nur die interne Loopback-Adresse (siehe Nutzer-Feedback:
    # "die Serveradresse die intern verwendet wird interessiert ja niemanden").
    assert "windows.local" in r.text


def test_einstellungen_speichern_schreibt_radicale_config(tmp_db, monkeypatch, tmp_path):
    config_pfad = tmp_path / "config.yaml"
    config_pfad.write_text("database:\n  path: rubrica.db\n")
    monkeypatch.setattr(settings, "_CONFIG_PATH", config_pfad)
    monkeypatch.setattr(settings, "_settings", {})

    r = TestClient(app).post("/einstellungen", data={
        "radicale_base_url": "https://127.0.0.1:8443",
        "radicale_password": "neuespasswort",
    }, follow_redirects=False)
    assert r.status_code == 303

    assert settings.get("radicale.base_url") == "https://127.0.0.1:8443"
    assert settings.get("radicale.password") == "neuespasswort"

    # Kernpunkt des Bugfixes: das Passwort muss auch in der htpasswd-Datei landen
    # (Server-Auth), nicht nur in config.yaml (Client-Push) - sonst schlaegt der
    # Login von Kontakte.app fehl. Der Benutzername ist dabei immer "rubrica" (fest
    # verdrahtet), unabhaengig vom macOS-Konto der jeweiligen Maschine.
    inhalt = htpasswd.htpasswd_pfad().read_text(encoding="utf-8").strip()
    login, digest = inhalt.split(":", maxsplit=1)
    assert login == "rubrica"
    assert bcrypt.checkpw(b"neuespasswort", digest.encode("ascii"))


def test_einstellungen_speichern_ignoriert_versuchte_aenderung_von_benutzername(tmp_db, monkeypatch, tmp_path):
    """radicale_username/radicale_addressbook_path werden vom Formular gar nicht
    mehr gelesen (siehe web/settings.py) - selbst ein von Hand geschicktes POST mit
    diesen Feldern darf keine Wirkung haben. Verhindert den bereits aufgetretenen
    owner_only-Mismatch-Bug strukturell, nicht nur per UI-Einschraenkung."""
    config_pfad = tmp_path / "config.yaml"
    config_pfad.write_text("database:\n  path: rubrica.db\n")
    monkeypatch.setattr(settings, "_CONFIG_PATH", config_pfad)
    monkeypatch.setattr(settings, "_settings", {})

    TestClient(app).post("/einstellungen", data={
        "radicale_username": "contact",
        "radicale_addressbook_path": "/contact/kontakte/",
        "radicale_password": "neuespasswort",
    }, follow_redirects=False)

    assert settings.get("radicale.username") is None
    assert settings.get("radicale.addressbook_path") is None
    inhalt = htpasswd.htpasswd_pfad().read_text(encoding="utf-8").strip()
    login, _ = inhalt.split(":", maxsplit=1)
    assert login == "rubrica"


def test_einstellungen_speichern_zeigt_bestaetigung(tmp_db, monkeypatch, tmp_path):
    config_pfad = tmp_path / "config.yaml"
    config_pfad.write_text("database:\n  path: rubrica.db\n")
    monkeypatch.setattr(settings, "_CONFIG_PATH", config_pfad)
    monkeypatch.setattr(settings, "_settings", {})

    client = TestClient(app)
    client.post("/einstellungen", data={"archivio_signatur_db_path": "", "archivio_min_mails": "2"})
    r = client.get("/einstellungen?gespeichert=1")
    assert "Gespeichert" in r.text


# Logo und Export-Darstellung liegen seit 2026-08-06 auf der Export-Seite -
# die zugehoerigen Tests stehen in tests/test_export.py.


# ── Kategorien fuer Telefon/E-Mail ────────────────────────────────────────────
# Die Auswahl im Kontaktformular ist bewusst ein reines Dropdown ohne Freitext
# (Nutzer-Vorgabe, sonst entsteht wieder Wildwuchs) - neue Kategorien koennen
# deshalb nur ueber diese Seite entstehen.

def test_kategorien_seite_zeigt_liste_und_bestandswerte(tmp_db):
    from db import queries
    queries.create_kontakt(tmp_db, {
        "vorname": "Anna", "nachname": "Muster",
        "telefonnummern": [{"typ": "Direkt", "nummer": "044 111 11 11"},
                           {"typ": "Zentrale", "nummer": "044 222 22 22"}],
    })

    r = TestClient(app).get("/einstellungen/kategorien")
    assert r.status_code == 200
    for standard in settings.TELEFON_TYPEN_STANDARD:
        assert f'value="{standard}"' in r.text
    # "Zentrale" gehoert nicht zur Auswahl, muss aber sichtbar sein, damit man den
    # Ausreisser ueberhaupt bemerkt und einsortieren kann.
    assert "Zentrale" in r.text


def test_kategorie_hinzufuegen_erscheint_im_kontaktformular(tmp_db):
    client = TestClient(app)
    client.post("/einstellungen/kategorien", data={
        "feld": "telefon", "original": ["Direkt", ""], "name": ["Direkt", "Zentrale"],
    }, follow_redirects=False)

    assert settings.telefon_typen() == ["Direkt", "Zentrale"]
    r = client.get("/kontakte/neu")
    assert '<option value="Zentrale"' in r.text


def test_kategorie_umbenennen_zieht_den_bestand_mit(tmp_db):
    from db import queries
    kontakt_id = queries.create_kontakt(tmp_db, {
        "vorname": "Anna", "nachname": "Muster",
        "telefonnummern": [{"typ": "Direkt", "nummer": "044 111 11 11"}],
    })

    TestClient(app).post("/einstellungen/kategorien", data={
        "feld": "telefon", "original": ["Direkt"], "name": ["Arbeit"],
    }, follow_redirects=False)

    assert settings.telefon_typen()[0] == "Arbeit"
    assert queries.get_kontakt(tmp_db, kontakt_id)["telefonnummern"][0]["typ"] == "Arbeit"


def test_benutzte_kategorie_wird_nicht_entfernt(tmp_db):
    """Sonst haetten die betroffenen Eintraege eine Kategorie, die es zur Auswahl
    nicht mehr gibt - und das blosse Speichern des Kontakts wuerde sie still auf
    einen anderen Wert setzen."""
    from db import queries
    queries.create_kontakt(tmp_db, {
        "vorname": "Anna", "nachname": "Muster",
        "telefonnummern": [{"typ": "Privat", "nummer": "079 111 11 11"}],
    })

    r = TestClient(app).post("/einstellungen/kategorien", data={
        "feld": "telefon", "original": ["Direkt"], "name": ["Direkt"],
    }, follow_redirects=False)

    assert "Privat" in settings.telefon_typen()
    assert "Privat" in r.headers["location"]


def test_unbenutzte_kategorie_laesst_sich_entfernen(tmp_db):
    TestClient(app).post("/einstellungen/kategorien", data={
        "feld": "telefon", "original": ["Direkt", "Privat"], "name": ["Direkt", "Privat"],
    }, follow_redirects=False)

    assert settings.telefon_typen() == ["Direkt", "Privat"]


def test_leere_liste_faellt_auf_die_standardwerte_zurueck(tmp_db):
    """Ein leeres Dropdown wuerde beim naechsten Speichern eines Kontakts alle
    Kategorien loeschen."""
    TestClient(app).post("/einstellungen/kategorien", data={"feld": "telefon"},
                          follow_redirects=False)
    assert settings.telefon_typen() == settings.TELEFON_TYPEN_STANDARD


def test_bestandswert_laesst_sich_einer_kategorie_zuordnen(tmp_db):
    from db import queries
    kontakt_id = queries.create_kontakt(tmp_db, {
        "vorname": "Anna", "nachname": "Muster",
        "emails": [{"typ": "work", "email": "anna@beispiel.ch"}],
    })

    TestClient(app).post("/einstellungen/kategorien/umbenennen", data={
        "feld": "email", "alter_wert": "work", "neuer_wert": "Direkt",
    }, follow_redirects=False)

    assert queries.get_kontakt(tmp_db, kontakt_id)["emails"][0]["typ"] == "Direkt"
    assert "work" not in settings.email_typen()


def test_kontaktformular_behaelt_nicht_konfigurierten_bestandswert(tmp_db):
    """Regression: ein <select> ohne passende Option zeigt kommentarlos die erste
    an - Oeffnen und Speichern haette die Kategorie des Kontakts still veraendert."""
    from db import queries
    kontakt_id = queries.create_kontakt(tmp_db, {
        "vorname": "Anna", "nachname": "Muster",
        "telefonnummern": [{"typ": "Zentrale", "nummer": "044 111 11 11"}],
    })

    r = TestClient(app).get(f"/kontakte/{kontakt_id}/bearbeiten")
    assert r.status_code == 200
    assert '<option value="Zentrale" selected>' in r.text


def test_carddav_felder_haengen_am_einstellungen_formular(tmp_db):
    """Der CardDAV-Block steht ueber dem Speichern-Formular und ist per
    form="einstellungen-form" damit verbunden. Ohne diese Verknuepfung wuerde das
    Feld beim Speichern fehlen - und die Route setzt ein fehlendes Passwort auf
    leer, womit sich jede Station stillschweigend nicht mehr anmelden koennte."""
    r = TestClient(app).get("/einstellungen")
    assert r.status_code == 200
    for feld in ("radicale_password", "radicale_base_url"):
        block = r.text.split(f'name="{feld}"')[0].rsplit("<input", 1)[1] + \
                r.text.split(f'name="{feld}"')[1].split(">")[0]
        assert 'form="einstellungen-form"' in block, feld


def test_einstellungen_speichern_laesst_export_werte_unberuehrt(tmp_db, monkeypatch, tmp_path):
    """Gegenstueck zum Test auf der Export-Seite: die Export-Felder stehen nicht
    mehr in diesem Formular und duerfen von hier aus nicht geleert werden."""
    config_pfad = tmp_path / "config.yaml"
    config_pfad.write_text("database:\n  path: rubrica.db\n")
    monkeypatch.setattr(settings, "_CONFIG_PATH", config_pfad)
    monkeypatch.setattr(settings, "_settings", {})
    settings.save({"export": {"firmenname": "Muster AG", "privates_telefon_zeigen": True}})

    TestClient(app).post("/einstellungen", data={"archivio_signatur_db_path": "", "archivio_min_mails": "2"})

    assert settings.get("export.firmenname") == "Muster AG"
    assert settings.get("export.privates_telefon_zeigen") is True


def test_verlauf_uebersicht_zeigt_aenderungen_quer_ueber_kontakte(tmp_db):
    """Nutzer-Anlass: der Verlauf am einzelnen Kontakt verlangt, jeden Kontakt
    einzeln zu oeffnen - "ich brauche nur eine globale liste ... nicht jeden
    einzelnen kontakt anwaehlen und es pruefen das macht keinen sinn." """
    from db import queries
    a = queries.create_kontakt(tmp_db, {"vorname": "Anna", "nachname": "Muster"})
    b = queries.create_kontakt(tmp_db, {"vorname": "Bruno", "nachname": "Beispiel"})
    queries.update_kontakt(tmp_db, a, {**queries.get_kontakt(tmp_db, a), "firma": "Neue Firma A"})
    queries.update_kontakt(tmp_db, b, {**queries.get_kontakt(tmp_db, b), "firma": "Neue Firma B"})

    r = TestClient(app).get("/einstellungen/verlauf")
    assert r.status_code == 200
    assert "Anna Muster" in r.text
    assert "Bruno Beispiel" in r.text
    assert "Neue Firma A" in r.text
    assert "Neue Firma B" in r.text
    assert f"/kontakte/{a}/bearbeiten" in r.text
    assert f"/kontakte/{a}/verlauf/" in r.text and "wiederherstellen-flyover" in r.text


def test_verlauf_uebersicht_ohne_aenderungen_ist_leer(tmp_db):
    from db import queries
    queries.create_kontakt(tmp_db, {"vorname": "Anna", "nachname": "Muster"})
    r = TestClient(app).get("/einstellungen/verlauf")
    assert r.status_code == 200
    assert "Noch keine Änderungen aufgezeichnet" in r.text


def test_aufraeumen_zeigt_namensdubletten_und_gemeinsame_angaben(tmp_db):
    """Nutzer-Meldung nach dem Wiederherstellen verlorener Kontakte: "irgendwie muss
    ich all die kontakte die nun falsch sind wieder korrigieren". Bei 1500 Kontakten
    ist das von Hand aussichtslos - die Verdachtsfälle müssen beieinanderstehen."""
    from db import queries
    a = queries.create_kontakt(tmp_db, {"vorname": "Anna", "nachname": "Muster", "firma": "Muster AG",
                                        "emails": [{"typ": "Direkt", "email": "gemeinsam@beispiel.ch"}]})
    queries.create_kontakt(tmp_db, {"vorname": "Anna", "nachname": "Muster", "firma": ""})
    queries.create_kontakt(tmp_db, {"vorname": "Bruno", "nachname": "Beispiel",
                                    "emails": [{"typ": "Direkt", "email": "GEMEINSAM@beispiel.ch"}]})

    r = TestClient(app).get("/einstellungen/aufraeumen")
    assert r.status_code == 200
    assert "Gleicher Name mehrfach (1)" in r.text
    assert "E-Mail-Adresse bei mehreren Kontakten (1)" in r.text
    assert f"/kontakte/{a}/bearbeiten" in r.text


def test_aufraeumen_entfernt_eine_angabe_nur_bei_einem_kontakt(tmp_db, monkeypatch):
    from db import queries
    from sync import radicale
    monkeypatch.setattr(radicale, "_client", lambda: None)
    a = queries.create_kontakt(tmp_db, {"vorname": "Anna", "nachname": "Muster",
                                        "emails": [{"typ": "Direkt", "email": "gemeinsam@beispiel.ch"}]})
    b = queries.create_kontakt(tmp_db, {"vorname": "Bruno", "nachname": "Beispiel",
                                        "emails": [{"typ": "Direkt", "email": "gemeinsam@beispiel.ch"}]})
    eintrag_id = queries.get_kontakt(tmp_db, b)["emails"][0]["id"]

    r = TestClient(app).post("/einstellungen/aufraeumen/angabe-loeschen",
                             data={"feld": "E-Mail", "eintrag_id": str(eintrag_id)},
                             follow_redirects=False)

    assert r.status_code == 303
    assert queries.get_kontakt(tmp_db, b)["emails"] == []
    assert len(queries.get_kontakt(tmp_db, a)["emails"]) == 1, "der andere Eintrag muss bleiben"


def test_aufraeumen_haakt_geprueften_fall_ab(tmp_db):
    """Nutzer-Meldung: „sind zwei personen die zufällig gleich heissen. ist aber
    korrekt". Ohne die Möglichkeit, so einen Fall abzuhaken, täuscht die Liste bei
    jedem Aufruf erneut Arbeit vor."""
    from db import queries
    queries.create_kontakt(tmp_db, {"vorname": "Anna", "nachname": "Muster", "firma": "A AG"})
    queries.create_kontakt(tmp_db, {"vorname": "Anna", "nachname": "Muster", "firma": "B AG"})

    schluessel = queries.doppelte_kontakte(tmp_db)[0]["schluessel"]
    r = TestClient(app).post("/einstellungen/aufraeumen/erledigt",
                             data={"schluessel": schluessel}, follow_redirects=False)

    assert r.status_code == 303
    assert queries.doppelte_kontakte(tmp_db) == []
    # Abgehakt heisst geprüft, nicht geändert - beide Kontakte stehen weiterhin da.
    assert len(queries.list_kontakte(tmp_db)) == 2


def test_aufraeumen_ignoriert_platzhalter_statt_echter_adressen(tmp_db):
    """Regression (Nutzer-Meldung: ein Eintrag ohne erkennbaren Wert, mehrfach
    gelistet): im Altbestand steht bei vielen Kontakten „-" statt einer Adresse.
    Als Dublette gemeldet flutet das die Liste mit Scheintreffern."""
    from db import queries
    for firma in ("A AG", "B AG", "C AG"):
        queries.create_kontakt(tmp_db, {"vorname": "", "nachname": "", "firma": firma,
                                        "emails": [{"typ": "Direkt", "email": "-"}],
                                        "telefonnummern": [{"typ": "Direkt", "nummer": "-"}]})

    assert queries.mehrfach_verwendete_angaben(tmp_db) == []


def test_aufraeumen_zeigt_den_wert_bei_jeder_gruppe(tmp_db):
    """Vorher stand der Wert nur in der ersten Zeile, die übrigen hingen ohne Bezug
    darunter (Nutzer-Meldung: „man kann nur entfernen aber es fehlt der Kontext")."""
    from db import queries
    queries.create_kontakt(tmp_db, {"vorname": "Anna", "nachname": "Muster",
                                    "emails": [{"typ": "Direkt", "email": "geteilt@beispiel.ch"}]})
    queries.create_kontakt(tmp_db, {"vorname": "Bruno", "nachname": "Beispiel",
                                    "emails": [{"typ": "Direkt", "email": "geteilt@beispiel.ch"}]})

    text = TestClient(app).get("/einstellungen/aufraeumen").text
    assert "<legend>geteilt@beispiel.ch</legend>" in text
    assert "Anna Muster" in text and "Bruno Beispiel" in text
    assert text.count("bearbeiten-flyover") >= 2


def test_einstellungen_speichern_schreibt_smtp_config(tmp_db, monkeypatch, tmp_path):
    config_pfad = tmp_path / "config.yaml"
    config_pfad.write_text("database:\n  path: rubrica.db\n")
    monkeypatch.setattr(settings, "_CONFIG_PATH", config_pfad)
    monkeypatch.setattr(settings, "_settings", {})

    r = TestClient(app).post("/einstellungen", data={
        "smtp_host": "smtp.beispiel.ch", "smtp_port": "465",
        "smtp_username": "rubrica@beispiel.ch", "smtp_password": "geheim",
        "smtp_empfaenger": "fi@beispiel.ch",
        "smtp_empfaenger2": "vertretung@beispiel.ch", "smtp_eskalation_tage": "7",
    }, follow_redirects=False)
    assert r.status_code == 303

    assert settings.get("smtp.host") == "smtp.beispiel.ch"
    assert settings.get("smtp.port") == 465
    assert settings.get("smtp.username") == "rubrica@beispiel.ch"
    assert settings.get("smtp.password") == "geheim"
    assert settings.get("smtp.empfaenger") == "fi@beispiel.ch"
    assert settings.get("smtp.empfaenger2") == "vertretung@beispiel.ch"
    assert settings.get("smtp.eskalation_tage") == 7


def test_einstellungen_formular_zeigt_eskalation_dropdown_ausgewaehlt(tmp_db, monkeypatch):
    monkeypatch.setattr(settings, "_settings", {"smtp": {"empfaenger2": "vertretung@beispiel.ch", "eskalation_tage": 7}})
    text = TestClient(app).get("/einstellungen").text
    ausschnitt = text[text.index('value="7"'):text.index('value="7"') + 30]
    assert "selected" in ausschnitt


def test_erinnerung_test_ohne_konfiguration_meldet_kein_server(tmp_db, monkeypatch):
    monkeypatch.setattr(settings, "_settings", {"smtp": {"host": ""}})
    r = TestClient(app).post("/einstellungen/erinnerung-test", follow_redirects=False)
    assert r.status_code == 303
    assert "erinnerung=" in r.headers["location"]

    r2 = TestClient(app).get(r.headers["location"])
    assert "Kein SMTP-Server konfiguriert" in r2.text


def test_erinnerung_pruefen_ruft_mail_erinnerung_auf(tmp_db, monkeypatch):
    import web.settings as settings_modul

    monkeypatch.setattr(settings_modul.mail_erinnerung, "sende_erinnerung", lambda conn: {
        "aktiv": True, "anzahl": 3,
    })

    r = TestClient(app).post("/einstellungen/erinnerung-pruefen", follow_redirects=False)
    assert r.status_code == 303
    r2 = TestClient(app).get(r.headers["location"])
    assert "3 Vorschlägen verschickt" in r2.text


# ── Automatisches Speichern (Nutzer-Meldung: beim Klick auf "Testmail senden" waren
# gerade erst eingegebene, noch nicht gespeicherte Werte danach weg) ─────────────────

def test_htmx_anfrage_an_einstellungen_liefert_schnipsel_statt_redirect(tmp_db, monkeypatch, tmp_path):
    """Bei einer htmx-Anfrage (automatisches Speichern bei Feldaenderung) darf keine
    Seiten-Neuladung passieren - sonst klappen aufgeklappte <details> wieder zu und die
    Seite springt nach oben (Nutzer-Meldung)."""
    config_pfad = tmp_path / "config.yaml"
    config_pfad.write_text("database:\n  path: rubrica.db\n")
    monkeypatch.setattr(settings, "_CONFIG_PATH", config_pfad)
    monkeypatch.setattr(settings, "_settings", {})

    r = TestClient(app).post("/einstellungen", data={"backup_pfad": "/Volumes/NAS"},
                              headers={"HX-Request": "true"})
    assert r.status_code == 200
    assert "Gespeichert" in r.text
    assert "<html" not in r.text.lower()  # nur das Schnipsel, keine ganze Seite
    assert settings.get("backup.pfad") == "/Volumes/NAS"


def test_htmx_anfrage_an_aktions_knopf_speichert_zuerst_das_formular(tmp_db, monkeypatch, tmp_path):
    """Regression: "Testmail senden" (und die anderen Aktions-Knoepfe) testeten bisher
    nur den zuletzt GESPEICHERTEN Stand, nicht die gerade im Formular eingegebenen,
    noch nicht gespeicherten Werte - genau das war die Nutzer-Meldung."""
    config_pfad = tmp_path / "config.yaml"
    config_pfad.write_text("database:\n  path: rubrica.db\n")
    monkeypatch.setattr(settings, "_CONFIG_PATH", config_pfad)
    monkeypatch.setattr(settings, "_settings", {})

    r = TestClient(app).post("/einstellungen/erinnerung-test", data={
        "smtp_host": "smtp.beispiel.ch", "smtp_port": "465", "smtp_empfaenger": "muster@muster.ch",
    }, headers={"HX-Request": "true"})

    assert r.status_code == 200
    assert "<html" not in r.text.lower()
    # Die eben erst eingegebenen (nicht vorher gespeicherten) Werte sind jetzt persistiert.
    assert settings.get("smtp.host") == "smtp.beispiel.ch"
    assert settings.get("smtp.empfaenger") == "muster@muster.ch"


def test_ohne_htmx_bleibt_der_redirect_bestehen(tmp_db, monkeypatch):
    """Fallback ausserhalb von htmx (z.B. direkter POST ohne JS) - unveraendertes
    Verhalten wie vor der Umstellung auf automatisches Speichern."""
    monkeypatch.setattr(settings, "_settings", {"smtp": {"host": ""}})
    r = TestClient(app).post("/einstellungen/erinnerung-test", follow_redirects=False)
    assert r.status_code == 303
    assert "erinnerung=" in r.headers["location"]


def test_passwort_felder_zeigen_klartext_nicht_an(tmp_db, monkeypatch):
    """Nutzer-Meldung: das Passwort soll nicht im Klartext angezeigt werden - die
    Eingabefelder muessen type="password" sein (der Wert bleibt im HTML-Attribut
    enthalten, wie zuvor, nur die Anzeige im Browser ist maskiert)."""
    monkeypatch.setattr(settings, "_settings", {
        "mail": {"password": "mailgeheim"},
        "smtp": {"password": "smtpgeheim"},
        "radicale": {"password": "radicalegeheim"},
    })
    text = TestClient(app).get("/einstellungen").text
    for feldname, wert in [("mail_password", "mailgeheim"), ("smtp_password", "smtpgeheim"),
                            ("radicale_password", "radicalegeheim")]:
        ausschnitt = text[text.index(f'name="{feldname}"') - 40:text.index(f'name="{feldname}"') + 40]
        assert 'type="password"' in ausschnitt
        assert wert in text  # Wert bleibt im HTML (fuer erneutes Speichern), nur maskiert angezeigt


def test_smtp_empfaenger_platzhalter_ist_generisch_nicht_persoenlich(tmp_db):
    """Nutzer-Meldung: "fi" ist mein persönlicher Kürzel, nicht als Platzhalter
    verwenden - immer ein generisches Beispiel wie bei den anderen Feldern."""
    text = TestClient(app).get("/einstellungen").text
    assert "muster@muster.ch" in text
    assert "fi@" not in text


def test_passwortfelder_bleiben_maskiert_sind_aber_einblend_und_kopierbar(tmp_db, monkeypatch):
    """Nutzer-Meldung: seit die Passwoerter maskiert sind (1.32.1), liess sich das
    Radicale-Passwort nicht mehr kopieren, um eine weitere Station einzurichten - ein
    type=password-Feld erlaubt dem Browser kein Kopieren. Standard bleibt maskiert,
    "Anzeigen" und "Kopieren" gibt es bei jedem der drei Passwortfelder."""
    import re
    monkeypatch.setattr(settings, "_settings", {"radicale": {"password": "geheim-123"}})
    html = TestClient(app).get("/einstellungen").text
    for name in ("radicale_password", "mail_password", "smtp_password"):
        zeile = re.search(r'<div class="pw-zeile">(?:(?!</div>).)*name="%s"(?:(?!</div>).)*</div>' % name,
                          html, re.S)
        assert zeile, name
        assert 'type="password"' in zeile.group(0)
        assert 'data-pw="anzeigen"' in zeile.group(0)
        assert 'data-pw="kopieren"' in zeile.group(0)
    assert 'type="text" name="radicale_password"' not in html
