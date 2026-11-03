from __future__ import annotations

import sqlite3

# Reihenfolge = Anwendungsreihenfolge. Neue Migrationen unten anhaengen, bestehende nie aendern.
# Solange Rubrica noch nicht produktiv im Einsatz ist, werden Schemaaenderungen direkt in
# schema.sql gepflegt statt per Migration - vermeidet doppelte Spalten-Definitionen.
_MIGRATIONS: list[tuple[str, str]] = [
    (
        "2026-07-13_telefon_email_typ_direkt_privat_allgemein",
        """
        -- Vereinheitlicht bisherige Telefon-/E-Mail-Kategorien (teils deutsch
        -- "arbeit"/"mobil"/"privat", teils englisch aus Apple-Importen
        -- "work"/"cell"/"home") auf die neuen drei Kategorien Direkt/Privat/
        -- Allgemein (die Kategorien von damals; heute config/settings.py bzw.
        -- /einstellungen/kategorien). Mobile Nummern
        -- gelten als privat; unbekannte/generische Typen (z.B. Apples
        -- "internet" fuer alle E-Mails) werden zu "Direkt" (sichtbar), damit
        -- nichts faelschlich verschwindet - siehe docs/konzept.md.
        UPDATE telefonnummern SET typ = 'Privat'
            WHERE lower(typ) IN ('home', 'privat', 'private', 'cell', 'mobil', 'iphone');
        UPDATE telefonnummern SET typ = 'Allgemein'
            WHERE lower(typ) IN ('main', 'allgemein');
        UPDATE telefonnummern SET typ = 'Direkt'
            WHERE typ NOT IN ('Privat', 'Allgemein');

        UPDATE emails SET typ = 'Privat'
            WHERE lower(typ) IN ('home', 'privat', 'private');
        UPDATE emails SET typ = 'Allgemein'
            WHERE lower(typ) IN ('main', 'allgemein');
        UPDATE emails SET typ = 'Direkt'
            WHERE typ NOT IN ('Privat', 'Allgemein');
        """,
    ),
    (
        "2026-07-28_vorschlaege_mail_quelle",
        """
        -- SQLite kennt kein ALTER TABLE fuer CHECK-Constraints - Tabelle neu anlegen,
        -- Daten uebernehmen. Fuegt 'mail' als erlaubte quelle hinzu (Mail-Eingang,
        -- siehe mail_intake.py) und eine message_id-Spalte fuer deren Dublettenschutz.
        ALTER TABLE vorschlaege RENAME TO vorschlaege_alt_2026_07_28;

        CREATE TABLE vorschlaege (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            kontakt_id INTEGER REFERENCES kontakte(id) ON DELETE CASCADE,
            quelle     TEXT    NOT NULL DEFAULT 'import' CHECK (quelle IN ('import', 'archivio', 'mail')),
            status     TEXT    NOT NULL DEFAULT 'offen' CHECK (status IN ('offen', 'bestaetigt', 'abgelehnt')),
            rohdaten   TEXT    NOT NULL DEFAULT '{}',
            message_id TEXT,
            created_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );

        INSERT INTO vorschlaege (id, kontakt_id, quelle, status, rohdaten, created_at)
            SELECT id, kontakt_id, quelle, status, rohdaten, created_at FROM vorschlaege_alt_2026_07_28;

        DROP TABLE vorschlaege_alt_2026_07_28;
        """,
    ),
    (
        "2026-07-31_vorschlaege_kontakte_app_quelle",
        """
        -- Fuegt 'kontakte_app' als erlaubte quelle hinzu - dritte Erfassungs-Quelle neben
        -- manueller Neuanlage und Mail-Eingang: Kontakte, die direkt in Kontakte.app angelegt
        -- wurden, werden ueber CardDAV erkannt (siehe kontakte_app_intake.py) und landen hier
        -- als Vorschlag statt automatisch uebernommen zu werden.
        ALTER TABLE vorschlaege RENAME TO vorschlaege_alt_2026_07_31;

        CREATE TABLE vorschlaege (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            kontakt_id INTEGER REFERENCES kontakte(id) ON DELETE CASCADE,
            quelle     TEXT    NOT NULL DEFAULT 'import' CHECK (quelle IN ('import', 'archivio', 'mail', 'kontakte_app')),
            status     TEXT    NOT NULL DEFAULT 'offen' CHECK (status IN ('offen', 'bestaetigt', 'abgelehnt')),
            rohdaten   TEXT    NOT NULL DEFAULT '{}',
            message_id TEXT,
            created_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );

        INSERT INTO vorschlaege (id, kontakt_id, quelle, status, rohdaten, message_id, created_at)
            SELECT id, kontakt_id, quelle, status, rohdaten, message_id, created_at FROM vorschlaege_alt_2026_07_31;

        DROP TABLE vorschlaege_alt_2026_07_31;
        """,
    ),
    (
        "2026-08-06_feste_telefon_email_kategorien",
        """
        -- Nutzer-Meldung: "zurzeit ist es ein riesiges durcheinander und jedes mal wenn
        -- man neue nummern eingibt kann man wieder frei irgendwelche Optionen wählen."
        -- Die Auswahl bot bisher zusaetzlich alle im Bestand vorkommenden Werte an und
        -- hielt den Wildwuchs damit am Leben. Ab jetzt sind die Listen fest
        -- (web/contacts.py: TELEFON_TYPEN / EMAIL_TYPEN); dieser Schritt bildet den
        -- Altbestand darauf ab.
        --
        -- Handy-Erkennung vor der Grobzuordnung, sonst wuerde "cell"/"mobil" schon von
        -- der Privat-Regel eingefangen. Schweizer Mobilvorwahlen (+41 7x / 07x) gelten
        -- als Handy, wenn kein Label etwas anderes sagt. Fehlzuordnungen sind bewusst in
        -- Kauf genommen und lassen sich einzeln korrigieren (Nutzer-Vorgabe).
        UPDATE telefonnummern SET typ = 'Privat Handy'
            WHERE lower(typ) IN ('privat handy', 'handy privat', 'mobil privat', 'privatmobil');
        UPDATE telefonnummern SET typ = 'Direkt Handy'
            WHERE lower(typ) IN ('cell', 'mobil', 'mobile', 'iphone', 'handy', 'natel', 'direkt handy');
        UPDATE telefonnummern SET typ = 'Privat'
            WHERE lower(typ) IN ('home', 'privat', 'private', 'zuhause');
        -- Alles Uebrige (arbeit/work/main/allgemein/Freitext/leer) wird geschaeftlich.
        UPDATE telefonnummern SET typ = 'Direkt'
            WHERE typ NOT IN ('Direkt', 'Direkt Handy', 'Privat', 'Privat Handy');
        -- Nachlauf: als Privat markierte Schweizer Mobilnummern sauber als Handy fuehren.
        UPDATE telefonnummern SET typ = 'Privat Handy'
            WHERE typ = 'Privat' AND (
                replace(replace(nummer, ' ', ''), '-', '') LIKE '+417%'
                OR replace(replace(nummer, ' ', ''), '-', '') LIKE '07%');

        UPDATE emails SET typ = 'Privat'
            WHERE lower(typ) IN ('home', 'privat', 'private');
        UPDATE emails SET typ = 'Allgemein'
            WHERE lower(typ) IN ('main', 'allgemein', 'info', 'general');
        UPDATE emails SET typ = 'Direkt'
            WHERE typ NOT IN ('Direkt', 'Allgemein', 'Privat');
        """,
    ),
    (
        "2026-08-07_keine_kontakt_loeschvorschlaege_mehr",
        """
        -- Nutzer-Entscheid nach dem Abnahmetest: Kontakte loeschen geht nur noch im
        -- Browser; eine Loeschung in Kontakte.app wird zurueckgeschrieben. Der Typ
        -- "loeschung" entsteht damit nicht mehr - bereits offene Vorschlaege dieser
        -- Art muessen weg, sonst stehen sie ohne passende Darstellung in der Liste
        -- und "Uebernehmen" liefe in den falschen Zweig (Kontakt neu anlegen).
        -- Ordner-Loeschungen bleiben unberuehrt.
        UPDATE vorschlaege SET status = 'abgelehnt'
            WHERE status = 'offen' AND message_id LIKE 'kontakte-app-loeschung:%';
        """,
    ),
    (
        "2026-08-07_keine_ordner_loeschvorschlaege_mehr",
        """
        -- Nachtrag zum Entscheid oben: er gilt auch fuer Ordner ("wenn man lokal
        -- loescht soll es diese aenderung nie annehmen"). Eine in Kontakte.app
        -- geloeschte Gruppe wird zurueckgeschrieben, nicht vorgelegt.
        UPDATE vorschlaege SET status = 'abgelehnt'
            WHERE status = 'offen' AND message_id LIKE 'kontakte-app-ordner-loeschung:%';
        """,
    ),
    (
        "2026-08-14_kontakt_verlauf",
        """
        -- Verlauf/Historie fuer Kontaktaenderungen (Nutzer-Anlass: eine in
        -- Kontakte.app korrigierte Adresse stand nach einem Voll-Sync wieder auf dem
        -- alten Wert, ohne nachvollziehbare Spur - siehe queries.protokolliere_aenderung).
        -- Ein Ereignis buendelt alle Feldaenderungen EINES Speicherns (Bearbeiten-Formular,
        -- Kontakte.app-Aenderung bestaetigt, Zusammenfuehren, Wiederherstellen).
        CREATE TABLE IF NOT EXISTS kontakt_verlauf_ereignisse (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            kontakt_id INTEGER NOT NULL REFERENCES kontakte(id) ON DELETE CASCADE,
            quelle     TEXT    NOT NULL DEFAULT 'bearbeitung',
            created_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );

        CREATE TABLE IF NOT EXISTS kontakt_verlauf (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            ereignis_id INTEGER NOT NULL REFERENCES kontakt_verlauf_ereignisse(id) ON DELETE CASCADE,
            feld        TEXT    NOT NULL,
            alt_wert    TEXT,
            neu_wert    TEXT,
            alt_lesbar  TEXT    NOT NULL DEFAULT '',
            neu_lesbar  TEXT    NOT NULL DEFAULT ''
        );

        CREATE INDEX IF NOT EXISTS idx_kontakt_verlauf_ereignis ON kontakt_verlauf(ereignis_id);
        CREATE INDEX IF NOT EXISTS idx_kontakt_verlauf_ereignisse_kontakt
            ON kontakt_verlauf_ereignisse(kontakt_id, created_at DESC);
        """,
    ),
    (
        "2026-08-14_kontakt_funktionen",
        """
        -- Loest die zwei Scalar-Spalten kontakte.kategorie ("Funktion", z.B. "291
        -- Architekt/in") und kontakte.rolle ("Rolle", z.B. "Projektleiter") ab
        -- (Nutzer-Vorgabe): eine Person kann mehrere Funktion/Rolle-PAARE gleichzeitig
        -- haben ("291 Architekt/Projektleiter" UND "291 Bauleitung/Gestalterische
        -- Bauleitung"), und diese Paare sollen sich spaeter je Projekt unterscheiden
        -- lassen - projekt_id NULL ist die Voreinstellung, die ausserhalb eines
        -- bestimmten Projekts gilt (in dieser Version noch der einzige Fall: die
        -- projektspezifische Zuweisung selbst kommt erst in einer Folgeversion).
        -- Die alten Spalten kontakte.kategorie/rolle bleiben unangetastet stehen
        -- (kein ALTER TABLE DROP COLUMN auf produktivem Bestand) - sie werden von der
        -- App nur nicht mehr gelesen oder beschrieben.
        CREATE TABLE IF NOT EXISTS kontakt_funktionen (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            kontakt_id INTEGER NOT NULL REFERENCES kontakte(id) ON DELETE CASCADE,
            projekt_id INTEGER REFERENCES projekte(id) ON DELETE CASCADE,
            funktion   TEXT NOT NULL DEFAULT '',
            rolle      TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_kontakt_funktionen_kontakt
            ON kontakt_funktionen(kontakt_id, projekt_id);
        """,
    ),
    (
        "2026-10-30_organigramme",
        """
        -- Organigramm je Ordner/Projekt (Export-Seite, Button «Organigramm»): der Stand
        -- (Zuordnung Kontakt -> Box inkl. Reihenfolge, Anzeige-Optionen, sichtbare Boxen)
        -- liegt als JSON in "daten"; Kontakte werden nur ueber ihre ID referenziert,
        -- es gibt bewusst keine Freitext-Personen ausserhalb des Adressbuchs.
        CREATE TABLE IF NOT EXISTS organigramme (
            projekt_id INTEGER PRIMARY KEY REFERENCES projekte(id) ON DELETE CASCADE,
            daten      TEXT NOT NULL DEFAULT '{}',
            geaendert  TEXT NOT NULL DEFAULT ''
        );
        """,
    ),
    (
        "2026-11-03_listen",
        """
        -- Stand der Listen-Vorschau je Ordner (Export, Reiter «Liste»): eigene Reihenfolge je
        -- Funktion und ausgeblendete Eintraege als JSON; Kontakte nur ueber ihre ID.
        CREATE TABLE IF NOT EXISTS listen (
            projekt_id INTEGER PRIMARY KEY REFERENCES projekte(id) ON DELETE CASCADE,
            daten      TEXT NOT NULL DEFAULT '{}',
            geaendert  TEXT NOT NULL DEFAULT ''
        );
        """,
    ),
]


def _kontakte_apple_uid(conn: sqlite3.Connection) -> None:
    """Stabile Apple-Kontakt-ID (vCard-UID) fuer zuverlaessiges Wiedererkennen bei
    erneutem Kontakte.app-Import - siehe importer/vcard.py._finde_match_fuer_import.
    Regression: zwei verschiedene Personen mit gemeinsamem Festnetzanschluss wurden
    zuvor ueber den Telefon-Abgleich faelschlich als derselbe Kontakt erkannt und
    automatisch (ohne Rueckfrage) zusammengefuehrt. Als Funktion statt reinem SQL-
    String, da schema.sql fuer frische Installationen die Spalte bereits enthaelt -
    ein blindes ALTER TABLE ADD COLUMN wuerde dort mit "duplicate column name" fehlschlagen."""
    spalten = {row["name"] for row in conn.execute("PRAGMA table_info(kontakte)")}
    if "apple_uid" not in spalten:
        conn.execute("ALTER TABLE kontakte ADD COLUMN apple_uid TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_kontakte_apple_uid ON kontakte(apple_uid)")


def _projekte_apple_gruppe_uid(conn: sqlite3.Connection) -> None:
    """Stabile Apple-Gruppen-ID fuer zuverlaessiges Wiedererkennen von Ordnern bei
    erneutem Kontakte.app-Import, auch wenn der Ordner in Rubrica zwischenzeitlich
    umbenannt wurde - siehe queries.get_or_create_projekt_von_apple_gruppe. Ohne das
    wuerde ein Re-Import den alten Apple-Gruppennamen als NEUEN Ordner wiederanlegen,
    da die Zuordnung bisher rein ueber den (jetzt geaenderten) Namen lief. Gleiches
    Guard-Muster wie _kontakte_apple_uid (schema.sql hat die Spalte bei frischen
    Installationen schon, ein blindes ALTER TABLE wuerde dort fehlschlagen)."""
    spalten = {row["name"] for row in conn.execute("PRAGMA table_info(projekte)")}
    if "apple_gruppe_uid" not in spalten:
        conn.execute("ALTER TABLE projekte ADD COLUMN apple_gruppe_uid TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_projekte_apple_gruppe_uid ON projekte(apple_gruppe_uid)")


def _projekte_zuletzt_gepushte_mitglieder(conn: sqlite3.Connection) -> None:
    """Referenzpunkt fuer den Mitgliedschafts-Abgleich mit Kontakte.app: haelt fest,
    welche Mitglieder Rubrica beim letzten Push selbst in die Gruppen-vCard
    geschrieben hat (siehe sync/radicale.py::push_projekt). Nur damit laesst sich
    eine in Kontakte.app entfernte Mitgliedschaft von einem fehlgeschlagenen
    eigenen Push unterscheiden - ohne diese Unterscheidung wuerde Rubrica bei einem
    Push-Fehler gueltige Zuordnungen loeschen. Bestehende Ordner starten mit NULL
    und werden erst nach ihrem naechsten Push abgeglichen (bewusst: fuer die
    Vergangenheit gibt es keinen verlaesslichen Referenzpunkt). Gleiches
    Guard-Muster wie _projekte_apple_gruppe_uid - schema.sql enthaelt die Spalte
    fuer frische Installationen bereits."""
    spalten = {row["name"] for row in conn.execute("PRAGMA table_info(projekte)")}
    if "zuletzt_gepushte_mitglieder" not in spalten:
        conn.execute("ALTER TABLE projekte ADD COLUMN zuletzt_gepushte_mitglieder TEXT")


def _kontakte_zuletzt_gepushte_vcard(conn: sqlite3.Connection) -> None:
    """Referenzpunkt fuer die Erkennung von Feldaenderungen aus Kontakte.app: haelt
    die vCard fest, die Rubrica beim letzten Push selbst geschrieben hat (siehe
    sync/radicale.py::push_kontakt). Bestehende Kontakte starten mit NULL und werden
    erst nach ihrem naechsten Push ueberwacht - fuer die Vergangenheit gibt es keinen
    verlaesslichen Vergleichsstand. Gleiches Guard-Muster wie _kontakte_apple_uid."""
    spalten = {row["name"] for row in conn.execute("PRAGMA table_info(kontakte)")}
    if "zuletzt_gepushte_vcard" not in spalten:
        conn.execute("ALTER TABLE kontakte ADD COLUMN zuletzt_gepushte_vcard TEXT")


def _kontakte_geburtstag(conn: sqlite3.Connection) -> None:
    """ISO-Datum (JJJJ-MM-TT) fuer den Geburtstag - Nutzer-Meldung: "Es fehlen im
    Kontakbuch die Geburtstage, die waren vorher drin" (beim alten, abgeloesten
    Adressbuch). Bewusst ein Scalar auf kontakte statt einer eigenen Tabelle wie bei
    Telefon/E-Mail/Adresse - eine Person hat nie mehrere Geburtstage. Gleiches
    Guard-Muster wie _kontakte_apple_uid."""
    spalten = {row["name"] for row in conn.execute("PRAGMA table_info(kontakte)")}
    if "geburtstag" not in spalten:
        conn.execute("ALTER TABLE kontakte ADD COLUMN geburtstag TEXT NOT NULL DEFAULT ''")


def _vorschlaege_erinnerung_gesendet(conn: sqlite3.Connection) -> None:
    """Zeitpunkt der Erinnerungsmail fuer laenger offene Vorschlaege (siehe
    mail_erinnerung.py) - NULL = noch keine verschickt. Gleiches Guard-Muster wie
    _kontakte_apple_uid."""
    spalten = {row["name"] for row in conn.execute("PRAGMA table_info(vorschlaege)")}
    if "erinnerung_gesendet_am" not in spalten:
        conn.execute("ALTER TABLE vorschlaege ADD COLUMN erinnerung_gesendet_am TEXT")


def _vorschlaege_eskalation_gesendet(conn: sqlite3.Connection) -> None:
    """Zeitpunkt der ZWEITEN Erinnerungsmail (Ausweich-Adresse, siehe mail_erinnerung.py) -
    NULL = noch keine verschickt. Eigenes Feld getrennt von erinnerung_gesendet_am, gleiches
    Guard-Muster wie _kontakte_apple_uid."""
    spalten = {row["name"] for row in conn.execute("PRAGMA table_info(vorschlaege)")}
    if "eskalation_gesendet_am" not in spalten:
        conn.execute("ALTER TABLE vorschlaege ADD COLUMN eskalation_gesendet_am TEXT")


def _aufraeum_erledigt_tabelle(conn: sqlite3.Connection) -> None:
    """Merkt, welche Verdachtsfaelle der Aufraeumseite als in Ordnung abgehakt sind."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS aufraeum_erledigt ("
        "  schluessel  TEXT PRIMARY KEY,"
        "  erledigt_am TEXT NOT NULL"
        ")"
    )


def _feste_adress_kategorien(conn: sqlite3.Connection) -> None:
    """Adressen bekommen dieselbe feste Auswahl wie Telefon und E-Mail
    (Nutzer-Vorgabe): Arbeit / Privat / Baustelle statt kleingeschriebenem Freitext
    aus den Importen. Grossgeschrieben, weil die Kategorie in der Oberflaeche und im
    Export sichtbar ist.

    Als Funktion statt als SQL-String, weil sehr alte Installationen die Tabelle
    "adressen" noch gar nicht haben - ein blindes UPDATE liefe dort auf einen
    Fehler und blockierte alle folgenden Migrationen."""
    tabellen = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "adressen" not in tabellen:
        return
    conn.execute("UPDATE adressen SET typ = 'Privat' "
                 "WHERE lower(typ) IN ('home', 'privat', 'private', 'zuhause')")
    conn.execute("UPDATE adressen SET typ = 'Baustelle' "
                 "WHERE lower(typ) IN ('baustelle', 'site', 'bauplatz')")
    conn.execute("UPDATE adressen SET typ = 'Arbeit' "
                 "WHERE typ NOT IN ('Arbeit', 'Privat', 'Baustelle')")


def _kontakt_funktionen_uebernehmen(conn: sqlite3.Connection) -> None:
    """Uebertraegt die alten Scalar-Werte kontakte.kategorie/rolle in je eine
    Voreinstellungs-Zeile (projekt_id NULL) der neuen Tabelle kontakt_funktionen -
    niemand muss nach dem Update etwas nacherfassen. Kontakte ganz ohne Funktion
    und ohne Rolle bekommen keine Zeile (entspricht "kein Eintrag", nicht einem
    Eintrag mit zwei leeren Feldern). Nur einmalig noetig, also als Python-Funktion
    statt SQL-String - eine reine INSERT...SELECT-Migration liesse sich zwar auch
    in SQL schreiben, die WHERE-Bedingung "mindestens eines der beiden Felder nicht
    leer" ist als Python-Code lesbarer nachvollziehbar."""
    tabellen = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "kontakt_funktionen" not in tabellen:
        return
    # Ganz alte Installationen (vor Einfuehrung von kategorie/rolle als Spalten)
    # haben die Spalten gar nicht - dann gibt es auch nichts zu uebernehmen.
    spalten = {r["name"] for r in conn.execute("PRAGMA table_info(kontakte)")}
    if "kategorie" not in spalten or "rolle" not in spalten:
        return
    for row in conn.execute("SELECT id, kategorie, rolle FROM kontakte WHERE kategorie != '' OR rolle != ''"):
        conn.execute(
            "INSERT INTO kontakt_funktionen (kontakt_id, projekt_id, funktion, rolle) VALUES (?, NULL, ?, ?)",
            (row["id"], row["kategorie"], row["rolle"]),
        )


_PYTHON_MIGRATIONEN: list[tuple[str, "callable"]] = [
    ("2026-07-30_kontakte_apple_uid", _kontakte_apple_uid),
    ("2026-07-30_projekte_apple_gruppe_uid", _projekte_apple_gruppe_uid),
    ("2026-08-04_projekte_zuletzt_gepushte_mitglieder", _projekte_zuletzt_gepushte_mitglieder),
    ("2026-08-05_kontakte_zuletzt_gepushte_vcard", _kontakte_zuletzt_gepushte_vcard),
    ("2026-08-13_feste_adress_kategorien", _feste_adress_kategorien),
    ("2026-08-13_aufraeum_erledigt", _aufraeum_erledigt_tabelle),
    ("2026-08-14_kontakt_funktionen_uebernehmen", _kontakt_funktionen_uebernehmen),
    ("2026-09-11_kontakte_geburtstag", _kontakte_geburtstag),
    ("2026-09-23_vorschlaege_erinnerung_gesendet", _vorschlaege_erinnerung_gesendet),
    ("2026-09-28_vorschlaege_eskalation_gesendet", _vorschlaege_eskalation_gesendet),
]


def run(conn: sqlite3.Connection) -> None:
    applied = {row["id"] for row in conn.execute("SELECT id FROM _migrations")}
    for migration_id, sql in _MIGRATIONS:
        if migration_id in applied:
            continue
        with conn:
            conn.executescript(sql)
            conn.execute("INSERT INTO _migrations (id) VALUES (?)", (migration_id,))
    for migration_id, funktion in _PYTHON_MIGRATIONEN:
        if migration_id in applied:
            continue
        with conn:
            funktion(conn)
            conn.execute("INSERT INTO _migrations (id) VALUES (?)", (migration_id,))
