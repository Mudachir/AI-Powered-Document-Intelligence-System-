"""DataFrame-backed results for Excel and CSV processing."""

from dataclasses import dataclass, field

import pandas as pd

from .models import DocumentMetadata, ProcessingError, ProcessingStatus


@dataclass
class TabularResult:
    """Processing result containing original tabular data."""

    document_id: str
    filename: str
    file_type: str
    status: ProcessingStatus
    metadata: DocumentMetadata
    dataframes: dict[str, pd.DataFrame] = field(default_factory=dict)
    processing_time_seconds: float = 0.0
    errors: list[ProcessingError] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def total_rows(self) -> int:
        return sum(len(dataframe) for dataframe in self.dataframes.values())
