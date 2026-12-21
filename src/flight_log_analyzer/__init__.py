"""flight-log-analyzer: plain-English health reports from drone flight log CSVs."""

from .analyzer import (analyze, analyze_file, analyze_many, detect_columns,
                       parse_csv)

__version__ = "0.2.0"
__all__ = ["analyze", "analyze_file", "analyze_many", "detect_columns",
           "parse_csv", "__version__"]
