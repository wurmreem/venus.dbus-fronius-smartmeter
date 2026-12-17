#!/usr/bin/env python

"""
Created by Ralf Zimmermann (mail@ralfzimmermann.de) in 2020.
This code and its documentation can be found on: https://github.com/RalfZim/venus.dbus-fronius-smartmeter
Used https://github.com/victronenergy/velib_python/blob/master/dbusdummyservice.py as basis for this service.
Liest den Fronius Smart Meter mit den REST- oder Modbus-Einstellungen aus
settings.ini und stellt die Werte ueber Venus OS D-Bus bereit. Bei Lesefehlern
werden Verbindung und Messwerte bis zur Wiederherstellung als ungueltig markiert.
"""
try:
  import gobject  # Python 2.x
except:
  from gi.repository import GLib as gobject # Python 3.x
import platform
import logging
import sys
import os
from meter_reader import MeterReader, load_settings
try:
  import thread   # for daemon = True  / Python 2.x
except:
  import _thread as thread   # for daemon = True  / Python 3.x

# our own packages
sys.path.insert(1, os.path.join(os.path.dirname(__file__), '../ext/velib_python'))
from vedbus import VeDbusService

path_UpdateIndex = '/UpdateIndex'


class DbusDummyService:
  def __init__(self, servicename, deviceinstance, paths, reader, productname='Fronius Smart Meter', connection='Fronius Smart Meter service'):
    self._dbusservice = VeDbusService(servicename)
    self._paths = paths
    self._reader = reader

    logging.debug("%s /DeviceInstance = %d" % (servicename, deviceinstance))

    # Create the management objects, as specified in the ccgx dbus-api document
    self._dbusservice.add_path('/Mgmt/ProcessName', __file__)
    self._dbusservice.add_path('/Mgmt/ProcessVersion', 'Unkown version, and running on Python ' + platform.python_version())
    self._dbusservice.add_path('/Mgmt/Connection', connection)

    # Create the mandatory objects
    self._dbusservice.add_path('/DeviceInstance', deviceinstance)
    self._dbusservice.add_path('/ProductId', 16) # value used in ac_sensor_bridge.cpp of dbus-cgwacs
    self._dbusservice.add_path('/ProductName', productname)
    self._dbusservice.add_path('/FirmwareVersion', 0.1)
    self._dbusservice.add_path('/HardwareVersion', 0)
    self._dbusservice.add_path('/Connected', 0)

    for path, settings in self._paths.items():
      self._dbusservice.add_path(
        path, settings['initial'], writeable=True, onchangecallback=self._handlechangedvalue)

    gobject.timeout_add(max(1, int(reader.settings['interval'] * 1000)), self._update)

  def _update(self):
    try:
      values = self._reader.read()
      for path, value in values.items():
        self._dbusservice[path] = value
      self._dbusservice['/Connected'] = 1
      self._dbusservice[path_UpdateIndex] = (self._dbusservice[path_UpdateIndex] + 1) % 256
      logging.info("Grid power: %.0f W", values['/Ac/Power'])
    except Exception as error:
      logging.warning("Could not read from Fronius PV inverter: %s", error)
      self._dbusservice['/Connected'] = 0
      for path in self._paths:
        if path != path_UpdateIndex:
          self._dbusservice[path] = None
    return True

  def _handlechangedvalue(self, path, value):
    logging.debug("someone else updated %s to %s" % (path, value))
    return True # accept the change

def main():
  logging.basicConfig(level=logging.DEBUG) # use .INFO for less logging
  thread.daemon = True # allow the program to quit
  settings = load_settings()
  reader = MeterReader(settings)

  from dbus.mainloop.glib import DBusGMainLoop
  # Have a mainloop, so we can send/receive asynchronous calls to and from dbus
  DBusGMainLoop(set_as_default=True)

  pvac_output = DbusDummyService(
    servicename='com.victronenergy.grid.mymeter',
    deviceinstance=0,
    reader=reader,
    connection='{} {}:{}'.format(settings['protocol'].upper(), settings['host'], settings['port']),
    paths={
      '/Ac/Power': {'initial': None},
      '/Ac/L1/Voltage': {'initial': None},
      '/Ac/L2/Voltage': {'initial': None},
      '/Ac/L3/Voltage': {'initial': None},
      '/Ac/L1/Current': {'initial': None},
      '/Ac/L2/Current': {'initial': None},
      '/Ac/L3/Current': {'initial': None},
      '/Ac/L1/Power': {'initial': None},
      '/Ac/L2/Power': {'initial': None},
      '/Ac/L3/Power': {'initial': None},
      '/Ac/Energy/Forward': {'initial': None}, # energy bought from the grid
      '/Ac/Energy/Reverse': {'initial': None}, # energy sold to the grid
      path_UpdateIndex: {'initial': 0},
    })

  logging.info('Connected to dbus, and switching over to gobject.MainLoop() (= event based)')
  mainloop = gobject.MainLoop()
  mainloop.run()

if __name__ == "__main__":
  main()
