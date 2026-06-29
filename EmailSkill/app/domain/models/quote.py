from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass
class QuoteExportResult:
    quote_path: Path
    production_order_number: str | None


@dataclass
class CleanupResult:
    cleaned_path: Path
    original_copy_path: Path
    snapshot_path: Path | None = None


@dataclass
class MesExcelPrepareResult:
    prepared_path: Path
    original_copy_path: Path
    changed: bool
