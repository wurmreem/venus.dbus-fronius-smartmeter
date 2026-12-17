"""Laedt Einstellungen und liest Fronius-Werte ueber REST oder SunSpec Modbus.

Der Venus-OS-Dienst und check_settings.py nutzen dieses Modul. Es wandelt die Werte
in D-Bus-Pfade um: Leistung in Watt und Energie in Kilowattstunden.
"""

import configparser
import json
import math
import os
import sys
from urllib.parse import urlencode
from urllib.request import urlopen


CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'settings.ini')
METER_MODELS = (201, 202, 203, 211, 212, 213)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'lib'))


def load_settings(path=CONFIG_PATH):
  config = configparser.ConfigParser()
  if not config.read(path):
    raise ValueError('Configuration file not found: {}'.format(path))

  protocol = config.get('connection', 'protocol').strip().lower()
  host = config.get('connection', 'host').strip()
  timeout = config.getfloat('connection', 'timeout')
  if protocol not in ('rest', 'modbus'):
    raise ValueError('protocol must be rest or modbus')
  if config.has_option(protocol, 'interval'):
    interval = config.getfloat(protocol, 'interval')
  else:
    interval = config.getfloat('connection', 'interval')
  if not host or not math.isfinite(timeout) or not math.isfinite(interval) or timeout <= 0 or interval <= 0:
    raise ValueError('host, timeout and interval must be valid')

  settings = {'protocol': protocol, 'host': host, 'timeout': timeout, 'interval': interval}
  if protocol == 'rest':
    settings['port'] = config.getint('rest', 'port')
    settings['device_id'] = config.getint('rest', 'device_id')
    if settings['device_id'] < 0:
      raise ValueError('REST device_id must not be negative')
  else:
    settings['port'] = config.getint('modbus', 'port')
    settings['unit_id'] = config.getint('modbus', 'unit_id')
    settings['meter_index'] = config.getint('modbus', 'meter_index')
    settings['power_sign'] = config.getint('modbus', 'power_sign')
    if not 0 <= settings['unit_id'] <= 255 or settings['meter_index'] < 0:
      raise ValueError('Invalid Modbus unit_id or meter_index')
    if settings['power_sign'] not in (-1, 1):
      raise ValueError('Modbus power_sign must be 1 or -1')
  if not 1 <= settings['port'] <= 65535:
    raise ValueError('port must be between 1 and 65535')
  return settings


def number(value):
  if value is None:
    return None
  value = float(value)
  return value if math.isfinite(value) else None


def rest_values(data):
  values = {'/Ac/Power': number(data['PowerReal_P_Sum'])}
  single_phase = data.get('Details', {}).get('Model') in ('Smart Meter 63A-1', 'Smart Meter TS 100A-1')
  for phase in range(1, 4):
    for path, key in (('Voltage', 'Voltage_AC_Phase_'), ('Current', 'Current_AC_Phase_'), ('Power', 'PowerReal_P_Phase_')):
      value = data.get(key + str(phase))
      if single_phase and phase > 1:
        value = 0
      values['/Ac/L{}/{}'.format(phase, path)] = number(value)
  for path, key in (('Forward', 'EnergyReal_WAC_Sum_Consumed'), ('Reverse', 'EnergyReal_WAC_Sum_Produced')):
    value = number(data.get(key))
    values['/Ac/Energy/' + path] = value / 1000 if value is not None else None
  if values['/Ac/Power'] is None:
    raise ValueError('REST response has no valid total power')
  return values


def modbus_values(model, power_sign):
  def point(name):
    item = model.points.get(name)
    return number(item.cvalue) if item is not None else None

  power = point('W')
  if power is None:
    raise ValueError('SunSpec meter has no valid total power')
  values = {'/Ac/Power': power * power_sign}
  for phase, letter in enumerate('ABC', 1):
    for path, name in (('Voltage', 'PhVph'), ('Current', 'Aph'), ('Power', 'Wph')):
      value = point(name + letter)
      if value is not None and path == 'Power':
        value *= power_sign
      values['/Ac/L{}/{}'.format(phase, path)] = value
  for path, name in (('Forward', 'TotWhImp'), ('Reverse', 'TotWhExp')):
    value = point(name)
    values['/Ac/Energy/' + path] = value / 1000 if value is not None else None
  return values


class MeterReader:
  def __init__(self, settings):
    self.settings = settings
    self.device = None
    self.model = None

  def close(self):
    if self.device is not None:
      self.device.disconnect()
    self.device = None
    self.model = None

  def read(self):
    if self.settings['protocol'] == 'rest':
      query = urlencode({'Scope': 'Device', 'DeviceId': self.settings['device_id'], 'DataCollection': 'MeterRealtimeData'})
      url = 'http://{}:{}/solar_api/v1/GetMeterRealtimeData.cgi?{}'.format(self.settings['host'], self.settings['port'], query)
      with urlopen(url, timeout=self.settings['timeout']) as response:
        result = json.load(response)
      status = result.get('Head', {}).get('Status', {})
      if status.get('Code', 0) != 0:
        raise ValueError('Fronius REST API error: {}'.format(status))
      return rest_values(result['Body']['Data'])

    try:
      if self.model is None:
        from sunspec2.modbus.client import SunSpecModbusClientDeviceTCP
        self.device = SunSpecModbusClientDeviceTCP(slave_id=self.settings['unit_id'], ipaddr=self.settings['host'], ipport=self.settings['port'], timeout=self.settings['timeout'])
        self.device.scan()
        models = [model for model_id in METER_MODELS for model in self.device.models.get(model_id, [])]
        index = self.settings['meter_index']
        if index >= len(models):
          raise ValueError('No SunSpec meter at index {}; found {} meter model(s) on unit {}'.format(index, len(models), self.settings['unit_id']))
        self.model = models[index]
      self.model.read()
      return modbus_values(self.model, self.settings['power_sign'])
    except Exception:
      self.close()
      raise