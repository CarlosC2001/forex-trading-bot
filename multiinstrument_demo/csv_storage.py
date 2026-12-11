"""CSV schema migration that preserves legacy rows and unknown extra fields."""
import csv
import json
import os
import shutil


SIGNAL_COLUMNS = [
    "fecha", "hora", "activo", "senal", "entrada", "sl", "tp",
    "confianza", "adx", "rsi", "score", "ema20", "ema50", "macd",
    "macd_signal", "atr", "distancia_ema20", "spread", "estado",
    "legacy_extra",
]

TRADE_COLUMNS = [
    "fecha_apertura", "fecha_cierre", "activo", "senal", "ticket", "entrada",
    "sl_inicial", "tp_inicial", "sl_final", "tp_final", "precio_cierre", "resultado",
    "motivo_cierre", "beneficio", "riesgo_1R", "R_obtenido", "max_profit",
    "max_profit_R", "max_price", "min_price", "confianza", "adx", "rsi", "score",
    "legacy_extra",
]


def _looks_like_header(row):
    if not row:
        return False
    first = row[0].strip().lower()
    return first in {"fecha", "fecha_utc", "fecha_apertura"}


def _normalize_row(row, columns, source_header=None):
    base_width = len(columns) - 1
    normalized = [""] * len(columns)
    extras = []
    if source_header is not None:
        for index, value in enumerate(row):
            name = source_header[index] if index < len(source_header) else ""
            if name in columns[:base_width]:
                normalized[columns.index(name)] = value
            elif name == "legacy_extra":
                normalized[-1] = value
            elif value:
                extras.append({"column": name or f"column_{index + 1}", "value": value})
    else:
        for index, value in enumerate(row[:base_width]):
            normalized[index] = value
        extras = row[base_width:]
    if extras:
        previous = normalized[-1]
        extra_value = json.dumps(extras, ensure_ascii=False)
        normalized[-1] = f"{previous}; {extra_value}" if previous else extra_value
    return normalized


def ensure_csv_schema(path, columns):
    """Create or normalize a CSV, keeping every non-empty value in its row.

    If a legacy file needs migration, the original bytes are saved once to
    ``<name>.pre_migration.bak`` before an atomic replacement.
    """
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        with open(path, "w", newline="", encoding="utf-8") as file:
            csv.writer(file).writerow(columns)
        return

    with open(path, "r", newline="", encoding="utf-8-sig") as file:
        rows = list(csv.reader(file))
    first = rows[0] if rows else []
    has_header = _looks_like_header(first)
    source_header = first if has_header else None
    data_rows = rows[1:] if has_header else rows

    already_normalized = (
        source_header == columns
        and all(len(row) == len(columns) for row in data_rows)
    )
    if already_normalized:
        return

    backup_path = f"{path}.pre_migration.bak"
    if not os.path.exists(backup_path):
        shutil.copy2(path, backup_path)

    temporary = f"{path}.tmp"
    with open(temporary, "w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(columns)
        for row in data_rows:
            writer.writerow(_normalize_row(row, columns, source_header))
        file.flush()
        os.fsync(file.fileno())
    os.replace(temporary, path)
