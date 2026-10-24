"""Nachpflege der radicale.conf einer bestehenden Installation. Die Datei wird beim
allerersten Start aus config/radicale.conf.example erzeugt und danach nie mehr
angefasst - Aenderungen am Beispiel erreichen bestehende Installationen daher nur
ueber die Funktionen hier (aufgerufen aus app.py::_bereite_radicale_vor)."""
from __future__ import annotations

_LOGIN_CACHE_ZEILEN = [
    "# Erfolgreiche Anmeldungen kurz merken (Radicale-Vorgabe: 15 s). Ohne das rechnet",
    "# Radicale bei JEDEM Request ein bcrypt-Passwort-Hash (~0,3 s CPU) - ein Abgleich",
    "# mit einer Anfrage je Kontakt belegte dadurch dauerhaft einen ganzen Prozessorkern.",
    "cache_logins = True",
]


def login_cache_aktivieren(text: str) -> str:
    """Ergaenzt `cache_logins = True` im Abschnitt [auth], falls dort noch gar keine
    Einstellung dazu steht. Ein ausdruecklich gesetzter Wert (auch False) bleibt
    unveraendert, ebenso eine Datei ohne [auth]-Abschnitt - dann ist Radicale ohnehin
    nicht ueber diese Datei konfiguriert."""
    zeilen = text.split("\n")
    start = next((i for i, z in enumerate(zeilen) if z.strip().lower() == "[auth]"), None)
    if start is None:
        return text
    ende = next((i for i in range(start + 1, len(zeilen)) if zeilen[i].lstrip().startswith("[")),
                len(zeilen))
    for zeile in zeilen[start + 1:ende]:
        if zeile.replace(" ", "").lower().startswith("cache_logins="):
            return text
    # Hinter die letzte nichtleere Zeile des Abschnitts, nicht vor den naechsten Abschnitt:
    # sonst haengte die Zeile hinter der Leerzeile, die Abschnitte optisch trennt.
    einfuegen = ende
    while einfuegen > start + 1 and not zeilen[einfuegen - 1].strip():
        einfuegen -= 1
    zeilen[einfuegen:einfuegen] = _LOGIN_CACHE_ZEILEN
    return "\n".join(zeilen)
