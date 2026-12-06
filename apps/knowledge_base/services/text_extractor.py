"""
Document Text Extractor for SocialReach AI Knowledge Base.
Extracts clean, normalized text and structure from PDF, DOCX, XLSX, CSV, TXT, and Markdown files
with strict validation, zip-bomb defenses, null-byte filtering, and resource caps.
"""
from __future__ import annotations

import csv
import io
import logging
import os
import re
import zipfile
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


class TextExtractionError(Exception):
    """Raised when text extraction or document validation fails."""
    pass


class TextExtractor:
    """Extracts and sanitizes text from supported document types with security hardening."""

    ALLOWED_EXTENSIONS = {'.pdf', '.docx', '.xlsx', '.csv', '.txt', '.md'}
    MAX_FILE_SIZE_BYTES = 25 * 1024 * 1024       # 25 MB file size limit
    MAX_UNCOMPRESSED_ZIP_BYTES = 50 * 1024 * 1024  # 50 MB max expanded size for docx/xlsx
    MAX_ZIP_COMPRESSION_RATIO = 100.0            # Max allowable compression ratio (anti-zip-bomb)
    MAX_PDF_PAGES = 500                          # Max allowable PDF pages
    MAX_CHARACTERS = 5_000_000                   # Max total characters extracted per document

    @classmethod
    def validate_file(cls, file_obj, filename: str) -> str:
        """
        Validates file extension, size, magic bytes signature, and zip archive structure.
        Returns normalized extension (e.g. '.pdf').
        """
        ext = os.path.splitext(filename)[1].lower()
        if ext not in cls.ALLOWED_EXTENSIONS:
            raise TextExtractionError(
                f"Unsupported file extension '{ext}'. Allowed formats: {', '.join(sorted(cls.ALLOWED_EXTENSIONS))}"
            )

        # Check file size
        file_obj.seek(0, os.SEEK_END)
        size = file_obj.tell()
        file_obj.seek(0)

        if size > cls.MAX_FILE_SIZE_BYTES:
            raise TextExtractionError(
                f"File size ({size / (1024 * 1024):.2f} MB) exceeds maximum limit of 25 MB."
            )
        if size == 0:
            raise TextExtractionError("Uploaded file is empty (0 bytes).")

        # Magic bytes check
        header = file_obj.read(1024)
        file_obj.seek(0)

        if ext == '.pdf':
            if not header.startswith(b'%PDF-'):
                raise TextExtractionError("Invalid PDF file: Missing %PDF- header signature.")
        elif ext in ('.docx', '.xlsx'):
            if not header.startswith(b'PK\x03\x04'):
                raise TextExtractionError(f"Invalid {ext.upper()} file: Missing ZIP archive signature.")
            # Zip-bomb protection
            cls._inspect_zip_safety(file_obj, size, ext)
        elif ext in ('.txt', '.csv', '.md'):
            # Binary check: plain text files should not have null bytes in the header
            if b'\x00' in header[:1024]:
                raise TextExtractionError(
                    f"Binary content / null bytes detected in plain text file '{filename}'. Only valid text documents are supported."
                )

        return ext

    validate_file_safety = validate_file

    @classmethod
    def _inspect_zip_safety(cls, file_obj, file_size: int, ext: str) -> None:
        """
        Inspects ZIP-based archives (DOCX, XLSX) to protect against decompression bombs,
        path traversal entries, and corrupted structures.
        """
        try:
            with zipfile.ZipFile(file_obj, 'r') as zf:
                total_uncompressed = 0
                for info in zf.infolist():
                    # Check for path traversal inside zip entry names
                    if info.filename.startswith('/') or '..' in info.filename:
                        raise TextExtractionError(
                            f"Suspicious file path '{info.filename}' detected in {ext.upper()} archive (path traversal attempt)."
                        )
                    total_uncompressed += info.file_size

                if total_uncompressed > cls.MAX_UNCOMPRESSED_ZIP_BYTES:
                    raise TextExtractionError(
                        f"Uncompressed archive size ({total_uncompressed / (1024 * 1024):.1f} MB) "
                        f"exceeds safety threshold of {cls.MAX_UNCOMPRESSED_ZIP_BYTES // (1024 * 1024)} MB (decompression bomb protection)."
                    )

                if file_size > 0:
                    ratio = total_uncompressed / file_size
                    if ratio > cls.MAX_ZIP_COMPRESSION_RATIO:
                        raise TextExtractionError(
                            f"Suspicious compression ratio ({ratio:.1f}:1) detected in {ext.upper()} archive."
                        )
        except zipfile.BadZipFile as exc:
            raise TextExtractionError(f"Corrupted or invalid {ext.upper()} file: {exc}")
        finally:
            file_obj.seek(0)

    @classmethod
    def sanitize_text(cls, text: str) -> str:
        """Removes null bytes, excessive whitespace, and control characters while keeping structure."""
        if not text:
            return ""
        # Remove null bytes and non-printable control characters except \n, \r, \t
        text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', text)
        # Normalize carriage returns
        text = text.replace('\r\n', '\n').replace('\r', '\n')
        # Replace 3 or more consecutive newlines with 2 newlines (preserve paragraphs)
        text = re.sub(r'\n{3,}', '\n\n', text)
        # Replace multiple spaces/tabs within a line with single space
        text = re.sub(r'[ \t]+', ' ', text)
        return text.strip()

    @classmethod
    def extract_from_file(cls, file_path_or_obj, filename: str) -> List[Dict[str, any]]:
        """
        Extracts structured text units from file.
        Returns list of dicts: [{'text': str, 'page': int or None, 'heading': str or None}]
        """
        ext = os.path.splitext(filename)[1].lower()

        # Handle file-like vs path
        is_path = isinstance(file_path_or_obj, str)
        file_obj = open(file_path_or_obj, 'rb') if is_path else file_path_or_obj

        try:
            cls.validate_file(file_obj, filename)

            if ext == '.pdf':
                results = cls._extract_pdf(file_obj)
            elif ext == '.docx':
                results = cls._extract_docx(file_obj)
            elif ext == '.xlsx':
                results = cls._extract_xlsx(file_obj)
            elif ext == '.csv':
                results = cls._extract_csv(file_obj)
            elif ext in ('.txt', '.md'):
                results = cls._extract_txt(file_obj)
            else:
                raise TextExtractionError(f"Extractor not implemented for {ext}")

            # Enforce global character cap
            total_chars = sum(len(u.get('text', '')) for u in results)
            if total_chars > cls.MAX_CHARACTERS:
                raise TextExtractionError(
                    f"Extracted document content ({total_chars} characters) exceeds the maximum limit of {cls.MAX_CHARACTERS:,} characters."
                )

            return results
        finally:
            if is_path:
                file_obj.close()

    @classmethod
    def _extract_pdf(cls, file_obj) -> List[Dict[str, any]]:
        """Extracts text page-by-page using pypdf with page limits."""
        try:
            import pypdf
            reader = pypdf.PdfReader(file_obj)
            total_pages = len(reader.pages)

            if total_pages > cls.MAX_PDF_PAGES:
                raise TextExtractionError(
                    f"PDF page count ({total_pages} pages) exceeds safety limit of {cls.MAX_PDF_PAGES} pages."
                )

            results = []
            for page_idx, page in enumerate(reader.pages, start=1):
                raw = page.extract_text() or ""
                cleaned = cls.sanitize_text(raw)
                if cleaned:
                    results.append({
                        'text': cleaned,
                        'page': page_idx,
                        'heading': f"Page {page_idx}",
                    })
            if not results:
                raise TextExtractionError("No readable text could be extracted from PDF (file may be scanned/image-only).")
            return results
        except Exception as exc:
            if isinstance(exc, TextExtractionError):
                raise
            raise TextExtractionError(f"PDF extraction error: {exc}")

    @classmethod
    def _extract_docx(cls, file_obj) -> List[Dict[str, any]]:
        """Extracts paragraphs and headings using python-docx."""
        try:
            import docx
            doc = docx.Document(file_obj)
            results = []
            current_heading = "Introduction"
            current_paragraphs = []

            for p in doc.paragraphs:
                text = cls.sanitize_text(p.text)
                if not text:
                    continue
                style_name = p.style.name.lower() if p.style else ""
                if 'heading' in style_name:
                    if current_paragraphs:
                        results.append({
                            'text': "\n\n".join(current_paragraphs),
                            'page': None,
                            'heading': current_heading,
                        })
                        current_paragraphs = []
                    current_heading = text
                else:
                    current_paragraphs.append(text)

            if current_paragraphs:
                results.append({
                    'text': "\n\n".join(current_paragraphs),
                    'page': None,
                    'heading': current_heading,
                })

            for table_idx, table in enumerate(doc.tables, start=1):
                table_lines = []
                for row in table.rows:
                    row_cells = [cls.sanitize_text(c.text) for c in row.cells]
                    if any(row_cells):
                        table_lines.append(" | ".join(row_cells))
                if table_lines:
                    results.append({
                        'text': "\n".join(table_lines),
                        'page': None,
                        'heading': f"Table {table_idx}",
                    })

            if not results:
                raise TextExtractionError("No text found in Word document.")
            return results
        except Exception as exc:
            if isinstance(exc, TextExtractionError):
                raise
            raise TextExtractionError(f"Word document extraction error: {exc}")

    @classmethod
    def _extract_xlsx(cls, file_obj) -> List[Dict[str, any]]:
        """Extracts sheets and formatted tabular rows using openpyxl."""
        try:
            import openpyxl
            wb = openpyxl.load_workbook(file_obj, data_only=True)
            results = []

            for sheet_name in wb.sheetnames:
                sheet = wb[sheet_name]
                rows = list(sheet.iter_rows(values_only=True))
                if not rows:
                    continue

                cleaned_rows = []
                headers = None
                for row_idx, r in enumerate(rows):
                    non_empty = [str(cell).strip() if cell is not None else "" for cell in r]
                    if not any(non_empty):
                        continue
                    if headers is None:
                        headers = non_empty
                        cleaned_rows.append(" | ".join(headers))
                    else:
                        row_desc = []
                        for h, val in zip(headers, non_empty):
                            if val:
                                row_desc.append(f"{h}: {val}" if h else val)
                        if row_desc:
                            cleaned_rows.append("; ".join(row_desc))

                if cleaned_rows:
                    results.append({
                        'text': "\n".join(cleaned_rows),
                        'page': None,
                        'heading': f"Sheet: {sheet_name}",
                    })

            if not results:
                raise TextExtractionError("No tabular data found in Excel spreadsheet.")
            return results
        except Exception as exc:
            if isinstance(exc, TextExtractionError):
                raise
            raise TextExtractionError(f"Excel extraction error: {exc}")

    @classmethod
    def _extract_csv(cls, file_obj) -> List[Dict[str, any]]:
        """Extracts CSV records with header association."""
        try:
            content_bytes = file_obj.read()
            text_str = None
            for enc in ('utf-8-sig', 'utf-8', 'latin-1', 'cp1252'):
                try:
                    text_str = content_bytes.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue

            if text_str is None:
                raise TextExtractionError("Failed to decode CSV with supported encodings.")

            reader = csv.reader(io.StringIO(text_str))
            rows = list(reader)
            if not rows:
                raise TextExtractionError("CSV file is empty.")

            headers = [cls.sanitize_text(h) for h in rows[0]]
            results_text = []

            for r in rows[1:]:
                cells = [cls.sanitize_text(c) for c in r]
                if not any(cells):
                    continue
                pair_strings = []
                for h, val in zip(headers, cells):
                    if val:
                        pair_strings.append(f"{h}: {val}" if h else val)
                if pair_strings:
                    results_text.append(", ".join(pair_strings))

            if not results_text:
                raise TextExtractionError("No data rows found in CSV.")

            return [{
                'text': "\n".join(results_text),
                'page': None,
                'heading': "CSV Data",
            }]
        except Exception as exc:
            if isinstance(exc, TextExtractionError):
                raise
            raise TextExtractionError(f"CSV extraction error: {exc}")

    @classmethod
    def _extract_txt(cls, file_obj) -> List[Dict[str, any]]:
        """Extracts text from plain text or markdown files."""
        try:
            content_bytes = file_obj.read()
            text_str = None
            for enc in ('utf-8', 'utf-8-sig', 'latin-1', 'cp1252'):
                try:
                    text_str = content_bytes.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue

            if text_str is None:
                raise TextExtractionError("Failed to decode text file.")

            cleaned = cls.sanitize_text(text_str)
            if not cleaned:
                raise TextExtractionError("Text file contains no readable content.")

            return [{
                'text': cleaned,
                'page': None,
                'heading': "Document Content",
            }]
        except Exception as exc:
            if isinstance(exc, TextExtractionError):
                raise
            raise TextExtractionError(f"Text file extraction error: {exc}")
