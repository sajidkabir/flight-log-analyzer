"""Command line interface for flight-log-analyzer."""

import argparse
import json
import sys

from .analyzer import analyze_file, format_report


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="flight-log-analyzer",
        description="Plain-English health report from a drone flight log CSV "
                    "(PX4 ulog2csv, DJI CSV, Betaflight blackbox CSV, "
                    "or generic CSV).",
    )
    parser.add_argument("log", help="path to the flight log CSV file")
    parser.add_argument("--json", action="store_true",
                        help="output metrics and verdicts as JSON")
    args = parser.parse_args(argv)

    try:
        result = analyze_file(args.log)
    except (OSError, ValueError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(format_report(result, source=args.log))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
