"""Document deduplication and reprint linking (Phase 2)."""

from indusradar.deduplication.documents import (
    assign_document_hashes,
    dedupe_documents,
    normalize_url,
)

__all__ = ["assign_document_hashes", "dedupe_documents", "normalize_url"]
