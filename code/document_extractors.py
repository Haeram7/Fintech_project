"""PDF / HWP / HWPX 원문 추출 + 이중 파싱 검증."""

from __future__ import annotations

import difflib
import io
import re
import subprocess
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import pdfplumber


@dataclass
class ExtractionResult:
    text: str
    file_type: str
    verified: bool
    verify_note: str


def sanitize_text(text: str) -> str:
    text = text.replace("\x00", "")
    text = "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32)
    return clean_extracted_text(text)


def clean_extracted_text(text: str) -> str:
    """HWP 파싱 잔여물(<표> 등)을 제거하고 공백을 정리한다."""
    text = re.sub(r"<표>\s*", "", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def normalize_for_compare(text: str) -> str:
    text = sanitize_text(text).lower()
    text = re.sub(r"\s+", " ", text).strip()
    return text


def text_similarity(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def verify_double_run(
    extract_once: Callable[[], str],
    *,
    min_similarity: float = 1.0,
) -> tuple[str, bool, str]:
    first = sanitize_text(extract_once())
    second = sanitize_text(extract_once())
    norm_first = normalize_for_compare(first)
    norm_second = normalize_for_compare(second)
    ratio = text_similarity(norm_first, norm_second)
    if ratio >= min_similarity:
        return first, True, f"double_run ratio={ratio:.4f}"
    return first, False, f"double_run mismatch ratio={ratio:.4f}"


def verify_cross_method(
    methods: list[tuple[str, Callable[[], str]]],
    *,
    min_similarity: float = 0.92,
) -> tuple[str, bool, str]:
    outputs: list[tuple[str, str, str]] = []
    for name, fn in methods:
        text = sanitize_text(fn())
        outputs.append((name, text, normalize_for_compare(text)))

    non_empty = [(name, text, norm) for name, text, norm in outputs if norm]
    if not non_empty:
        return "", False, "all methods empty"

    if len(non_empty) == 1:
        name, text, _ = non_empty[0]
        return text, True, f"single_nonempty method={name}"

    base_name, base_text, base_norm = max(non_empty, key=lambda item: len(item[2]))
    ratios: list[str] = []
    for name, _, norm in non_empty:
        ratios.append(f"{name}={text_similarity(base_norm, norm):.3f}")

    min_ratio = min(
        text_similarity(base_norm, norm)
        for _, _, norm in non_empty
    )
    note = "cross_method " + ", ".join(ratios)
    if min_ratio >= min_similarity:
        return base_text, True, note
    return base_text, False, f"{note} (min={min_ratio:.3f})"


def detect_file_type(content: bytes, file_name: str | None) -> str:
    if not content:
        return "empty"
    if content[:4] == b"%PDF":
        return "pdf"
    if content[:4] == b"PK\x03\x04":
        return "hwpx"
    if content[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return "hwp"
    name = (file_name or "").lower()
    if name.endswith(".pdf") or name.endswith(".pdf+"):
        return "pdf"
    if name.endswith(".hwpx"):
        return "hwpx"
    if name.endswith(".hwp"):
        return "hwp"
    if any(name.endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".gif")):
        return "image"
    return "other"


def _extract_pdf_pdfplumber(content: bytes) -> str:
    chunks: list[str] = []
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        for page in pdf.pages:
            text = (page.extract_text() or "").strip()
            if text:
                chunks.append(text)
    return "\n\n".join(chunks).strip()


def _extract_pdf_pypdf(content: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(content))
    chunks: list[str] = []
    for page in reader.pages:
        text = (page.extract_text() or "").strip()
        if text:
            chunks.append(text)
    return "\n\n".join(chunks).strip()


def extract_pdf(content: bytes) -> ExtractionResult:
    def run_pdfplumber() -> str:
        return _extract_pdf_pdfplumber(content)

    text, verified, note = verify_double_run(run_pdfplumber, min_similarity=1.0)
    if not text:
        text = sanitize_text(_extract_pdf_pypdf(content))
        if text:
            return ExtractionResult(text=text, file_type="pdf", verified=False, verify_note="pdfplumber empty; used pypdf")
        return ExtractionResult(text="", file_type="pdf", verified=False, verify_note="pdf empty")

    cross_text, cross_ok, cross_note = verify_cross_method(
        [
            ("pdfplumber", lambda: _extract_pdf_pdfplumber(content)),
            ("pypdf", lambda: _extract_pdf_pypdf(content)),
        ],
        min_similarity=0.90,
    )
    final_text = text if len(normalize_for_compare(text)) >= len(normalize_for_compare(cross_text)) else cross_text
    return ExtractionResult(
        text=final_text,
        file_type="pdf",
        verified=verified and cross_ok,
        verify_note=f"{note}; {cross_note}",
    )


def _hwpx_regex_extract(content: bytes) -> str:
    chunks: list[str] = []
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        section_names = sorted(
            name for name in archive.namelist()
            if name.startswith("Contents/section") and name.endswith(".xml")
        )
        for name in section_names:
            xml_text = archive.read(name).decode("utf-8", errors="ignore")
            plain = re.sub(r"<[^>]+>", " ", xml_text)
            plain = re.sub(r"\s+", " ", plain).strip()
            if plain:
                chunks.append(plain)
    return "\n\n".join(chunks).strip()


def _hwpx_et_extract(content: bytes) -> str:
    chunks: list[str] = []
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        section_names = sorted(
            name for name in archive.namelist()
            if name.startswith("Contents/section") and name.endswith(".xml")
        )
        for name in section_names:
            root = ET.fromstring(archive.read(name))
            texts: list[str] = []
            for elem in root.iter():
                if elem.text and elem.text.strip():
                    texts.append(elem.text.strip())
                if elem.tail and elem.tail.strip():
                    texts.append(elem.tail.strip())
            plain = re.sub(r"\s+", " ", " ".join(texts)).strip()
            if plain:
                chunks.append(plain)
    return "\n\n".join(chunks).strip()


def extract_hwpx(content: bytes) -> ExtractionResult:
    _, verified, note = verify_double_run(lambda: _hwpx_regex_extract(content), min_similarity=1.0)
    text, cross_ok, cross_note = verify_cross_method(
        [
            ("regex", lambda: _hwpx_regex_extract(content)),
            ("elementtree", lambda: _hwpx_et_extract(content)),
        ],
        min_similarity=0.92,
    )
    return ExtractionResult(
        text=text,
        file_type="hwpx",
        verified=verified and cross_ok and bool(text),
        verify_note=f"{note}; {cross_note}",
    )


def _extract_hwp_hwp5txt(content: bytes) -> str:
    with tempfile.NamedTemporaryFile(suffix=".hwp", delete=False) as tmp:
        tmp.write(content)
        tmp_path = Path(tmp.name)
    try:
        proc = subprocess.run(
            ["hwp5txt", str(tmp_path)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or "hwp5txt failed")
        return proc.stdout.strip()
    finally:
        tmp_path.unlink(missing_ok=True)


def extract_hwp(content: bytes) -> ExtractionResult:
    text, verified, note = verify_double_run(lambda: _extract_hwp_hwp5txt(content), min_similarity=1.0)
    return ExtractionResult(
        text=text,
        file_type="hwp",
        verified=verified and bool(text),
        verify_note=note,
    )


def extract_document(content: bytes, file_name: str | None) -> ExtractionResult:
    file_type = detect_file_type(content, file_name)
    if file_type == "pdf":
        return extract_pdf(content)
    if file_type == "hwpx":
        return extract_hwpx(content)
    if file_type == "hwp":
        return extract_hwp(content)
    if file_type == "image":
        return ExtractionResult(text="", file_type="image", verified=False, verify_note="image skipped")
    if file_type == "empty":
        return ExtractionResult(text="", file_type="empty", verified=False, verify_note="empty download")
    return ExtractionResult(text="", file_type="other", verified=False, verify_note="unsupported format")
