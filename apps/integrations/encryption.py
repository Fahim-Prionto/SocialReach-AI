"""
Symmetric encryption for sensitive credential fields (Fernet / AES-128-CBC + HMAC-SHA256).

Cryptographic Architecture & Specification:
--------------------------------------------
This module implements authenticated symmetric encryption using the Fernet specification
(from the Python `cryptography` library).

Key details of the Fernet construction:
1. Symmetric Cipher: AES-128 in Cipher Block Chaining (CBC) mode with PKCS7 padding.
2. Message Authentication: HMAC with SHA-256 to ensure data integrity and prevent tampering.
3. Secret Key (FIELD_ENCRYPTION_KEY): A 256-bit (32-byte) key, URL-safe base64-encoded.
   - First 128 bits (16 bytes): HMAC-SHA256 signing key.
   - Second 128 bits (16 bytes): AES-128-CBC encryption key.
   Note: While the secret key is 256 bits in length, the underlying cipher is AES-128,
   not AES-256. This distinction is critical for accurate cryptographic documentation.
4. Initialization Vector (IV): 128-bit cryptographically secure pseudorandom value generated
   uniquely per encryption via `os.urandom()`.
5. Timestamp: 64-bit big-endian unsigned integer capturing creation time for freshness/TTL validation.
6. Payload Format: Version (1 byte) || Timestamp (8 bytes) || IV (16 bytes) || Ciphertext || HMAC (32 bytes).

Usage:
------
    from apps.integrations.encryption import encrypt_credential, decrypt_credential

    ciphertext = encrypt_credential("my-secret-token")
    plaintext  = decrypt_credential(ciphertext)

Key Management:
---------------
Generate a key once and store it in your environment:

    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

Set FIELD_ENCRYPTION_KEY=<generated-key> in your .env file.
Never commit a real key to version control.
"""
from __future__ import annotations

import base64

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


def _get_fernet() -> Fernet:
    """Return a Fernet instance built from settings.FIELD_ENCRYPTION_KEY."""
    key = getattr(settings, 'FIELD_ENCRYPTION_KEY', '')
    if not key:
        raise ImproperlyConfigured(
            "FIELD_ENCRYPTION_KEY is not set. "
            "Generate one with: "
            "python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
        )
    # Accept both str and bytes
    if isinstance(key, str):
        key = key.encode()
    return Fernet(key)


def encrypt_credential(plaintext: str) -> str:
    """
    Encrypt *plaintext* and return a URL-safe base-64 encoded ciphertext string.
    Returns an empty string when *plaintext* is empty.
    """
    if not plaintext:
        return ''
    fernet = _get_fernet()
    token: bytes = fernet.encrypt(plaintext.encode('utf-8'))
    return token.decode('utf-8')


def decrypt_credential(ciphertext: str) -> str:
    """
    Decrypt *ciphertext* (produced by :func:`encrypt_credential`) and return
    the original plaintext.  Returns an empty string when *ciphertext* is empty.
    Raises ``ValueError`` on a tampered / invalid token.
    """
    if not ciphertext:
        return ''
    fernet = _get_fernet()
    try:
        plaintext: bytes = fernet.decrypt(ciphertext.encode('utf-8'))
        return plaintext.decode('utf-8')
    except InvalidToken as exc:
        raise ValueError("Could not decrypt credential — token is invalid or tampered.") from exc
