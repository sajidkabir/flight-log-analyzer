import json
import os

from flight_log_analyzer.cli import main

SAMPLE = os.path.join(os.path.dirname(__file__), "..", "examples",
                      "sample_flight.csv")


def test_cli_text(capsys):
    assert main([SAMPLE]) == 0
    out = capsys.readouterr().out
    assert "Flight log report" in out
    assert "Health verdicts" in out
    assert "240.0 s" in out


def test_cli_json(capsys):
    assert main([SAMPLE, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["metrics"]["duration_s"] == 240.0
    assert data["verdicts"]


def test_cli_missing_file(capsys):
    assert main(["does-not-exist.csv"]) == 1
    assert "error" in capsys.readouterr().err
