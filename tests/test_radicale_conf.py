"""Login-Cache in radicale.conf (siehe menubar/radicale_conf.py). Nutzer-Anlass: ein
Radicale-Prozess auf dem Produktivrechner lag dauerhaft bei ~100 % CPU (im Mittel 50 %
ueber 25 Tage). Ursache: Radicale rechnet bei jedem Request ein bcrypt-Passwort-Hash
(~0,3 s), und die App fragt alle 5 Minuten pro Kontakt einmal an (~1500 Requests
hintereinander, siehe kontakte_app_intake.pruefe_kontakt_aenderungen)."""
from pathlib import Path

import pytest
from radicale import config as radicale_config

from menubar import radicale_conf

BEISPIEL = Path(__file__).parent.parent / "config" / "radicale.conf.example"

ALTE_CONF = """[server]
hosts = 0.0.0.0:8443
ssl = True

[auth]
type = htpasswd
htpasswd_filename = /tmp/htpasswd
htpasswd_encryption = bcrypt

[storage]
filesystem_folder = /tmp/radicale

[rights]
type = owner_only
"""


def _radicale_laedt(tmp_path, text):
    pfad = tmp_path / "radicale.conf"
    pfad.write_text(text)
    return radicale_config.load([(str(pfad), False)])


def test_login_cache_wird_in_auth_abschnitt_nachgetragen(tmp_path):
    neu = radicale_conf.login_cache_aktivieren(ALTE_CONF)
    # Von Radicale selbst gelesen: stuende die Zeile im falschen Abschnitt, bliebe
    # [auth] cache_logins auf dem Standardwert False (bzw. Radicale lehnte die Datei ab).
    assert _radicale_laedt(tmp_path, ALTE_CONF).get("auth", "cache_logins") is False
    assert _radicale_laedt(tmp_path, neu).get("auth", "cache_logins") is True


def test_nachtragen_veraendert_sonst_nichts(tmp_path):
    neu = radicale_conf.login_cache_aktivieren(ALTE_CONF)
    vorher = _radicale_laedt(tmp_path, ALTE_CONF)
    nachher = _radicale_laedt(tmp_path, neu)
    for abschnitt, option in [("server", "hosts"), ("server", "ssl"), ("auth", "type"),
                              ("auth", "htpasswd_encryption"), ("storage", "filesystem_folder"),
                              ("rights", "type")]:
        assert nachher.get(abschnitt, option) == vorher.get(abschnitt, option)
    assert "\n[storage]" in neu and "\n[rights]" in neu


def test_nachtragen_ist_idempotent():
    einmal = radicale_conf.login_cache_aktivieren(ALTE_CONF)
    assert radicale_conf.login_cache_aktivieren(einmal) == einmal
    assert [z for z in einmal.split("\n") if z.startswith("cache_logins")] == ["cache_logins = True"]


def test_ausdruecklich_gesetzter_wert_bleibt(tmp_path):
    text = ALTE_CONF.replace("htpasswd_encryption = bcrypt\n",
                             "htpasswd_encryption = bcrypt\ncache_logins = False\n")
    assert radicale_conf.login_cache_aktivieren(text) == text


def test_kommentar_zaehlt_nicht_als_einstellung(tmp_path):
    text = ALTE_CONF.replace("htpasswd_encryption = bcrypt\n",
                             "htpasswd_encryption = bcrypt\n# cache_logins = True\n")
    neu = radicale_conf.login_cache_aktivieren(text)
    assert _radicale_laedt(tmp_path, neu).get("auth", "cache_logins") is True


def test_ohne_auth_abschnitt_unveraendert():
    text = "[server]\nhosts = 0.0.0.0:8443\n"
    assert radicale_conf.login_cache_aktivieren(text) == text


def test_auth_abschnitt_am_dateiende(tmp_path):
    text = "[server]\nhosts = 0.0.0.0:8443\n\n[auth]\ntype = htpasswd\nhtpasswd_filename = /tmp/h\n"
    neu = radicale_conf.login_cache_aktivieren(text)
    assert _radicale_laedt(tmp_path, neu).get("auth", "cache_logins") is True


def test_beispiel_conf_fuer_neuinstallationen_hat_login_cache(tmp_path):
    text = BEISPIEL.read_text().replace("__RUBRICA_DATA_DIR__", str(tmp_path))
    assert _radicale_laedt(tmp_path, text).get("auth", "cache_logins") is True


def test_nachtragen_auf_beispiel_ohne_zeile_ergibt_dasselbe_wie_beispiel(tmp_path):
    """Fresh install (Beispiel) und nachgepflegte Altinstallation muessen gleich
    konfiguriert sein - sonst driften die beiden Wege auseinander."""
    mit = BEISPIEL.read_text().replace("__RUBRICA_DATA_DIR__", str(tmp_path))
    block = "\n".join(radicale_conf._LOGIN_CACHE_ZEILEN) + "\n"
    assert block in mit
    ohne = mit.replace(block, "")
    assert "cache_logins" not in ohne
    assert radicale_conf.login_cache_aktivieren(ohne) == mit


@pytest.mark.parametrize("text", [ALTE_CONF, ALTE_CONF.replace("\n", "\r\n")])
def test_crlf_datei_bleibt_von_radicale_lesbar(tmp_path, text):
    neu = radicale_conf.login_cache_aktivieren(text)
    assert _radicale_laedt(tmp_path, neu).get("auth", "cache_logins") is True
