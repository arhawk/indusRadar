"""Report discovery and PDF ensure helpers."""

from __future__ import annotations

from pathlib import Path

import pytest

from indusradar.reports.pdf import ReportArtifacts, discover_reports, ensure_pdf, find_soffice


def test_discover_reports(tmp_path: Path) -> None:
    daily = tmp_path / "daily"
    weekly = tmp_path / "weekly"
    daily.mkdir()
    weekly.mkdir()
    (daily / "daily-2026-12-01.md").write_text("# daily\n", encoding="utf-8")
    (daily / "daily-2026-12-01.docx").write_bytes(b"PK")
    (weekly / "weekly-2026-W49.md").write_text("# weekly\n", encoding="utf-8")

    reports = discover_reports(tmp_path)
    assert [r.stem for r in reports] == ["daily-2026-12-01", "weekly-2026-W49"]
    assert reports[0].label == "daily · 2026-12-01"
    assert reports[0].md is not None
    assert reports[0].docx is not None
    assert reports[0].pdf is None
    assert reports[1].docx is None


def test_ensure_pdf_returns_existing(tmp_path: Path) -> None:
    folder = tmp_path / "daily"
    folder.mkdir()
    pdf = folder / "daily-2026-12-01.pdf"
    pdf.write_bytes(b"%PDF-1.4 existing")
    art = ReportArtifacts(
        stem="daily-2026-12-01",
        kind="daily",
        directory=folder,
        md=None,
        docx=None,
        pdf=pdf,
    )
    assert ensure_pdf(art) == pdf


@pytest.mark.skipif(find_soffice() is None, reason="LibreOffice not installed")
def test_ensure_pdf_from_docx(tmp_path: Path) -> None:
    from docx import Document

    folder = tmp_path / "daily"
    folder.mkdir()
    docx = folder / "daily-test.docx"
    doc = Document()
    doc.add_heading("indusRadar test", level=0)
    doc.add_paragraph("PDF conversion smoke test.")
    doc.save(docx)
    art = ReportArtifacts(
        stem="daily-test",
        kind="daily",
        directory=folder,
        md=None,
        docx=docx,
        pdf=None,
    )
    out = ensure_pdf(art)
    assert out.exists()
    assert out.read_bytes()[:4] == b"%PDF"
