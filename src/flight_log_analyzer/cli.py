"""Command line interface for flight-log-analyzer."""

import argparse
import json
import sys

from .analyzer import (analyze_file, analyze_many, format_report,
                       format_trend_report)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="flight-log-analyzer",
        description="Plain-English health report from a drone flight log CSV "
                    "(PX4 ulog2csv, DJI CSV, Betaflight blackbox CSV, "
                    "or generic CSV). Give several logs, oldest first, "
                    "to trend battery and motor health across flights.",
    )
    parser.add_argument("log", nargs="+",
                        help="path to a flight log CSV file; several "
                             "paths (oldest first) produce a trend report")
    parser.add_argument("--json", action="store_true",
                        help="output metrics and verdicts as JSON")
    args = parser.parse_args(argv)

    try:
        if len(args.log) == 1:
            result = analyze_file(args.log[0])
            text = format_report(result, source=args.log[0])
        else:
            result = analyze_many(args.log)
            text = format_trend_report(result)
    except (OSError, ValueError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
