import os
from functools import lru_cache
from pathlib import Path

from rag_service import RagService


@lru_cache
def get_rag_service() -> RagService:
    configured = os.environ.get("UIKANA_DATA_DIR")
    data_dir = (
        Path(configured)
        if configured
        else Path.home() / "Library" / "Application Support" / "Uikana"
    )
    return RagService(data_dir)
