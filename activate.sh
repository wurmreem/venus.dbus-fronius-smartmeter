#!/bin/sh

# Aktiviert den installierten Dienst sofort und nach einem Neustart.
set -eu

DATA_DIR="${DATA_DIR:-/data}"
INSTALL_DIR="${INSTALL_DIR:-$DATA_DIR/dbus-fronius-smartmeter}"
SERVICE_DIR="${SERVICE_DIR:-/service}"
SERVICE_LINK="$SERVICE_DIR/dbus-fronius-smartmeter"
RC_LOCAL="$DATA_DIR/rc.local"

if [ ! -x "$INSTALL_DIR/service/run" ]; then
    echo "Fehler: Der Dienst ist nicht installiert oder service/run ist nicht ausfuehrbar." >&2
    exit 1
fi
if [ ! -d "$SERVICE_DIR" ]; then
    echo "Fehler: Das Venus-OS-Dienstverzeichnis $SERVICE_DIR fehlt." >&2
    exit 1
fi
if [ -e "$SERVICE_LINK" ] || [ -L "$SERVICE_LINK" ]; then
    if [ ! -L "$SERVICE_LINK" ] || [ "$(readlink "$SERVICE_LINK")" != "$INSTALL_DIR/service" ]; then
        echo "Fehler: $SERVICE_LINK wird bereits fuer einen anderen Dienst verwendet." >&2
        exit 1
    fi
fi

echo "Richte den automatischen Start in $RC_LOCAL ein ..."
# Der markierte Block wird nach der Shebang-Zeile eingefuegt, auch vor einem exit.
python3 - "$RC_LOCAL" "$INSTALL_DIR/service" "$SERVICE_LINK" <<'PY'
import os
import shlex
import stat
import sys
import tempfile

path, service, link = sys.argv[1:]
begin = '# BEGIN dbus-fronius-smartmeter'
end = '# END dbus-fronius-smartmeter'
if os.path.islink(path):
    sys.exit('Fehler: rc.local ist ein symbolischer Link und wird nicht veraendert.')
if os.path.exists(path):
    if not os.path.isfile(path):
        sys.exit('Fehler: rc.local ist keine regulaere Datei.')
    with open(path, 'rb') as source:
        original = source.read()
    if not original.startswith(b'#!') or b'\n' not in original:
        sys.exit('Fehler: Bestehende rc.local hat keine gueltige Shebang-Zeile.')
    mode = stat.S_IMODE(os.stat(path).st_mode) | stat.S_IXUSR
else:
    original = b'#!/bin/sh\n'
    mode = 0o755

newline = '\r\n' if b'\r\n' in original.split(b'\n', 1)[0] + b'\n' else '\n'
quoted_service, quoted_link = shlex.quote(service), shlex.quote(link)
block = newline.join((begin,
    'if [ ! -e {0} ] && [ ! -L {0} ]; then'.format(quoted_link),
    '    ln -s {0} {1}'.format(quoted_service, quoted_link),
    'fi', end, '')) + newline
block_bytes = block.encode('utf-8')
if begin.encode() in original or end.encode() in original:
    if original.count(block_bytes) != 1:
        sys.exit('Fehler: Ein abweichender Aktivierungsblock ist bereits vorhanden.')
    updated = original
else:
    first_line, remaining = original.split(b'\n', 1)
    updated = first_line + b'\n' + block_bytes + remaining

descriptor, temporary = tempfile.mkstemp(prefix='.rc.local.', dir=os.path.dirname(path))
try:
    with os.fdopen(descriptor, 'wb') as destination:
        destination.write(updated)
    os.chmod(temporary, mode)
    if os.path.exists(path) and hasattr(os, 'chown'):
        previous = os.stat(path)
        os.chown(temporary, previous.st_uid, previous.st_gid)
    os.replace(temporary, path)
finally:
    if os.path.exists(temporary):
        os.unlink(temporary)
PY

# Der Symlink startet den Dienst durch den Venus-OS-Service-Manager.
if [ -L "$SERVICE_LINK" ]; then
    echo "Der Dienst ist bereits aktiviert."
else
    echo "Starte den Dienst ..."
    ln -s "$INSTALL_DIR/service" "$SERVICE_LINK"
fi
echo "Aktivierung abgeschlossen. Status: svstat $SERVICE_LINK"
echo "Messwerte und Vorzeichen vor der Verwendung fuer die Regelung pruefen."