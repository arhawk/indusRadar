"""Ensure a report PDF exists next to MD/DOCX via local LibreOffice."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path


class PdfError(RuntimeError):
    """Raised when a PDF cannot be produced."""


@dataclass(frozen=True)
class ReportArtifacts:
    """Paths for one report stem (e.g. daily-2026-12-01)."""

    stem: str
    kind: str  # daily | weekly
    directory: Path
    md: Path | None
    docx: Path | None
    pdf: Path | None

    @property
    def label(self) -> str:
        return f"{self.kind} · {self.stem.removeprefix(self.kind + '-')}"

    @property
    def pdf_path(self) -> Path:
        return self.directory / f"{self.stem}.pdf"


def find_soffice() -> Path | None:
    """Locate LibreOffice soffice binary (Homebrew or macOS app bundle)."""
    which = shutil.which("soffice") or shutil.which("libreoffice")
    if which:
        return Path(which)
    mac = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")
    if mac.exists():
        return mac
    return None


def discover_reports(output_root: Path) -> list[ReportArtifacts]:
    """List daily + weekly reports under output/{daily,weekly}/."""
    found: list[ReportArtifacts] = []
    for kind in ("daily", "weekly"):
        folder = output_root / kind
        if not folder.is_dir():
            continue
        stems: set[str] = set()
        for path in folder.iterdir():
            if path.suffix.lower() in {".md", ".docx", ".pdf"} and path.is_file():
                stems.add(path.stem)
        for stem in sorted(stems, reverse=True):
            md = folder / f"{stem}.md"
            docx = folder / f"{stem}.docx"
            pdf = folder / f"{stem}.pdf"
            found.append(
                ReportArtifacts(
                    stem=stem,
                    kind=kind,
                    directory=folder,
                    md=md if md.exists() else None,
                    docx=docx if docx.exists() else None,
                    pdf=pdf if pdf.exists() else None,
                )
            )
    return found


def ensure_pdf(artifacts: ReportArtifacts, *, soffice: Path | None = None) -> Path:
    """
    Return path to PDF for this report, generating it if missing.

    Preference: existing PDF → DOCX via LibreOffice → MD→DOCX (pandoc) then LibreOffice.
    """
    target = artifacts.pdf_path
    if target.exists() and target.stat().st_size > 0:
        return target

    binary = soffice or find_soffice()
    if binary is None:
        raise PdfError(
            "LibreOffice (soffice) not found. Install LibreOffice or put soffice on PATH."
        )

    source = artifacts.docx
    tmp_dir: Path | None = None
    if source is None or not source.exists():
        if artifacts.md is None or not artifacts.md.exists():
            raise PdfError(f"No DOCX or MD for {artifacts.stem}")
        source, tmp_dir = _md_to_docx(artifacts.md)

    try:
        _soffice_to_pdf(binary, source, target.parent)
    finally:
        if tmp_dir is not None:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    if not target.exists():
        raise PdfError(f"LibreOffice did not produce {target.name}")
    return target


def _soffice_to_pdf(binary: Path, source: Path, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(binary),
        "--headless",
        "--norestore",
        "--convert-to",
        "pdf",
        "--outdir",
        str(out_dir),
        str(source.resolve()),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise PdfError(f"LibreOffice timed out converting {source.name}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[:400]
        raise PdfError(f"LibreOffice failed ({proc.returncode}): {detail}")


def _md_to_docx(md_path: Path) -> tuple[Path, Path]:
    """Convert Markdown to a temp DOCX. Returns (docx_path, tmp_dir_to_cleanup)."""
    pandoc = shutil.which("pandoc")
    tmp_dir = Path(tempfile.mkdtemp(prefix="indusradar-pdf-"))
    tmp = tmp_dir / f"{md_path.stem}.docx"
    if pandoc:
        proc = subprocess.run(
            [pandoc, str(md_path), "-o", str(tmp)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if proc.returncode == 0 and tmp.exists():
            return tmp, tmp_dir

    # Fallback: plain paragraphs via python-docx (loses most Markdown structure).
    from docx import Document

    doc = Document()
    for line in md_path.read_text(encoding="utf-8").splitlines():
        if line.startswith("# "):
            doc.add_heading(line[2:].strip(), level=0)
        elif line.startswith("## "):
            doc.add_heading(line[3:].strip(), level=1)
        elif line.startswith("### "):
            doc.add_heading(line[4:].strip(), level=2)
        else:
            doc.add_paragraph(line)
    doc.save(tmp)
    return tmp, tmp_dir
