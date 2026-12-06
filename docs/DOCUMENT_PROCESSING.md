# SocialReach AI — Document Processing & Ingestion Pipeline

## 1. Supported Document Formats
SocialReach AI extracts clean text and structural metadata from the following formats:
- **PDF (.pdf)**: Extracted page-by-page using `pypdf`. Includes page-count capping (`MAX_PDF_PAGES = 500`).
- **Word (.docx)**: Paragraph and table extraction using `docx.Document`. Protected by zip-bomb and path-traversal inspection.
- **Excel (.xlsx)**: Sheet and row extraction using `openpyxl`. Protected by zip inspection.
- **CSV (.csv)**: Delimited row-by-row extraction using Python `csv.reader`.
- **Plain Text & Markdown (.txt, .md)**: Direct UTF-8 / multi-encoding decode with null-byte execution checks.

---

## 2. Ingestion Pipeline Stages

```
[Uploaded File]
       │
       ▼
1. Validation & MIME Checks (Extension, File Size, Magic Bytes)
       │
       ▼
2. Archive Security Checks (Zip Bomb, Compression Ratio < 100:1, No Path Traversal)
       │
       ▼
3. Extraction & Normalization (Null Byte Stripping, Unicode Normalization)
       │
       ▼
4. Token-Aware Semantic Chunking (800 Tokens, 120 Overlap)
       │
       ▼
5. Embedding Generation (Batching via text-embedding-3-small)
       │
       ▼
6. Atomic Blue-Green Swap (Database Transaction: Replace Old Chunks with New)
```

---

## 3. Resilience & Blue-Green Re-indexing
During document or item re-indexing:
1. Extraction, chunking, and OpenAI embedding generation execute first.
2. If any network, token, or extraction error occurs, the existing chunks in the database remain completely untouched.
3. Once all vectors are generated, an atomic transaction (`transaction.atomic()`) swaps the old chunks for the new chunks.
4. If the database commit fails, the transaction rolls back, preserving the previous search index.
