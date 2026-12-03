#!/usr/bin/env bash
# Baut Rubrica Server.app als macOS-Bundle und .pkg-Installer.
# Eingebettetes Python (universal: arm64 + x86_64), analog zu Archivios
# scripts/build_server_app.sh - vermeidet Versions-/Abhaengigkeitsprobleme mit
# dem jeweiligen System-Python auf iMac/Mac Studio. Fallback auf System-Python +
# venv (siehe bootstrap_venv.sh) bleibt fuer den Fall, dass fuer die jeweilige
# Architektur kein eingebettetes Python mitgeliefert wurde.
# Aufruf: bash scripts/build-pkg.sh
set -e
cd "$(dirname "$0")/.."
source scripts/sign_lib.sh

DIST="dist"
APP_NAME="Rubrica Server"
APP="$DIST/$APP_NAME.app"
VERSION=$(cat VERSION)
PKG="$DIST/rubrica-server-${VERSION}.pkg"

mkdir -p "$DIST"
rm -rf "$APP"

# ── Eingebettetes Python (universal: arm64 + x86_64) ─────────────────────────
# Zum Updaten: nur diese Zeile anpassen (Major.Minor), neu builden - fertig.
PYTHON_VERSION="3.13"

REQ_HASH=$(md5 -q requirements.txt)

_build_python() {
    local PBS_ARCH="$1"   # z.B. aarch64-apple-darwin
    local ARCH_TAG="$2"   # z.B. arm64 oder x86_64

    local PY_BASE="$DIST/.python-base-$ARCH_TAG"
    local PY_INSTALLED="$DIST/.python-installed-$ARCH_TAG"
    local STAMP="$DIST/.python-stamp-$ARCH_TAG"
    local EXPECTED="$PYTHON_VERSION:$PBS_ARCH:$REQ_HASH"

    if [ "$(cat "$STAMP" 2>/dev/null)" = "$EXPECTED" ] && [ -x "$PY_INSTALLED/bin/python3" ]; then
        echo "  $ARCH_TAG: Cache gültig"
        return
    fi

    if [ "$(cat "$PY_BASE/.version" 2>/dev/null)" != "$PYTHON_VERSION:$PBS_ARCH" ]; then
        echo "  $ARCH_TAG: Python herunterladen ($PBS_ARCH)…"
        rm -rf "$PY_BASE"
        mkdir -p "$PY_BASE"

        local URL
        URL=$(curl -sLf "https://api.github.com/repos/indygreg/python-build-standalone/releases/latest" \
            | python3 -c "
import sys, json
rel = json.load(sys.stdin)
arch = '$PBS_ARCH'
py  = '$PYTHON_VERSION'
for a in rel['assets']:
    u = a['browser_download_url']
    if (f'cpython-{py}.' in u and arch in u
            and 'install_only_stripped' in u
            and 'freethreaded' not in u
            and u.endswith('.tar.gz')):
        print(u); break
" 2>/dev/null || echo "")

        if [ -z "$URL" ]; then
            echo "  ⚠  $ARCH_TAG: python-build-standalone nicht gefunden"
            return
        fi
        curl -L --progress-bar "$URL" | tar -xz -C "$PY_BASE" --strip-components=1
        echo "$PYTHON_VERSION:$PBS_ARCH" > "$PY_BASE/.version"
    else
        echo "  $ARCH_TAG: Python bereits im Cache"
    fi

    echo "  $ARCH_TAG: Pakete installieren…"
    rm -rf "$PY_INSTALLED"
    cp -r "$PY_BASE" "$PY_INSTALLED"

    local PIP_CMD="$PY_INSTALLED/bin/python3"
    if [ "$ARCH_TAG" = "x86_64" ] && [ "$(uname -m)" = "arm64" ]; then
        PIP_CMD="arch -x86_64 $PY_INSTALLED/bin/python3"
    fi

    $PIP_CMD -m pip install --prefer-binary -q --no-warn-script-location -r requirements.txt

    # Rauchtest: Server und Menueleisten-App muessen sich mit genau diesem Python importieren
    # lassen. 1.42.0 lieferte ein Bundle aus, dem "six" fehlte (indirekte Abhaengigkeit
    # weggefallen) - der Server startete beim Kunden nicht, der Build war trotzdem gruen.
    local ROOT_DIR RAUCH_DATEN
    ROOT_DIR="$(pwd)"
    RAUCH_DATEN="$(mktemp -d)"
    if ! (RUBRICA_DATA_DIR="$RAUCH_DATEN" $PIP_CMD -c "import sys; sys.path[:0]=['$ROOT_DIR', '$ROOT_DIR/menubar']; import web.main, app, radicale, vobject"); then
        echo "  ✗ $ARCH_TAG: Import-Rauchtest fehlgeschlagen - Build abgebrochen"
        exit 1
    fi

    echo "$EXPECTED" > "$STAMP"
    echo "  $ARCH_TAG: Pakete installiert"
}

echo "→ Python-Umgebungen vorbereiten…"
_build_python "aarch64-apple-darwin" "arm64"
_build_python "x86_64-apple-darwin"  "x86_64"

# ── Bundle-Struktur ───────────────────────────────────────────────────────────
# Kein Contents/Frameworks: eingebettetes Python liegt unter Contents/Resources
# (siehe scripts/sign_lib.sh Kommentarkopf fuer den Grund - codesign lehnt jedes
# Verzeichnis direkt unter Contents/Frameworks ohne gueltige Framework-Struktur ab).
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

for dir in web db config importer sync export archivio_bridge backup; do
  cp -r "$dir" "$APP/Contents/Resources/"
done
find "$APP/Contents/Resources" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
# config/entitlements.plist ist ein reines Build-Zeit-Artefakt fuer die Signierung
# weiter unten - die laufende Python-App soll es nicht in ihrem config/-Ordner sehen.
rm -f "$APP/Contents/Resources/config/entitlements.plist"
cp requirements.txt         "$APP/Contents/Resources/"
cp config.yaml.example      "$APP/Contents/Resources/"
cp VERSION                  "$APP/Contents/Resources/"
cp mail_intake.py           "$APP/Contents/Resources/"
cp mail_erinnerung.py       "$APP/Contents/Resources/"
cp kontakte_app_intake.py   "$APP/Contents/Resources/"
cp scripts/radicale_set_password.py "$APP/Contents/Resources/"
cp scripts/radicale_migrate_user.py "$APP/Contents/Resources/"
cp scripts/migrate-radicale-user.sh "$APP/Contents/Resources/"
cp scripts/reset-radicale-clean.sh  "$APP/Contents/Resources/"
cp menubar/app.py                   "$APP/Contents/Resources/rubrica_menubar.py"
cp menubar/updater.py                "$APP/Contents/Resources/"
cp menubar/radicale_conf.py          "$APP/Contents/Resources/"
cp menubar/icon.png                 "$APP/Contents/Resources/"
cp scripts/generate-cert.sh         "$APP/Contents/Resources/"

# ── Python-Umgebungen ins Bundle kopieren und bereinigen ─────────────────────
_install_python_to_bundle() {
    local ARCH_TAG="$1"
    local SRC="$DIST/.python-installed-$ARCH_TAG"
    local DST="$APP/Contents/Resources/rubrica-python-$ARCH_TAG"

    if [ ! -x "$SRC/bin/python3" ]; then
        echo "  ⚠  $ARCH_TAG: kein Python — wird übersprungen"
        return
    fi

    echo "  $ARCH_TAG: kopieren…"
    cp -r "$SRC" "$DST"

    find "$DST" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
    find "$DST" -name "*.pyc"  -delete 2>/dev/null || true
    find "$DST" -name "*.dSYM" -type d -exec rm -rf {} + 2>/dev/null || true
    find "$DST" -name "*.pyi"  -delete 2>/dev/null || true

    echo "  $ARCH_TAG: $(du -sh "$DST" | cut -f1)"
}

echo "→ Python-Umgebungen ins Bundle kopieren…"
_install_python_to_bundle "arm64"
_install_python_to_bundle "x86_64"

# ── Code-Signierung der eingebetteten Python-Umgebungen ──────────────────────
# sign_inner (scripts/sign_lib.sh) signiert mit RUBRICA_SIGN_APP inkl.
# Entitlements, falls gesetzt, sonst ad-hoc wie bisher - lokale Entwicklung ohne
# Zertifikat bleibt unveraendert moeglich. sign_bundle() (weiter unten, nach dem
# vollstaendigen Bundle-Aufbau) durchlaeuft dieselben Verzeichnisse ohnehin noch
# einmal, dieser Durchlauf hier stellt aber sicher, dass die Python-Umgebungen
# auch bei rein ad-hoc-Signierung (kein RUBRICA_SIGN_APP) denselben Zustand wie
# vor dieser Umstellung haben.
echo "→ Code-Signierung (eingebettete Python-Umgebungen)…"
for ARCH_TAG in arm64 x86_64; do
    sign_inner "$APP/Contents/Resources/rubrica-python-$ARCH_TAG"
done

# ── Gemeinsame venv-Bootstrap-Logik (Fallback, falls kein eingebettetes Python
#    fuer die jeweilige Architektur mitgeliefert wurde) ──────────────────────
cat > "$APP/Contents/Resources/bootstrap_venv.sh" <<'BOOTSTRAP'
# Wird von den Launcher-Skripten eingebunden (source), NUR falls kein
# eingebettetes Python fuer die aktuelle Architektur vorhanden ist.
# Erwartet $DATA_DIR, $RESOURCES.
VENV="$DATA_DIR/.venv"
mkdir -p "$DATA_DIR/logs"

PYTHON=""
for p in \
  /Library/Frameworks/Python.framework/Versions/3.13/bin/python3 \
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 \
  /Library/Frameworks/Python.framework/Versions/3.9/bin/python3 \
  /usr/local/bin/python3 \
  /opt/homebrew/bin/python3 \
  /usr/bin/python3; do
  if [ -x "$p" ]; then PYTHON="$p"; break; fi
done
if [ -z "$PYTHON" ]; then
  osascript -e 'display alert "Rubrica" message "Python 3 wird benoetigt (python.org/downloads)." as critical'
  exit 1
fi

if [ ! -x "$VENV/bin/python3" ]; then
  # Nur ein Prozess baut das venv (die Menubar-App startet Server+Radicale selbst
  # als Kindprozesse) - Lock bleibt trotzdem als einfache Absicherung bestehen,
  # falls z.B. ein alter und ein neuer Launcher kurzzeitig ueberlappen.
  LOCK_DIR="$DATA_DIR/.venv-setup.lock"
  while ! mkdir "$LOCK_DIR" 2>/dev/null; do
    sleep 1
    [ -x "$VENV/bin/python3" ] && break
  done
  if [ ! -x "$VENV/bin/python3" ]; then
    osascript -e 'display notification "Erstinstallation laeuft, bitte warten…" with title "Rubrica"' 2>/dev/null || true
    echo "$(date): Erstinstallation (Fallback, kein eingebettetes Python) - venv wird erstellt mit $PYTHON"
    "$PYTHON" -m venv "$VENV"
    "$VENV/bin/pip" install --upgrade pip -q
    "$VENV/bin/pip" install --prefer-binary -r "$RESOURCES/requirements.txt" -q
    echo "$(date): Installation abgeschlossen"
  fi
  rmdir "$LOCK_DIR" 2>/dev/null || true
fi
RUBRICA_PYTHON="$VENV/bin/python3"

if [ ! -f "$DATA_DIR/config.yaml" ]; then
  cp "$RESOURCES/config.yaml.example" "$DATA_DIR/config.yaml"
fi
BOOTSTRAP

# ── Launcher: Menubar-App (startet + ueberwacht Web-Server und Radicale) ─────
# Nur noch EIN launchd-Job/Prozess: die Menubar-App startet Web-Server und
# Radicale selbst als Kindprozesse (siehe menubar/app.py) und ueberwacht sie.
# Vorteil ggue. zwei separaten launchd-Diensten: sichtbares Status-Icon und ein
# "Beenden", das beide Kindprozesse UND den launchd-Job selbst sauber beendet -
# mit KeepAlive=true wuerde ein einfaches Killen sonst sofort neu gestartet.
cat > "$APP/Contents/MacOS/Rubrica Server" <<'LAUNCHER'
#!/usr/bin/env bash
BUNDLE="$(cd "$(dirname "$0")/.." && pwd)"
RESOURCES="$BUNDLE/Resources"
DATA_DIR="$HOME/Library/Application Support/Rubrica"
mkdir -p "$DATA_DIR/logs"
exec >> "$DATA_DIR/logs/menubar-launcher.log" 2>&1
echo "$(date): Rubrica Menubar-App v$(cat "$RESOURCES/VERSION" 2>/dev/null) starting"

# ── 1. Eingebettetes Python (immer bevorzugt) ────────────────────────────────
ARCH=$(uname -m)
EMBEDDED_PY="$BUNDLE/Resources/rubrica-python-$ARCH/bin/python3"
if [ -x "$EMBEDDED_PY" ]; then
  echo "$(date): Eingebettetes Python ($ARCH): $("$EMBEDDED_PY" --version 2>&1)"
  RUBRICA_PYTHON="$EMBEDDED_PY"
  if [ ! -f "$DATA_DIR/config.yaml" ]; then
    cp "$RESOURCES/config.yaml.example" "$DATA_DIR/config.yaml"
  fi
else
  # ── 2. Fallback: System-Python + venv ──────────────────────────────────────
  echo "$(date): Kein eingebettetes Python für $ARCH — Fallback auf System-Python/venv"
  source "$RESOURCES/bootstrap_venv.sh"
fi

cd "$RESOURCES"
export RUBRICA_DATA_DIR="$DATA_DIR"
exec "$RUBRICA_PYTHON" rubrica_menubar.py
LAUNCHER
chmod +x "$APP/Contents/MacOS/Rubrica Server"

# ── Info.plist ────────────────────────────────────────────────────────────────
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key>
  <string>ch.rubrica.server</string>
  <key>CFBundleName</key>
  <string>Rubrica Server</string>
  <key>CFBundleExecutable</key>
  <string>Rubrica Server</string>
  <key>CFBundleVersion</key>
  <string>${VERSION}</string>
  <key>CFBundleShortVersionString</key>
  <string>${VERSION}</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>LSUIElement</key>
  <true/>
  <key>NSHighResolutionCapable</key>
  <true/>
</dict>
</plist>
PLIST
echo -n "APPL????" > "$APP/Contents/PkgInfo"

echo "✓ $APP gebaut ($(du -sh "$APP" | cut -f1))"

# ── Bundle signieren + notarisieren (App zuerst, .pkg weiter unten) ──────────
# sign_bundle/notarize_and_staple (scripts/sign_lib.sh) sind ohne gesetzte
# RUBRICA_SIGN_*-Umgebungsvariablen No-Ops (ad-hoc-Signierung mit Warnung) -
# lokale Entwicklung ohne Zertifikat bleibt unveraendert moeglich.
sign_bundle "$APP"
notarize_and_staple "$APP"

# ── PKG-Installer ─────────────────────────────────────────────────────────────
if ! command -v pkgbuild &>/dev/null; then
  echo "⚠️  pkgbuild nicht gefunden - PKG wird uebersprungen"
  exit 0
fi

PKG_ROOT=$(mktemp -d)
PKG_SCRIPTS=$(mktemp -d)
mkdir -p "$PKG_ROOT/Applications"
cp -r "$APP" "$PKG_ROOT/Applications/"

# Wichtig: den Build-Ordner NICHT als "Rubrica Server.app" im Projektordner stehen
# lassen. macOS' PackageKit erkennt Bundles mit gleicher CFBundleIdentifier ueber
# Launch Services/Spotlight und leitet die Installation dorthin um ("relocation"),
# statt nach /Applications zu kopieren, wenn hier noch eine Kopie liegt. Deshalb
# wird die Launch-Services-Registrierung des Build-Pfads explizit aufgehoben,
# bevor er geloescht wird.
LSREGISTER="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
[ -x "$LSREGISTER" ] && "$LSREGISTER" -u "$APP" 2>/dev/null || true
rm -rf "$APP"

cat > "$PKG_SCRIPTS/preinstall" <<'PREINSTALL'
#!/bin/bash
# Laufende Instanz beenden, BEVOR die Programmdateien ersetzt werden: sonst
# arbeitet die laufende App auf einem halb ausgetauschten Bundle weiter (Python
# laedt Module erst bei Bedarf nach) und der Serverprozess kippt mitten im
# Betrieb. Erst launchd stilllegen - sonst startet KeepAlive sofort neu -,
# danach auch von Hand gestartete Instanzen.
#
# Die Agents werden ueber ihren INHALT gefunden (zeigen sie auf unser Bundle?)
# statt ueber eine Liste bekannter Label: die Bundle-ID hat im Lauf der Zeit
# gewechselt, und eine von Hand gepflegte Namensliste war schon einmal die
# Fehlerquelle (siehe Kommentar im postinstall).
CURRENT_USER=$(stat -f "%Su" /dev/console 2>/dev/null || echo "")
if [ -n "$CURRENT_USER" ] && [ "$CURRENT_USER" != "root" ]; then
  USER_UID=$(id -u "$CURRENT_USER")
  for PLIST in "/Users/$CURRENT_USER/Library/LaunchAgents"/*.plist; do
    [ -f "$PLIST" ] || continue
    grep -q "/Applications/Rubrica Server.app" "$PLIST" || continue
    LABEL=$(basename "$PLIST" .plist)
    sudo -u "$CURRENT_USER" launchctl bootout "gui/$USER_UID/$LABEL" 2>/dev/null || true
  done
  # Menubar-App und ihre Kindprozesse (uvicorn, Radicale) laufen alle aus dem
  # Bundle heraus - ein Muster auf den Bundle-Pfad erwischt sie gemeinsam. Der
  # System-Installer laeuft als eigene Anwendung (menubar/updater.py ruft "open"),
  # nicht als Kindprozess von Rubrica - er ist davon also nicht betroffen.
  pkill -f "/Applications/Rubrica Server.app/Contents/" 2>/dev/null || true
  sleep 1
fi
exit 0
PREINSTALL
chmod +x "$PKG_SCRIPTS/preinstall"

cat > "$PKG_SCRIPTS/postinstall" <<'POSTINSTALL'
#!/bin/bash
CURRENT_USER=$(stat -f "%Su" /dev/console 2>/dev/null || echo "")
[ -z "$CURRENT_USER" ] || [ "$CURRENT_USER" = "root" ] && exit 0

xattr -cr "/Applications/Rubrica Server.app" 2>/dev/null || true

# ── TLS-Zertifikat erzeugen und lokale CA systemweit vertrauen ────────────────
# Muss VOR dem Start der launchd-Dienste geschehen, damit Radicale das fertige
# Zertifikat vorfindet. Erzeugung laeuft als Nutzer (Dateien gehoeren dann dem
# Nutzer, Radicale kann key.pem lesen); die CA-Vertrauensstellung laeuft als root
# und braucht daher keinen interaktiven Dialog. Ohne diesen Schritt lehnt der
# Kontakte-Sync-Daemon von macOS die Verbindung still ab (siehe docs/konzept.md 9).
APP_RES="/Applications/Rubrica Server.app/Contents/Resources"
DATA_DIR="/Users/$CURRENT_USER/Library/Application Support/Rubrica"

# Muss VOR dem ersten App-Start erfasst werden (der legt config.yaml aus dem
# Beispiel an, sobald der launchd-Dienst unten hochfaehrt) - sonst liesse sich
# hinterher nicht mehr unterscheiden, ob dies eine frische Installation war
# oder ein Update einer bereits eingerichteten.
FRISCHE_INSTALLATION=0
[ -f "$DATA_DIR/config.yaml" ] || FRISCHE_INSTALLATION=1

TLS_DIR="$DATA_DIR/radicale-tls"
HOSTNAME_LOCAL="$(sudo -u "$CURRENT_USER" scutil --get LocalHostName 2>/dev/null || hostname).local"
if [ ! -f "$TLS_DIR/cert.pem" ]; then
  sudo -u "$CURRENT_USER" mkdir -p "$TLS_DIR"
  sudo -u "$CURRENT_USER" /bin/bash "$APP_RES/generate-cert.sh" "$TLS_DIR" "$HOSTNAME_LOCAL"
fi
if [ -f "$TLS_DIR/ca-cert.pem" ]; then
  security add-trusted-cert -d -r trustRoot -p ssl \
    -k /Library/Keychains/System.keychain "$TLS_DIR/ca-cert.pem" 2>/dev/null || true
fi

USER_UID=$(id -u "$CURRENT_USER")
LA_DIR="/Users/$CURRENT_USER/Library/LaunchAgents"
sudo -u "$CURRENT_USER" mkdir -p "$LA_DIR"

_install_agent() {
  local LABEL="$1"
  local EXECUTABLE="$2"
  local PLIST="$LA_DIR/$LABEL.plist"
  cat > "$PLIST" <<PLISTEOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$EXECUTABLE</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>ThrottleInterval</key>
  <integer>30</integer>
  <key>ProcessType</key>
  <string>Interactive</string>
</dict>
</plist>
PLISTEOF
  chown "$CURRENT_USER" "$PLIST"
  sudo -u "$CURRENT_USER" launchctl bootout "gui/$USER_UID/$LABEL" 2>/dev/null || true
  if ! sudo -u "$CURRENT_USER" launchctl bootstrap "gui/$USER_UID" "$PLIST" 2>/dev/null; then
    sudo -u "$CURRENT_USER" launchctl load "$PLIST" 2>/dev/null || true
  fi
}

# Migration: fruehere Versionen liefen unter einer anderen Bundle-ID und starteten
# Radicale als eigenen zweiten launchd-Dienst. Solche Plists entladen und
# entfernen, sonst liefe eine verwaiste zweite Instanz neben der neuen
# (Port-Konflikt auf 8001/8443).
#
# Erkennung ueber den Plist-INHALT statt ueber eine Liste bekannter Namen, und
# das AKTUELLE Label ausdruecklich ausgenommen. Genau hier lag der Fehler: beim
# Umbenennen der Bundle-ID wurde die Liste auf die NEUEN statt der ALTEN Namen
# gesetzt, worauf die Schleife den Agent wieder loeschte, den _install_agent
# unmittelbar davor angelegt hatte - Rubrica startete danach weder nach der
# Installation noch nach einem Neustart des Rechners.
for ALTE_PLIST in "$LA_DIR"/*.plist; do
  [ -f "$ALTE_PLIST" ] || continue
  grep -q "/Applications/Rubrica Server.app" "$ALTE_PLIST" || continue
  ALTES_LABEL=$(basename "$ALTE_PLIST" .plist)
  [ "$ALTES_LABEL" = "ch.rubrica.server" ] && continue
  sudo -u "$CURRENT_USER" launchctl bootout "gui/$USER_UID/$ALTES_LABEL" 2>/dev/null || true
  rm -f "$ALTE_PLIST"
done

# RunAtLoad startet Rubrica sofort, KeepAlive haelt es am Laufen; da der Agent in
# ~/Library/LaunchAgents liegt, startet er auch nach jedem Rechner-Neustart mit
# der Anmeldung wieder.
_install_agent "ch.rubrica.server" "/Applications/Rubrica Server.app/Contents/MacOS/Rubrica Server"

# Sicherheitsnetz, falls launchctl den Agent nicht annimmt (z.B. weil die Sitzung
# gerade keine GUI-Domain hat). Gefragt wird nach dem JOB, nicht nach dem Prozess:
# eine Prozesspruefung kurz nach dem Bootstrap findet die App noch nicht (sie
# startet gerade erst) und legte eine zweite daneben - genau das ergab zwei
# Symbole in der Menueleiste (Nutzer-Meldung beim Abnahmetest).
if ! sudo -u "$CURRENT_USER" launchctl print "gui/$USER_UID/ch.rubrica.server" >/dev/null 2>&1; then
  sudo -u "$CURRENT_USER" open -a "/Applications/Rubrica Server.app" 2>/dev/null || true
fi

# ── Bei einer frischen Installation den Einrichtungsassistenten oeffnen ───────
# Nur dann: bei einem Update ist der Tab ueberfluessig ("browser braucht es
# nicht", Nutzer-Rueckmeldung), beim ersten Mal faende man die Web-Oberflaeche
# sonst gar nicht - es gibt kein Dock-Icon, nur das Menueleisten-Symbol.
if [ "$FRISCHE_INSTALLATION" = "1" ]; then
  WEB_PORT=8001
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
    curl -s -o /dev/null "http://127.0.0.1:$WEB_PORT/" && break
    sleep 1
  done
  sudo -u "$CURRENT_USER" open "http://127.0.0.1:$WEB_PORT/" 2>/dev/null || true
fi

exit 0
POSTINSTALL
chmod +x "$PKG_SCRIPTS/postinstall"

PKGBUILD_SIGN_ARGS=()
if [ -n "$RUBRICA_SIGN_INSTALLER" ]; then
  PKGBUILD_SIGN_ARGS=(--sign "$RUBRICA_SIGN_INSTALLER")
else
  echo "⚠️  RUBRICA_SIGN_INSTALLER nicht gesetzt — .pkg bleibt unsigniert"
fi

pkgbuild \
  --root "$PKG_ROOT" \
  --scripts "$PKG_SCRIPTS" \
  --identifier "ch.rubrica.server" \
  --version "$VERSION" \
  --install-location "/" \
  "${PKGBUILD_SIGN_ARGS[@]}" \
  "$PKG"

rm -rf "$PKG_ROOT" "$PKG_SCRIPTS"
echo "✓ $PKG erstellt ($(du -sh "$PKG" | cut -f1))"

notarize_and_staple "$PKG"
