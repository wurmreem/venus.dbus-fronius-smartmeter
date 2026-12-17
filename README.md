# dbus-fronius-smartmeter Service with REST/ModBus

### Purpose

This service is intended to run on compatible devices with Victron Venus OS.

The Python script cyclically reads data from the Fronius SmartMeter via the Fronius REST API or SunSpec Modbus TCP and publishes information on D-Bus. This makes Venus OS work as if you had a physical Victron Grid Meter installed.

### Configuration

Edit `settings.ini` before starting the service:

- `[connection]`: select `protocol = rest` or `modbus`, set `host` to the inverter IP or hostname, and set `timeout` in seconds.
- `[rest]`: set the HTTP `port`, Fronius Solar API `device_id` (usually 0), and `interval` in seconds.
- `[modbus]`: set the TCP `port`, the meter's `unit_id`, and `interval` in seconds. The example unit ID is not a verified default for every inverter. Set `meter_index` to select among SunSpec meter models on that unit, starting at 0. `power_sign` is 1 or -1 and reverses the total and phase power signs, not the energy counters.

Each protocol uses its own interval. For compatibility with older configurations, `[connection] interval` is used when the active protocol does not specify one.

Enable Modbus TCP on the inverter when using Modbus. The inverter must expose the connected meter as a SunSpec meter model (201-203 or 211-213). Verify the unit ID and available values for your inverter. Values unavailable from the meter are published as invalid rather than zero.

The service requires Python 3. Modbus uses the included `lib` directory containing `pysunspec2` 1.3.7, its SunSpec models and `pyserial` 3.5; no pip installation or internet access is required on Venus OS. The upstream SunSpec package declares support for Python 3.5 and newer, including Python 3.12. Compatibility with a particular Venus OS image and its Python standard-library modules must still be verified on the device.

Test the selected protocol without starting D-Bus:

```sh
python3 /data/dbus-fronius-smartmeter/check_settings.py --check
python3 /data/dbus-fronius-smartmeter/check_settings.py --check --repeat
```

Without arguments, the script prints help and does not connect. `--check` is required for all reads; add `--config /path/to/settings.ini` to test another configuration. The output shows D-Bus paths, power in W, and energy in kWh. Verify grid import has positive power and export negative power, and compare the energy counters against the inverter before using the values for control. If needed, change `power_sign` for Modbus; verify the energy counter mapping separately. Stop the test with Ctrl+C. A read failure produces a nonzero exit code. Restart the service after changing settings.

Measure polling performance for the selected protocol:

```sh
python3 /data/dbus-fronius-smartmeter/check_settings.py --check --benchmark
python3 /data/dbus-fronius-smartmeter/check_settings.py --check --benchmark --benchmark-start-ms 2000 --benchmark-samples 20
```

After one warm-up read, the benchmark starts at 1000 ms by default and decreases the target interval by 100 ms per stage, down to 100 ms. Each stage reports the average and maximum read duration, actual start-to-start interval and read rate. A stage is considered stable only if all reads succeed and each completes within the target interval. The test stops at the first unstable stage and reports the shortest stable interval observed; it exits with an error if no stage succeeds. The test does not change settings.

This is a short communication benchmark, not a guarantee of sustained performance or fresh meter values on every read. Compare values and test over a longer period before using a faster interval for control. The benchmark adds network and inverter load and may interfere with the running service or other clients; coordinate testing without compromising a running ESS.

`unit-test/test_meter_reader.py` contains automated tests for the reader and benchmark without requiring an inverter. From the project directory, run them with `python3 -m unittest discover -s unit-test -v`. The live benchmark remains in `check_settings.py`; it uses the host and protocol from `settings.ini` (or the file selected with `--config`).

### Automatic Installation

Run the installer on Venus OS:

```sh
wget -O /tmp/install-fronius.sh https://raw.githubusercontent.com/wurmreem/venus.dbus-fronius-smartmeter/master/install.sh
sh /tmp/install-fronius.sh
```

The installer needs internet access and downloads only the service files, its Python libraries and their SunSpec models, plus Victron's D-Bus helpers. It preserves an existing `settings.ini` and does not start or restart the service. Configure the inverter address and protocol, then run `python3 /data/dbus-fronius-smartmeter/check_settings.py --check` and verify the readings before enabling it.

After verifying the settings and readings, activate the service now and after reboot:

```sh
/data/dbus-fronius-smartmeter/activate.sh
```

The activation script preserves existing commands in `/data/rc.local` and checks for a conflicting service. If the service is already running after an update, restart it with `/data/dbus-fronius-smartmeter/kill_me.sh` once the readings and settings are verified.

### Manual Installation

1. Copy the files to the /data folder on your venus:

   - /data/dbus-fronius-smartmeter/dbus-fronius-smartmeter.py
   - /data/dbus-fronius-smartmeter/meter_reader.py
   - /data/dbus-fronius-smartmeter/check_settings.py
   - /data/dbus-fronius-smartmeter/settings.ini
   - /data/dbus-fronius-smartmeter/kill_me.sh
   - /data/dbus-fronius-smartmeter/activate.sh
   - /data/dbus-fronius-smartmeter/service/run
   - /data/dbus-fronius-smartmeter/lib/ (the complete directory, including models and license files)

2. Set permissions for files:

   `chmod 755 /data/dbus-fronius-smartmeter/service/run`

   `chmod 744 /data/dbus-fronius-smartmeter/kill_me.sh`

   `chmod 755 /data/dbus-fronius-smartmeter/activate.sh`

3. Get two files from the [velib_python](https://github.com/victronenergy/velib_python) and install them on your venus:

   - /data/dbus-fronius-smartmeter/vedbus.py
   - /data/dbus-fronius-smartmeter/ve_utils.py

4. Configure and verify the readings as described above, then run `/data/dbus-fronius-smartmeter/activate.sh`. The daemon-tools should start the service within seconds.

### Debugging

You can check the status of the service with svstat:

`svstat /service/dbus-fronius-smartmeter`

It will show something like this:

`/service/dbus-fronius-smartmeter: up (pid 10078) 325 seconds`

If the number of seconds is always 0 or 1 or any other small number, it means that the service crashes and gets restarted all the time.

When you think that the script crashes, start it directly from the command line:

`python3 /data/dbus-fronius-smartmeter/dbus-fronius-smartmeter.py`

and see if it throws any error messages.

If the script stops with the message

`dbus.exceptions.NameExistsException: Bus name already exists: com.victronenergy.grid"`

it means that the service is still running or another service is using that bus name.

#### Restart the script

If you want to restart the script, for example after changing it, just run the following command:

`/data/dbus-fronius-smartmeter/kill_me.sh`

The daemon-tools will restart the scriptwithin a few seconds.

### Acknowledgements

Thanks to [RalfZim and the original venus.dbus-fronius-smartmeter project](https://github.com/RalfZim/venus.dbus-fronius-smartmeter) for providing the foundation for this service.

### Hardware

Example hardware:

- Fronius Symo - PV Grid Tied Inverter (three phases)
- Fronius Smart Meter 63A-3 - (three phases)
- Victron MultiPlus-II - Battery Inverter (three phases)
- Cerbo GX

