"""Prueft den Installer mit lokalen Dateien statt GitHub oder Venus OS."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHELL = (r'C:\Program Files\Git\bin\bash.exe' if os.name == 'nt'
         else shutil.which('bash'))


@unittest.skipUnless(SHELL and os.path.isfile(SHELL), 'Bash is required for installer tests')
class InstallerTests(unittest.TestCase):
  def test_activation_preserves_startup_and_detects_conflicts(self):
    with tempfile.TemporaryDirectory() as temporary:
      data = os.path.join(temporary, 'data')
      services = os.path.join(temporary, 'service')
      install = os.path.join(data, 'dbus-fronius-smartmeter')
      mock_bin = os.path.join(temporary, 'bin')
      os.makedirs(os.path.join(install, 'service'))
      os.makedirs(services)
      os.makedirs(mock_bin)
      with open(os.path.join(install, 'service', 'run'), 'w') as output:
        output.write('#!/bin/sh\n')
      os.chmod(os.path.join(install, 'service', 'run'), 0o755)
      with open(os.path.join(mock_bin, 'python3'), 'w', newline='\n') as output:
        output.write('#!/bin/sh\nexec "$TEST_PYTHON" "$@"\n')
      os.chmod(os.path.join(mock_bin, 'python3'), 0o755)
      rc_local = os.path.join(data, 'rc.local')
      original = '#!/bin/sh\n# existing startup\nexit 0\n'
      with open(rc_local, 'w', newline='\n') as output:
        output.write(original)
      environment = dict(os.environ, DATA_DIR=data, INSTALL_DIR=install,
                         SERVICE_DIR=services, MOCK_BIN=mock_bin,
                         TEST_PYTHON=sys.executable, PROJECT=PROJECT_ROOT)
      if os.name == 'nt':
        environment['MSYS'] = 'winsymlinks:sys'
      setup = '''
if command -v cygpath >/dev/null 2>&1; then
  DATA_DIR=$(cygpath -u "$DATA_DIR"); INSTALL_DIR=$(cygpath -u "$INSTALL_DIR")
  SERVICE_DIR=$(cygpath -u "$SERVICE_DIR"); MOCK_BIN=$(cygpath -u "$MOCK_BIN")
  TEST_PYTHON=$(cygpath -u "$TEST_PYTHON"); PROJECT=$(cygpath -u "$PROJECT")
  export DATA_DIR INSTALL_DIR SERVICE_DIR MOCK_BIN TEST_PYTHON PROJECT
fi
PATH="$MOCK_BIN:$PATH"; export PATH
'''
      def run_shell(command):
        return subprocess.run([SHELL, '-c', setup + command], env=environment,
                              capture_output=True, text=True, timeout=30)

      result = run_shell('sh "$PROJECT/activate.sh"')
      self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
      with open(rc_local) as source:
        activated = source.read()
      self.assertTrue(activated.startswith('#!/bin/sh\n# BEGIN dbus-fronius-smartmeter\n'))
      self.assertTrue(activated.endswith('# existing startup\nexit 0\n'))
      result = run_shell('sh "$PROJECT/activate.sh"')
      self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
      with open(rc_local) as source:
        self.assertEqual(source.read(), activated)
      result = run_shell('rm "$SERVICE_DIR/dbus-fronius-smartmeter"; '
                         'sh "$DATA_DIR/rc.local"; test -L "$SERVICE_DIR/dbus-fronius-smartmeter"')
      self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
      result = run_shell('rm "$SERVICE_DIR/dbus-fronius-smartmeter"; '
                         'touch "$SERVICE_DIR/dbus-fronius-smartmeter"; sh "$PROJECT/activate.sh"')
      self.assertNotEqual(result.returncode, 0)
      with open(rc_local) as source:
        self.assertEqual(source.read(), activated)
      os.unlink(rc_local)
      result = run_shell('rm "$SERVICE_DIR/dbus-fronius-smartmeter"; sh "$PROJECT/activate.sh"')
      self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
      with open(rc_local) as source:
        self.assertTrue(source.read().startswith('#!/bin/sh\n# BEGIN dbus-fronius-smartmeter\n'))

  def test_install_reinstall_and_download_failure(self):
    with tempfile.TemporaryDirectory() as temporary:
      fixture = os.path.join(temporary, 'fixture')
      mock_bin = os.path.join(fixture, 'bin')
      install = os.path.join(temporary, 'installed')
      os.makedirs(mock_bin)
      for filename, contents in (
          ('commit.json', {'sha': 'testcommit'}),
          ('tree.json', {'truncated': False, 'tree': [
              {'path': os.path.relpath(os.path.join(directory, name), PROJECT_ROOT).replace('\\', '/'),
               'type': 'blob'}
              for directory, _, filenames in os.walk(os.path.join(PROJECT_ROOT, 'lib'))
              for name in filenames]})):
        with open(os.path.join(fixture, filename), 'w') as output:
          json.dump(contents, output)
      for filename in ('vedbus.py', 've_utils.py'):
        with open(os.path.join(fixture, filename), 'w') as output:
          output.write('# Simulierte Victron-Datei\n')
      scripts = {
          'python3': '#!/bin/sh\nexec "$TEST_PYTHON" "$@"\n',
          'wget': '''#!/bin/sh
set -eu
destination=$3
url=$4
printf '%s\\n' "$url" >> "$DOWNLOAD_LOG"
case "$url" in
  *"${FAIL_MATCH:-__no_failure__}"*) exit 1 ;;
  */commits/master) cp "$FIXTURE/commit.json" "$destination" ;;
  */git/trees/*) cp "$FIXTURE/tree.json" "$destination" ;;
  */victronenergy/velib_python/testcommit/*) cp "$FIXTURE/${url##*/}" "$destination" ;;
  */wurmreem/venus.dbus-fronius-smartmeter/testcommit/*)
    cp "$PROJECT/${url#*/testcommit/}" "$destination" ;;
  *) exit 1 ;;
esac
''',
      }
      for name, contents in scripts.items():
        path = os.path.join(mock_bin, name)
        with open(path, 'w', newline='\n') as output:
          output.write(contents)
        os.chmod(path, 0o755)
      environment = dict(os.environ, FIXTURE=fixture, PROJECT=PROJECT_ROOT,
                         INSTALL_DIR=install, MOCK_BIN=mock_bin,
                         TEST_PYTHON=sys.executable,
                         DOWNLOAD_LOG=os.path.join(temporary, 'downloads.log'))
      command = '''
if command -v cygpath >/dev/null 2>&1; then
  FIXTURE=$(cygpath -u "$FIXTURE"); PROJECT=$(cygpath -u "$PROJECT")
  INSTALL_DIR=$(cygpath -u "$INSTALL_DIR"); MOCK_BIN=$(cygpath -u "$MOCK_BIN")
  TEST_PYTHON=$(cygpath -u "$TEST_PYTHON"); DOWNLOAD_LOG=$(cygpath -u "$DOWNLOAD_LOG")
  export FIXTURE PROJECT INSTALL_DIR MOCK_BIN TEST_PYTHON DOWNLOAD_LOG
fi
PATH="$MOCK_BIN:$PATH"; export PATH
exec sh "$PROJECT/install.sh"
'''
      def run_installer(**extra):
        return subprocess.run([SHELL, '-c', command], env=dict(environment, **extra),
                              capture_output=True, text=True, timeout=180)

      result = run_installer()
      self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
      config = os.path.join(install, 'settings.ini')
      with open(config, 'w') as output:
        output.write('existing configuration')
      result = run_installer()
      self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
      with open(config) as source:
        self.assertEqual(source.read(), 'existing configuration')
      with open(os.path.join(install, 'meter_reader.py')) as source:
        installed_reader = source.read()
      result = run_installer(FAIL_MATCH='meter_reader.py')
      self.assertNotEqual(result.returncode, 0)
      with open(os.path.join(install, 'meter_reader.py')) as source:
        self.assertEqual(source.read(), installed_reader)
      with open(config) as source:
        self.assertEqual(source.read(), 'existing configuration')
      with open(environment['DOWNLOAD_LOG']) as source:
        downloads = source.read()
      self.assertNotIn('/tests/', downloads)
      self.assertNotIn('/unit-test/', downloads)
      self.assertNotIn('/models/json/schema.json', downloads)


if __name__ == '__main__':
  unittest.main()