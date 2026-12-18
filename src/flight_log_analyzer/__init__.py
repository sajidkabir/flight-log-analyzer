"""flight-log-analyzer: plain-English health reports from drone flight log CSVs."""

from .analyzer import analyze, analyze_file, detect_columns, parse_csv

__version__ = "0.1.0"
__all__ = ["analyze", "analyze_file", "detect_columns", "parse_csv", "__version__"]
