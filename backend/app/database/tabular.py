"""Reversible JSON-compatible encoding for supported spreadsheet scalar values.

Store encoded cells in order in ``SpreadsheetRow.cells``. The caller retains
row and column positions; unsupported values fail instead of being stringified.
"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

import numpy as np
import pandas as pd


def encode_cell(value: Any) -> Any:
    """Encode a cell without coercing identifiers or losing numeric precision."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if value is pd.NA:
        return {"type": "pandas_na"}
    if value is pd.NaT:
        return {"type": "pandas_nat"}
    if isinstance(value, pd.Timestamp):
        return {"type": "pandas_timestamp", "value": value.isoformat()}
    if isinstance(value, pd.Timedelta):
        return {"type": "pandas_timedelta", "value": value.isoformat()}
    if isinstance(value, np.datetime64):
        return encode_cell(pd.NaT if np.isnat(value) else pd.Timestamp(value))
    if isinstance(value, np.timedelta64):
        return encode_cell(pd.NaT if np.isnat(value) else pd.Timedelta(value))
    if isinstance(value, np.generic):
        return encode_cell(value.item())
    if isinstance(value, float):
        return {"type": "float", "value": value.hex()}
    if isinstance(value, Decimal):
        return {"type": "decimal", "value": str(value)}
    if isinstance(value, datetime):
        return {"type": "datetime", "value": value.isoformat()}
    if isinstance(value, date):
        return {"type": "date", "value": value.isoformat()}
    if isinstance(value, time):
        return {"type": "time", "value": value.isoformat()}
    if isinstance(value, timedelta):
        return {
            "type": "timedelta",
            "days": value.days,
            "seconds": value.seconds,
            "microseconds": value.microseconds,
        }
    raise TypeError(f"Unsupported spreadsheet cell type: {type(value).__name__}")


def decode_cell(value: Any) -> Any:
    """Decode an encoded cell; reject unknown tags instead of guessing."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if not isinstance(value, dict) or not isinstance(value.get("type"), str):
        raise ValueError("Invalid encoded spreadsheet cell.")
    kind = value["type"]
    if kind == "pandas_na":
        return pd.NA
    if kind == "pandas_nat":
        return pd.NaT
    if kind == "timedelta":
        return timedelta(
            days=value["days"], seconds=value["seconds"],
            microseconds=value["microseconds"],
        )
    if kind == "float":
        return float.fromhex(value["value"])
    if kind == "decimal":
        return Decimal(value["value"])
    if kind == "pandas_timestamp":
        return pd.Timestamp(value["value"])
    if kind == "pandas_timedelta":
        return pd.Timedelta(value["value"])
    if kind == "datetime":
        return datetime.fromisoformat(value["value"])
    if kind == "date":
        return date.fromisoformat(value["value"])
    if kind == "time":
        return time.fromisoformat(value["value"])
    raise ValueError(f"Unknown spreadsheet cell type: {kind}")
