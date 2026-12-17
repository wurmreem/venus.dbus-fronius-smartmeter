"""Automatisierte Tests fuer Einstellungen, Messwerte, Diagnose und D-Bus.

Verwendet simulierte Geraete und einen lokalen Testserver statt eines echten
Wechselrichters. Der Live-Performance-Test befindet sich in check_settings.py.
"""

import importlib.util
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import Mock, patch

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from meter_reader import MeterReader, load_settings, modbus_values, rest_values
from check_settings import measure_stage, run_benchmark


class MeterReaderTests(unittest.TestCase):
  def test_diagnostic_requires_check_to_access_settings(self):
    script = os.path.join(PROJECT_ROOT, 'check_settings.py')
    for args in ([], ['--config', os.path.join(PROJECT_ROOT, 'missing-settings.ini')]):
      with self.subTest(args=args):
        result = subprocess.run([sys.executable, script] + args, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--check', result.stdout)
        self.assertIn('usage:', result.stdout)
    for mode in ('--repeat', '--benchmark'):
      with self.subTest(mode=mode):
        result = subprocess.run([sys.executable, script, mode], capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('require --check', result.stderr)

  def test_protocol_intervals_and_legacy_fallback(self):
    template = ('[connection]\nprotocol = {}\nhost = localhost\ntimeout = 5\n{}'
                '[rest]\nport = 80\ndevice_id = 0\n{}'
                '[modbus]\nport = 502\nunit_id = 1\nmeter_index = 0\npower_sign = 1\n{}')
    with tempfile.NamedTemporaryFile(mode='w', delete=False) as config:
      path = config.name
    try:
      for protocol, legacy_interval, rest_interval, modbus_interval, expected in (
          ('rest', '', 'interval = 1\n', 'interval = 0.2\n', 1),
          ('modbus', '', 'interval = 1\n', 'interval = 0.2\n', 0.2),
          ('modbus', 'interval = 3\n', 'interval = 1\n', '', 3),
          ('modbus', 'interval = 3\n', 'interval = 1\n', 'interval = 0.2\n', 0.2)):
        with self.subTest(protocol=protocol, expected=expected):
          with open(path, 'w') as config:
            config.write(template.format(protocol, legacy_interval, rest_interval, modbus_interval))
          self.assertEqual(load_settings(path)['interval'], expected)
    finally:
      os.unlink(path)

  def test_benchmark_measures_cadence_and_stops_on_slow_read(self):
    clock = [0.0]
    reader = Mock()
    def sleep(seconds):
      clock[0] += seconds
    def read():
      clock[0] += 0.15
    reader.read.side_effect = read
    with patch('check_settings.time.monotonic', side_effect=lambda: clock[0]), \
         patch('check_settings.time.sleep', side_effect=sleep), \
         patch('builtins.print') as output:
      self.assertEqual(run_benchmark(reader, 300, 3), 0)
    stages = [json.loads(call.args[0]) for call in output.call_args_list]
    self.assertEqual([stage['interval_ms'] for stage in stages[:-1]], [300, 200, 100])
    self.assertTrue(stages[1]['stable'])
    self.assertEqual(stages[1]['actual_interval_ms'], 200)
    self.assertEqual(stages[1]['actual_reads_per_second'], 5)
    self.assertFalse(stages[2]['stable'])
    self.assertEqual(stages[-1]['best_tested_interval_ms'], 200)
    self.assertEqual(stages[-1]['target_reads_per_second'], 5)

  def test_benchmark_reports_read_errors(self):
    reader = Mock()
    reader.read.side_effect = OSError('offline')
    result = measure_stage(reader, 100, 2)
    self.assertEqual(result['successful_reads'], 0)
    self.assertEqual(result['error'], 'offline')
    self.assertFalse(result['stable'])

  def test_rest_values_and_single_phase(self):
    values = rest_values({'PowerReal_P_Sum': 1200, 'Details': {'Model': 'Smart Meter 63A-1'},
                          'Voltage_AC_Phase_1': 230, 'EnergyReal_WAC_Sum_Consumed': 12500,
                          'EnergyReal_WAC_Sum_Produced': 3500})
    self.assertEqual(values['/Ac/Power'], 1200)
    self.assertEqual(values['/Ac/L2/Voltage'], 0)
    self.assertEqual(values['/Ac/Energy/Forward'], 12.5)
    self.assertEqual(values['/Ac/Energy/Reverse'], 3.5)

  def test_modbus_values_use_scaled_points_and_power_sign(self):
    model = Mock()
    model.points = {name: Mock(cvalue=value) for name, value in {
      'W': -400, 'WphA': -100, 'PhVphA': 231.5, 'TotWhImp': 12500, 'TotWhExp': 3000}.items()}
    values = modbus_values(model, -1)
    self.assertEqual(values['/Ac/Power'], 400)
    self.assertEqual(values['/Ac/L1/Power'], 100)
    self.assertEqual(values['/Ac/L1/Voltage'], 231.5)
    self.assertIsNone(values['/Ac/L2/Power'])
    self.assertEqual(values['/Ac/Energy/Forward'], 12.5)
    self.assertEqual(values['/Ac/Energy/Reverse'], 3)

  def test_missing_power_is_rejected(self):
    model = Mock()
    model.points = {'W': Mock(cvalue=float('nan'))}
    with self.assertRaises(ValueError):
      modbus_values(model, 1)

  def test_rest_error_is_reported(self):
    settings = {'protocol': 'rest', 'host': 'example.com', 'port': 80, 'device_id': 0, 'timeout': 1}
    response = Mock()
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    response.read.return_value = b'{"Head":{"Status":{"Code":1}}}'
    with patch('meter_reader.urlopen', return_value=response):
      with self.assertRaisesRegex(ValueError, 'REST API error'):
        MeterReader(settings).read()

  def test_diagnostic_script_reads_rest_from_config(self):
    class Handler(BaseHTTPRequestHandler):
      def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({'Head': {'Status': {'Code': 0}}, 'Body': {'Data': {
          'PowerReal_P_Sum': 42, 'EnergyReal_WAC_Sum_Consumed': 12000,
          'EnergyReal_WAC_Sum_Produced': 3000}}}).encode())

      def log_message(self, format, *args):
        pass

    server = HTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
      with tempfile.NamedTemporaryFile(mode='w', delete=False) as config:
        config.write('[connection]\nprotocol = rest\nhost = 127.0.0.1\ntimeout = 2\ninterval = 1\n'
                     '[rest]\nport = {}\ndevice_id = 0\n'.format(server.server_port))
        path = config.name
      try:
        script = os.path.join(PROJECT_ROOT, 'check_settings.py')
        result = subprocess.run([sys.executable, script, '--config', path, '--check'], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['/Ac/Power'], 42)
        self.assertEqual(json.loads(result.stdout)['/Ac/Energy/Forward'], 12)
        result = subprocess.run([sys.executable, script, '--config', path, '--check', '--benchmark',
               '--benchmark-start-ms', '100', '--benchmark-samples', '2'],
              capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        stages = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertTrue(stages[0]['stable'])
        self.assertEqual(stages[0]['successful_reads'], 2)
        self.assertEqual(stages[1]['best_tested_interval_ms'], 100)
      finally:
        os.unlink(path)
    finally:
      server.shutdown()
      server.server_close()
      thread.join()

  def test_invalid_settings_are_rejected(self):
    with tempfile.NamedTemporaryFile(mode='w', delete=False) as config:
      config.write('[connection]\nprotocol = rest\nhost = localhost\ntimeout = nan\ninterval = 1\n[rest]\nport = 80\ndevice_id = 0\n')
      path = config.name
    try:
      with self.assertRaises(ValueError):
        load_settings(path)
    finally:
      os.unlink(path)

  def test_service_marks_values_invalid_until_recovery(self):
    modules = {'gobject': types.ModuleType('gobject'), 'vedbus': types.ModuleType('vedbus')}
    modules['vedbus'].VeDbusService = Mock()
    path = os.path.join(PROJECT_ROOT, 'dbus-fronius-smartmeter.py')
    with patch.dict(sys.modules, modules):
      spec = importlib.util.spec_from_file_location('fronius_service', path)
      module = importlib.util.module_from_spec(spec)
      spec.loader.exec_module(module)
    service = module.DbusDummyService.__new__(module.DbusDummyService)
    service._paths = {'/Ac/Power': {}, '/Ac/L1/Power': {}, '/UpdateIndex': {}}
    service._dbusservice = {'/Ac/Power': 100, '/Ac/L1/Power': 30, '/Connected': 1, '/UpdateIndex': 7}
    service._reader = Mock()
    service._reader.read.side_effect = [OSError('offline'), {'/Ac/Power': 200, '/Ac/L1/Power': None}]
    self.assertTrue(service._update())
    self.assertEqual(service._dbusservice['/Connected'], 0)
    self.assertIsNone(service._dbusservice['/Ac/Power'])
    self.assertIsNone(service._dbusservice['/Ac/L1/Power'])
    self.assertEqual(service._dbusservice['/UpdateIndex'], 7)
    self.assertTrue(service._update())
    self.assertEqual(service._dbusservice['/Connected'], 1)
    self.assertEqual(service._dbusservice['/Ac/Power'], 200)
    self.assertEqual(service._dbusservice['/UpdateIndex'], 8)

  def test_real_sunspec_scan_and_scaled_values(self):
    try:
      from sunspec2 import device
      from sunspec2.modbus.client import SunSpecModbusClientDeviceTCP
    except ImportError:
      self.skipTest('pysunspec2 is not installed')

    points = device.get_model_def(203)['group']['points']
    registers = bytearray()
    values = {'ID': 203, 'L': sum(item.get('size', 1) for item in points) - 2,
              'W': 123, 'W_SF': 1, 'PhVphA': 2315, 'V_SF': -1,
              'TotWhImp': 12500, 'TotWhExp': 3000}
    for item in points:
      size = item.get('size', 1)
      value = values.get(item['name'], 0)
      registers.extend(int(value).to_bytes(size * 2, 'big', signed=value < 0))
    data = b'SunS' + bytes(registers) + struct.pack('>H', 0xffff)

    def read_registers(address, count, *args, **kwargs):
      offset = (address - 40000) * 2
      if offset < 0 or offset + count * 2 > len(data):
        raise ValueError('Invalid register range')
      return data[offset:offset + count * 2]

    settings = {'protocol': 'modbus', 'host': '127.0.0.1', 'port': 502,
                'unit_id': 1, 'timeout': 1, 'meter_index': 0, 'power_sign': 1}
    with patch.object(SunSpecModbusClientDeviceTCP, 'connect'), \
         patch.object(SunSpecModbusClientDeviceTCP, 'disconnect'), \
         patch.object(SunSpecModbusClientDeviceTCP, 'is_connected', return_value=True), \
         patch.object(SunSpecModbusClientDeviceTCP, 'read', side_effect=read_registers):
      reader = MeterReader(settings)
      result = reader.read()
      reader.close()
    self.assertEqual(result['/Ac/Power'], 1230)
    self.assertEqual(result['/Ac/L1/Voltage'], 231.5)
    self.assertEqual(result['/Ac/Energy/Forward'], 12.5)
    self.assertEqual(result['/Ac/Energy/Reverse'], 3)

  def test_modbus_read_failure_forces_rescan(self):
    try:
      from sunspec2.modbus.client import SunSpecModbusClientDeviceTCP
    except ImportError:
      self.skipTest('pysunspec2 is not installed')
    settings = {'protocol': 'modbus', 'host': '127.0.0.1', 'port': 502,
                'unit_id': 1, 'timeout': 1, 'meter_index': 0, 'power_sign': 1}
    model = Mock()
    model.read.side_effect = [OSError('offline'), None]
    model.points = {'W': Mock(cvalue=25)}
    device = Mock()
    device.models = {203: [model]}
    with patch('sunspec2.modbus.client.SunSpecModbusClientDeviceTCP', return_value=device):
      reader = MeterReader(settings)
      with self.assertRaises(OSError):
        reader.read()
      self.assertEqual(reader.read()['/Ac/Power'], 25)
      self.assertEqual(device.scan.call_count, 2)
      reader.close()


if __name__ == '__main__':
  unittest.main()