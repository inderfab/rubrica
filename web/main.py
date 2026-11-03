from __future__ import annotations

import logging
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

import backup
import kontakte_app_intake
import mail_erinnerung
import mail_intake
from db import connection
from web.contacts import router as contacts_router
from web.folders import router as folders_router
from web.imports import router as imports_router
from web.export import router as export_router
from web.liste import router as liste_router
from web.organigramm import router as organigramm_router
from web.archivio import router as archivio_router
from web.vorschlaege import router as vorschlaege_router
from web.anleitung import router as anleitung_router
from web.settings import router as settings_router
from web.setup import router as setup_router
from web.shared import _setup_erforderlich

log = logging.getLogger(__name__)

# Drei verschiedene Takte im selben Thread:
# - Kontakte.app haengt an der eigenen Radicale-Instanz auf Loopback. Dort angelegte
#   Kontakte und verschobene Ordner-Zuordnungen sollen zeitnah in Rubrica ankommen.
#   Der Abstand ist einstellbar, tagsueber und nachts getrennt (siehe
#   kontakte_app_intake.abgleich_intervall_sekunden) - der Thread tickt dafuer
#   minuetlich und fragt nur, ob der Abgleich gerade faellig ist.
# - Die Erinnerungsmails pruefen eine einzelne, billige Datenbankabfrage und bleiben
#   unabhaengig davon im festen Fuenf-Minuten-Takt (auch wenn nachts nicht abgeglichen wird).
# - Der Mail-Eingang geht an ein fremdes IMAP-Postfach ueber das Internet. Das alle
#   fuenf Minuten anzufassen waere unnoetige Last und koennte in Verbindungslimits
#   laufen - hier bleibt es beim Tagesrhythmus.
_TAKT = 60
_ERINNERUNG_INTERVALL = 5 * 60
_MAIL_INTERVALL = 24 * 60 * 60


def _mail_eingang_pruefen() -> None:
    conn = connection.get_connection()
    try:
        if mail_intake.konfiguriert():
            mail_intake.pruefe_mail_eingang(conn)
    except Exception:
        log.exception("Taeglicher Mail-Eingang-Check fehlgeschlagen")
    finally:
        conn.close()


def _kontakte_app_abgleichen() -> None:
    conn = connection.get_connection()
    try:
        if kontakte_app_intake.konfiguriert():
            kontakte_app_intake.pruefe_kontakte_app_neuzugaenge(conn)
    except Exception:
        log.exception("Kontakte.app-Check fehlgeschlagen")
    finally:
        conn.close()

    # Getrennte Verbindung und eigener Fehlerfang: der Ordner-Abgleich soll auch
    # dann laufen, wenn der Neuzugaenge-Check oben gescheitert ist.
    conn = connection.get_connection()
    try:
        if kontakte_app_intake.konfiguriert():
            kontakte_app_intake.pruefe_ordner_mitgliedschaften(conn)
    except Exception:
        log.exception("Ordner-Mitgliedschafts-Abgleich fehlgeschlagen")
    finally:
        conn.close()

    conn = connection.get_connection()
    try:
        if kontakte_app_intake.konfiguriert():
            kontakte_app_intake.pruefe_kontakt_aenderungen(conn)
    except Exception:
        log.exception("Aenderungserkennung fehlgeschlagen")
    finally:
        conn.close()


def _erinnerungen_senden() -> None:
    # Erinnerungsmail fuer laenger offene Vorschlaege: die eigentliche Pruefung ist
    # eine einzelne, billige Abfrage, faellig wird ohnehin erst nach Stunden.
    conn = connection.get_connection()
    try:
        if mail_erinnerung.konfiguriert():
            mail_erinnerung.sende_erinnerung(conn)
    except Exception:
        log.exception("Erinnerungsmail fuer offene Vorschlaege fehlgeschlagen")
    finally:
        conn.close()

    # Zweite Erinnerung an die optionale Ausweich-Adresse - eigener, unabhaengiger
    # Check (siehe mail_erinnerung.sende_eskalation), damit ein Fehler bei der ersten
    # Erinnerung die zweite nicht mitreisst.
    conn = connection.get_connection()
    try:
        if mail_erinnerung.eskalation_konfiguriert():
            mail_erinnerung.sende_eskalation(conn)
    except Exception:
        log.exception("Zweite Erinnerungsmail (Ausweich-Adresse) fehlgeschlagen")
    finally:
        conn.close()


def _ueberwachung_schritt(zustand: dict, jetzt: datetime, monoton: float) -> None:
    """Ein Tick der Hintergrund-Ueberwachung. `zustand` merkt sich je Pruefung den
    Zeitpunkt (monotone Uhr) des letzten Laufs; nur `jetzt` ist Ortszeit und dient
    allein der Tag/Nacht-Entscheidung."""
    def _seit(schluessel: str):
        letzter = zustand.get(schluessel)
        return None if letzter is None else monoton - letzter

    mail_seit = _seit("mail")
    if mail_seit is None or mail_seit >= _MAIL_INTERVALL:
        zustand["mail"] = monoton
        _mail_eingang_pruefen()

    if kontakte_app_intake.abgleich_faellig(jetzt, _seit("abgleich")):
        zustand["abgleich"] = monoton
        _kontakte_app_abgleichen()

    erinnerung_seit = _seit("erinnerung")
    if erinnerung_seit is None or erinnerung_seit >= _ERINNERUNG_INTERVALL:
        zustand["erinnerung"] = monoton
        _erinnerungen_senden()


def _vorschlaege_ueberwachung():
    """Hintergrund-Ueberwachung beider Erfassungsquellen - zusaetzlich zum manuellen
    "Jetzt pruefen"-Knopf auf der Vorschlaege-Seite. Kurze Anfangswartezeit, damit der
    Server zuerst vollstaendig hochgefahren ist.

    Der Ordner-Abgleich hier ist die Absicherung fuer den Normalfall, dass niemand den
    betroffenen Ordner in Rubrica anfasst; gegen Datenverlust schuetzt bereits
    push_projekt selbst (Lesen vor Schreiben, siehe sync/radicale.py)."""
    time.sleep(60)
    zustand: dict = {}
    while True:
        _ueberwachung_schritt(zustand, datetime.now(), time.monotonic())
        time.sleep(_TAKT)


@asynccontextmanager
async def lifespan(app: FastAPI):
    connection.init_schema()
    threading.Thread(target=_vorschlaege_ueberwachung, daemon=True).start()
    yield


app = FastAPI(title="Rubrica", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="web/static"), name="static")
app.include_router(contacts_router)
app.include_router(folders_router)
app.include_router(imports_router)
app.include_router(export_router)
app.include_router(organigramm_router)
app.include_router(liste_router)
app.include_router(archivio_router)
app.include_router(vorschlaege_router)
app.include_router(anleitung_router)
app.include_router(settings_router)
app.include_router(setup_router)


@app.middleware("http")
async def backup_nach_aenderung(request: Request, call_next):
    """Loest nach jeder erfolgreichen aendernden Anfrage (POST - Kontakt/Ordner
    anlegen, bearbeiten, loeschen, Vorschlag bestaetigen usw.) ein Backup aus,
    falls in den Einstellungen ein Backup-Pfad hinterlegt ist. Im Threadpool,
    damit ein langsamer Zielpfad (z. B. NAS) die Event-Loop nicht blockiert."""
    response = await call_next(request)
    if request.method == "POST" and response.status_code < 400:
        await run_in_threadpool(backup.sichern_falls_konfiguriert)
    return response


@app.get("/")
def root():
    if _setup_erforderlich():
        return RedirectResponse(url="/setup/1")
    return RedirectResponse(url="/kontakte")
