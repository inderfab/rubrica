"""Einstellbarer Takt des Abgleichs mit Kontakte.app (siehe
kontakte_app_intake.abgleich_intervall_sekunden). Nutzer-Vorgabe: tagsueber (7-18 Uhr)
alle 5/10/30 Minuten, nachts nicht/stuendlich/alle 30 Minuten - jeder Durchlauf fragt
Radicale pro Kontakt einmal an und muss nicht rund um die Uhr im Fuenf-Minuten-Takt laufen."""
from datetime import datetime

from fastapi.testclient import TestClient

import kontakte_app_intake as intake
from config import settings
from web import main
from web.main import app


def _um(stunde, minute=0):
    return datetime(2026, 10, 26, stunde, minute)


def _einstellung(monkeypatch, **abgleich):
    monkeypatch.setattr(settings, "_settings", {"abgleich": abgleich} if abgleich else {})


def test_vorgabe_tag_10_minuten_nacht_stuendlich(monkeypatch):
    _einstellung(monkeypatch)
    assert intake.abgleich_intervall_sekunden(_um(12)) == 10 * 60
    assert intake.abgleich_intervall_sekunden(_um(23)) == 60 * 60


def test_tagesfenster_ist_von_bis_exklusiv(monkeypatch):
    _einstellung(monkeypatch)
    assert intake.abgleich_intervall_sekunden(_um(6, 59)) == 60 * 60
    assert intake.abgleich_intervall_sekunden(_um(7, 0)) == 10 * 60
    assert intake.abgleich_intervall_sekunden(_um(17, 59)) == 10 * 60
    assert intake.abgleich_intervall_sekunden(_um(18, 0)) == 60 * 60


def test_nacht_nicht_abgleichen(monkeypatch):
    _einstellung(monkeypatch, nacht_minuten=0)
    assert intake.abgleich_intervall_sekunden(_um(3)) is None
    assert intake.abgleich_faellig(_um(3), None) is False
    assert intake.abgleich_faellig(_um(3), 10 ** 6) is False
    assert intake.abgleich_intervall_sekunden(_um(9)) == 10 * 60


def test_alle_auswahlwerte(monkeypatch):
    for tag in (5, 10, 30):
        _einstellung(monkeypatch, tag_minuten=tag)
        assert intake.abgleich_intervall_sekunden(_um(10)) == tag * 60
    for nacht in (30, 60):
        _einstellung(monkeypatch, nacht_minuten=nacht)
        assert intake.abgleich_intervall_sekunden(_um(22)) == nacht * 60


def test_eigenes_tagesfenster(monkeypatch):
    _einstellung(monkeypatch, tag_von=8, tag_bis=17)
    assert intake.abgleich_intervall_sekunden(_um(7, 30)) == 60 * 60
    assert intake.abgleich_intervall_sekunden(_um(8)) == 10 * 60
    assert intake.abgleich_intervall_sekunden(_um(17)) == 60 * 60


def test_ungueltige_werte_fallen_auf_die_vorgabe_zurueck(monkeypatch):
    _einstellung(monkeypatch, tag_minuten=1, nacht_minuten=7, tag_von=20, tag_bis=5)
    assert intake.abgleich_intervall_sekunden(_um(12)) == 10 * 60
    assert intake.abgleich_intervall_sekunden(_um(23)) == 60 * 60
    _einstellung(monkeypatch, tag_minuten="abc", nacht_minuten=None)
    assert intake.abgleich_intervall_sekunden(_um(12)) == 10 * 60


def test_faellig_erst_nach_dem_intervall(monkeypatch):
    _einstellung(monkeypatch)
    assert intake.abgleich_faellig(_um(10), None) is True
    assert intake.abgleich_faellig(_um(10), 599) is False
    assert intake.abgleich_faellig(_um(10), 600) is True


def test_beim_wechsel_in_den_tag_sofort_faellig(monkeypatch):
    _einstellung(monkeypatch)
    assert intake.abgleich_faellig(_um(6, 59), 30 * 60) is False
    assert intake.abgleich_faellig(_um(7, 0), 31 * 60) is True


# ── Takt im Hintergrund-Thread ────────────────────────────────────────────────

def _zaehler(monkeypatch):
    aufrufe = {"abgleich": 0, "erinnerung": 0, "mail": 0}
    monkeypatch.setattr(main, "_kontakte_app_abgleichen", lambda: aufrufe.__setitem__("abgleich", aufrufe["abgleich"] + 1))
    monkeypatch.setattr(main, "_erinnerungen_senden", lambda: aufrufe.__setitem__("erinnerung", aufrufe["erinnerung"] + 1))
    monkeypatch.setattr(main, "_mail_eingang_pruefen", lambda: aufrufe.__setitem__("mail", aufrufe["mail"] + 1))
    return aufrufe


def test_schritt_laeuft_abgleich_nur_wenn_faellig(monkeypatch):
    _einstellung(monkeypatch)
    aufrufe = _zaehler(monkeypatch)
    zustand = {}
    for minute in range(0, 31):  # Mittag, minuetlicher Tick
        main._ueberwachung_schritt(zustand, _um(12, minute), 1000.0 + minute * 60)
    assert aufrufe["abgleich"] == 4          # 0, 10, 20, 30
    assert aufrufe["erinnerung"] == 7        # 0, 5, ... 30
    assert aufrufe["mail"] == 1


def test_schritt_nachts_ohne_abgleich_aber_mit_erinnerung(monkeypatch):
    _einstellung(monkeypatch, nacht_minuten=0)
    aufrufe = _zaehler(monkeypatch)
    zustand = {}
    for minute in range(0, 31):
        main._ueberwachung_schritt(zustand, _um(2, minute), 1000.0 + minute * 60)
    assert aufrufe["abgleich"] == 0
    assert aufrufe["erinnerung"] == 7


def test_schritt_stuendlich_in_der_nacht(monkeypatch):
    _einstellung(monkeypatch)
    aufrufe = _zaehler(monkeypatch)
    zustand = {}
    for minute in range(0, 121):  # 02:00 bis 04:00
        main._ueberwachung_schritt(zustand, _um(2 + minute // 60, minute % 60), 1000.0 + minute * 60)
    assert aufrufe["abgleich"] == 3          # 02:00, 03:00, 04:00


# ── Einstellungsseite ─────────────────────────────────────────────────────────

def test_einstellungen_zeigen_vorgabe_und_gespeicherte_werte(tmp_db, monkeypatch):
    monkeypatch.setattr(settings, "_settings", {"abgleich": {"tag_minuten": 30, "nacht_minuten": 0,
                                                              "tag_von": 8, "tag_bis": 17}})
    html = TestClient(app).get("/einstellungen").text
    assert "Abgleich mit Kontakte.app" in html
    assert '<option value="30" selected>30 Minuten</option>' in html
    assert '<option value="0" selected>nicht abgleichen</option>' in html
    assert '<option value="8" selected>08:00 Uhr</option>' in html
    assert '<option value="17" selected>17:00 Uhr</option>' in html


def test_einstellungen_speichern_uebernimmt_abgleich_werte(tmp_db):
    r = TestClient(app).post("/einstellungen", data={
        "abgleich_tag_minuten": "5", "abgleich_nacht_minuten": "30",
        "abgleich_tag_von": "6", "abgleich_tag_bis": "19",
    }, follow_redirects=False)
    assert r.status_code in (200, 303)
    assert intake.abgleich_einstellungen() == {"tag_minuten": 5, "nacht_minuten": 30, "tag_von": 6, "tag_bis": 19}


def test_einstellungen_speichern_lehnt_ungueltiges_ab(tmp_db):
    TestClient(app).post("/einstellungen", data={
        "abgleich_tag_minuten": "1", "abgleich_nacht_minuten": "7",
        "abgleich_tag_von": "20", "abgleich_tag_bis": "5",
    }, follow_redirects=False)
    assert intake.abgleich_einstellungen() == {"tag_minuten": 10, "nacht_minuten": 60, "tag_von": 7, "tag_bis": 18}
