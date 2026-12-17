#!/bin/sh

# Installiert den Dienst unter /data. Bestehende Einstellungen bleiben erhalten.
set -eu

REPO_API="https://api.github.com/repos/wurmreem/venus.dbus-fronius-smartmeter"
REPO_RAW="https://raw.githubusercontent.com/wurmreem/venus.dbus-fronius-smartmeter"
VELIB_API="https://api.github.com/repos/victronenergy/velib_python"
VELIB_RAW="https://raw.githubusercontent.com/victronenergy/velib_python"
INSTALL_DIR="${INSTALL_DIR:-/data/dbus-fronius-smartmeter}"

for command in wget python3 mktemp; do
    if ! command -v "$command" >/dev/null 2>&1; then
        echo "Fehler: $command wird fuer die Installation benoetigt." >&2
        exit 1
    fi
done

# Alle Downloads zuerst abseits einer bestehenden Installation vorbereiten.
mkdir -p "$(dirname "$INSTALL_DIR")"
STAGING=$(mktemp -d "$(dirname "$INSTALL_DIR")/.fronius-install.XXXXXX")
trap 'rm -rf "$STAGING"' 0
trap 'exit 1' 1 2 15

download() {
    url=$1
    destination=$2
    mkdir -p "$(dirname "$destination")"
    if ! wget -q -O "$destination" "$url"; then
        echo "Fehler beim Download: $url" >&2
        exit 1
    fi
    if [ ! -s "$destination" ]; then
        case "$destination" in
            */__init__.py) ;;
            *) echo "Fehler: Leere Datei heruntergeladen: $url" >&2; exit 1 ;;
        esac
    fi
}

echo "Ermittle den aktuellen GitHub-Stand ..."
download "$REPO_API/commits/master" "$STAGING/commit.json"
COMMIT=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["sha"])' "$STAGING/commit.json")
download "$REPO_API/git/trees/$COMMIT?recursive=1" "$STAGING/tree.json"

# Der Git-Baum liefert nur die fuer Modbus benoetigten Python- und Modelldateien.
python3 - "$STAGING/tree.json" "$STAGING/files.txt" <<'PY'
import json
import sys

with open(sys.argv[1]) as source:
    tree = json.load(source)
if tree.get('truncated'):
    sys.exit('Fehler: Der GitHub-Dateibaum ist unvollstaendig.')
paths = set()
sunspec_files = {
    'lib/sunspec2/__init__.py', 'lib/sunspec2/device.py',
    'lib/sunspec2/mb.py', 'lib/sunspec2/mdef.py', 'lib/sunspec2/smdx.py',
    'lib/sunspec2/modbus/__init__.py', 'lib/sunspec2/modbus/client.py',
    'lib/sunspec2/modbus/modbus.py',
}
for entry in tree['tree']:
    path = entry['path']
    if entry['type'] != 'blob':
        continue
    if (path.startswith('lib/serial/') and path.endswith('.py') or
            path in sunspec_files or
            path.startswith('lib/sunspec2/models/json/model_') and path.endswith('.json') or
            path in ('lib/pysunspec2-1.3.7.dist-info/LICENSE',
                     'lib/pyserial-3.5.dist-info/LICENSE.txt')):
        paths.add(path)
required = sunspec_files | {
    'lib/serial/__init__.py',
    'lib/pysunspec2-1.3.7.dist-info/LICENSE', 'lib/pyserial-3.5.dist-info/LICENSE.txt',
}
required.update('lib/sunspec2/models/json/model_{}.json'.format(model)
                for model in (1, 201, 202, 203, 211, 212, 213))
missing = required - paths
if missing:
    sys.exit('Fehler: Projektdateien fehlen auf GitHub: ' + ', '.join(sorted(missing)))
with open(sys.argv[2], 'w', newline='\n') as destination:
    destination.write('\n'.join(sorted(paths)) + '\n')
PY

echo "Lade Dienst und Modbus-Bibliotheken von Commit $COMMIT ..."
for file in dbus-fronius-smartmeter.py meter_reader.py check_settings.py settings.ini kill_me.sh activate.sh service/run; do
    download "$REPO_RAW/$COMMIT/$file" "$STAGING/project/$file"
done
while IFS= read -r file; do
    download "$REPO_RAW/$COMMIT/$file" "$STAGING/project/$file"
done < "$STAGING/files.txt"

echo "Lade Victron-D-Bus-Hilfsdateien ..."
download "$VELIB_API/commits/master" "$STAGING/velib-commit.json"
VELIB_COMMIT=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["sha"])' "$STAGING/velib-commit.json")
for file in vedbus.py ve_utils.py; do
    download "$VELIB_RAW/$VELIB_COMMIT/$file" "$STAGING/project/$file"
done

echo "Pruefe die lokalen Modbus-Bibliotheken ..."
python3 -S - "$STAGING/project" <<'PY'
import os
import sys

sys.path.insert(0, os.path.join(sys.argv[1], 'lib'))
import serial
import sunspec2.modbus.client
from sunspec2.device import get_model_def

for model in (1, 201, 202, 203, 211, 212, 213):
    get_model_def(model)
PY

echo "Installiere nach $INSTALL_DIR ..."
mkdir -p "$INSTALL_DIR/service"
for file in dbus-fronius-smartmeter.py meter_reader.py check_settings.py kill_me.sh activate.sh vedbus.py ve_utils.py; do
    cp "$STAGING/project/$file" "$INSTALL_DIR/$file"
done
cp "$STAGING/project/service/run" "$INSTALL_DIR/service/run"
cp -R "$STAGING/project/lib" "$INSTALL_DIR/"
if [ -e "$INSTALL_DIR/settings.ini" ]; then
    echo "Vorhandene settings.ini bleibt erhalten."
else
    cp "$STAGING/project/settings.ini" "$INSTALL_DIR/settings.ini"
    echo "Beispielkonfiguration wurde angelegt."
fi
chmod 755 "$INSTALL_DIR/service/run" "$INSTALL_DIR/kill_me.sh" "$INSTALL_DIR/activate.sh"

echo "Installation abgeschlossen. Der Dienst wurde nicht automatisch gestartet."
echo "1. Einstellungen bearbeiten: $INSTALL_DIR/settings.ini"
echo "2. Verbindung pruefen: python3 $INSTALL_DIR/check_settings.py --check"
echo "3. Nach erfolgreicher Pruefung aktivieren: $INSTALL_DIR/activate.sh"