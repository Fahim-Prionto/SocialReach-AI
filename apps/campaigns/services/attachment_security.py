"""
Security validation for campaign media uploads and attachments.
Enforces extension allowlists, MIME type validation, size limits, executable/script
magic-byte blocking, and channel media compatibility.
"""
from __future__ import annotations

import os
from typing import Optional

from django.core.exceptions import ValidationError

ALLOWED_EXTENSIONS = {'.pdf', '.jpg', '.jpeg', '.png', '.mp4', '.doc', '.docx'}
ALLOWED_MIME_BY_EXT = {
    '.pdf': {'application/pdf'},
    '.jpg': {'image/jpeg', 'image/jpg'},
    '.jpeg': {'image/jpeg', 'image/jpg'},
    '.png': {'image/png'},
    '.mp4': {'video/mp4'},
    '.doc': {'application/msword'},
    '.docx': {'application/vnd.openxmlformats-officedocument.wordprocessingml.document'},
}

CHANNEL_ALLOWED_EXTENSIONS = {
    'WHATSAPP': {'.pdf', '.jpg', '.jpeg', '.png', '.mp4', '.doc', '.docx'},
    'FACEBOOK': {'.pdf', '.jpg', '.jpeg', '.png', '.mp4'},
    'INSTAGRAM': {'.jpg', '.jpeg', '.png', '.mp4'},
}

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
CHANNEL_MAX_BYTES = {
    'WHATSAPP': 10 * 1024 * 1024,
    'FACEBOOK': 10 * 1024 * 1024,
    'INSTAGRAM': 8 * 1024 * 1024,
}

BLOCKED_MAGIC_PREFIXES = (
    b'MZ',        # Windows PE executable
    b'\x7fELF',   # Linux ELF executable
    b'#!/',       # Shell / script shebang
    b'<?php',     # PHP script
    b'<script',   # HTML/JS script
    b'<html',     # HTML document
    b'<svg',      # SVG (XSS vector)
)

EXPECTED_MAGIC_PREFIXES = {
    '.pdf': (b'%PDF',),
    '.png': (b'\x89PNG\r\n\x1a\n',),
    '.jpg': (b'\xff\xd8\xff',),
    '.jpeg': (b'\xff\xd8\xff',),
}


def validate_campaign_attachment(uploaded_file, channel_type: Optional[str] = None) -> None:
    """
    Validates an uploaded file against extension, size, MIME type, magic bytes,
    and optional channel compatibility rules. Raises ValidationError on failure.
    """
    if not uploaded_file:
        return

    filename = getattr(uploaded_file, 'name', '') or ''
    ext = os.path.splitext(filename)[1].lower()

    if ext not in ALLOWED_EXTENSIONS:
        raise ValidationError(f"File extension '{ext}' is not allowed for campaign attachments.")

    if channel_type and channel_type in CHANNEL_ALLOWED_EXTENSIONS:
        if ext not in CHANNEL_ALLOWED_EXTENSIONS[channel_type]:
            raise ValidationError(
                f"File type '{ext}' is not supported by {channel_type} campaigns."
            )

    size = getattr(uploaded_file, 'size', 0) or 0
    max_allowed = CHANNEL_MAX_BYTES.get(channel_type or '', MAX_UPLOAD_BYTES)
    if size > max_allowed:
        raise ValidationError(f"File size exceeds maximum limit of {max_allowed // (1024 * 1024)} MB.")

    content_type = (getattr(uploaded_file, 'content_type', '') or '').split(';')[0].strip().lower()
    expected_mimes = ALLOWED_MIME_BY_EXT.get(ext, set())
    if content_type and expected_mimes and content_type not in expected_mimes:
        raise ValidationError(
            f"Declared MIME type '{content_type}' does not match file extension '{ext}'."
        )

    # Read magic bytes safely and reset pointer
    pos = uploaded_file.tell() if hasattr(uploaded_file, 'tell') else 0
    if hasattr(uploaded_file, 'seek'):
        uploaded_file.seek(0)
    header = uploaded_file.read(32)
    if hasattr(uploaded_file, 'seek'):
        uploaded_file.seek(pos)

    header_lower = header.lstrip().lower()
    for bad in BLOCKED_MAGIC_PREFIXES:
        if header.startswith(bad) or header_lower.startswith(bad.lower()):
            raise ValidationError("Executable, HTML, SVG, or script payloads are strictly prohibited.")

    if ext in EXPECTED_MAGIC_PREFIXES:
        valid_prefixes = EXPECTED_MAGIC_PREFIXES[ext]
        if not any(header.startswith(p) for p in valid_prefixes):
            raise ValidationError(
                f"File signature does not match declared '{ext}' format."
            )
