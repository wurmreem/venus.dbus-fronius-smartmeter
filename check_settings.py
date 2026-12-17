#!/usr/bin/env python3
"""Liest und testet die in settings.ini konfigurierte Fronius-Verbindung.

Ohne Argumente die Hilfe anzeigen. Mit --check einmalig lesen, zusaetzlich mit
--repeat wiederholt lesen oder mit --benchmark die gewaehlte REST- oder
Modbus-Verbindung in 100-ms-Schritten messen. Der Benchmark nutzt die
konfigurierte IP und aendert keine Einstellungen.
"""

import argparse
import json
import sys
import time

from meter_reader import CONFIG_PATH, MeterReader, load_settings


def measure_stage(reader, interval_ms, samples):
  interval = interval_ms / 1000.0
  durations = []
  starts = []
  error = None
  for index in range(samples):
    if starts:
      remaining = starts[-1] + interval - time.monotonic()
      if remaining > 0:
        time.sleep(remaining)
    start = time.monotonic()
    starts.append(start)
    try:
      reader.read()
    except Exception as exc:
      error = str(exc)
    durations.append(time.monotonic() - start)
    if error is not None:
      break
  actual_interval = ((starts[-1] - starts[0]) / (len(starts) - 1)) if len(starts) > 1 else None
  return {
    'interval_ms': interval_ms,
    'successful_reads': len(durations) - (1 if error is not None else 0),
    'error': error,
    'average_read_ms': round(sum(durations) * 1000 / len(durations), 2),
    'max_read_ms': round(max(durations) * 1000, 2),
    'actual_interval_ms': round(actual_interval * 1000, 2) if actual_interval is not None else None,
    'actual_reads_per_second': round(1 / actual_interval, 2) if actual_interval else None,
    'stable': error is None and len(durations) == samples and max(durations) <= interval,
  }


def run_benchmark(reader, start_ms, samples):
  reader.read()
  best = None
  for interval_ms in range(start_ms, 0, -100):
    result = measure_stage(reader, interval_ms, samples)
    print(json.dumps(result), flush=True)
    if not result['stable']:
      break
    best = interval_ms
  print(json.dumps({'best_tested_interval_ms': best, 'target_reads_per_second': 1000 / best if best else None}), flush=True)
  return 0 if best is not None else 1


def main():
  parser = argparse.ArgumentParser(description='Read the configured Fronius meter without D-Bus')
  parser.add_argument('--config', default=CONFIG_PATH, help='Path to settings.ini')
  parser.add_argument('--check', action='store_true', help='Check settings and read the configured meter')
  mode = parser.add_mutually_exclusive_group()
  mode.add_argument('--repeat', action='store_true', help='Read repeatedly at the configured interval')
  mode.add_argument('--benchmark', action='store_true', help='Measure polling intervals in 100 ms steps')
  parser.add_argument('--benchmark-start-ms', type=int, default=1000, help='Starting interval in ms (multiple of 100; default: 1000)')
  parser.add_argument('--benchmark-samples', type=int, default=10, help='Reads per interval (minimum 2; default: 10)')
  args = parser.parse_args()
  if not args.check:
    if args.repeat or args.benchmark:
      parser.error('--repeat and --benchmark require --check')
    parser.print_help()
    return 0
  if args.benchmark_start_ms < 100 or args.benchmark_start_ms % 100:
    parser.error('--benchmark-start-ms must be a positive multiple of 100')
  if args.benchmark_samples < 2:
    parser.error('--benchmark-samples must be at least 2')
  reader = None
  try:
    settings = load_settings(args.config)
    reader = MeterReader(settings)
    if args.benchmark:
      return run_benchmark(reader, args.benchmark_start_ms, args.benchmark_samples)
    while True:
      values = reader.read()
      print(json.dumps(values, indent=2, sort_keys=True), flush=True)
      if not args.repeat:
        break
      time.sleep(settings['interval'])
    return 0
  except KeyboardInterrupt:
    return 0
  except Exception as error:
    print('Meter read failed: {}'.format(error), file=sys.stderr)
    return 1
  finally:
    if reader is not None:
      reader.close()


if __name__ == '__main__':
  sys.exit(main())