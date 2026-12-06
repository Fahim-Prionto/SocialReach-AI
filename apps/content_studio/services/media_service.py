"""
Media Library & Security Validation Service for Content Studio.
Hardened validation:
- Filename sanitization & extension/MIME strict allowlist
- Executable/script/SVG/HTML magic-byte rejection
- Pillow image signature + actual format + decompression-bomb pixel limit + full decode verify
- Structural MP4/MOV ISO BMFF atom box validation + safe subprocess FFprobe inspection when available
  (explicitly reporting infrastructure limitation when FFprobe binary is absent)
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import struct
import subprocess
import tempfile
import warnings
from io import BytesIO
from typing import Iterable, List, Optional, Tuple

from django.conf import settings
from django.core.exceptions import ValidationError
from PIL import Image, UnidentifiedImageError

from apps.content_studio.models import (
    SocialContentCategory,
    SocialMediaAsset,
    SocialMediaFolder,
    SocialPostTarget,
)

logger = logging.getLogger(__name__)

ALLOWED_IMAGE_EXTS = {'.jpg', '.jpeg', '.png', '.webp'}
ALLOWED_VIDEO_EXTS = {'.mp4', '.mov'}
ALLOWED_EXTENSIONS = ALLOWED_IMAGE_EXTS | ALLOWED_VIDEO_EXTS

ALLOWED_MIME_BY_EXT = {
    '.jpg': {'image/jpeg', 'image/jpg'},
    '.jpeg': {'image/jpeg', 'image/jpg'},
    '.png': {'image/png'},
    '.webp': {'image/webp'},
    '.mp4': {'video/mp4'},
    '.mov': {'video/quicktime'},
}

PIL_FORMAT_BY_EXT = {
    '.jpg': {'JPEG'},
    '.jpeg': {'JPEG'},
    '.png': {'PNG'},
    '.webp': {'WEBP'},
}

MAX_IMAGE_BYTES = 10 * 1024 * 1024   # 10 MB
MAX_VIDEO_BYTES = 100 * 1024 * 1024  # 100 MB
MAX_IMAGE_PIXELS = 40_000_000        # 40 MP decompression bomb upper bound
MAX_VIDEO_DURATION_SECONDS = 900.0   # 15 minutes

BLOCKED_MAGIC_PREFIXES = (
    b'MZ',        # Windows PE / EXE
    b'\x7fELF',   # Linux ELF binary
    b'#!/',       # Script shebang
    b'<?php',     # PHP script
    b'<script',   # Inline JS
    b'<html',     # HTML document
    b'<!doctype', # HTML doctype
    b'<svg',      # SVG XML (XSS risk)
    b'<?xml',     # XML/SVG payload
)


def sanitize_filename(raw_name: str) -> str:
    base = os.path.basename((raw_name or 'upload').replace('\\', '/'))
    base = re.sub(r'[\x00-\x1f\x7f<>:"/|?*]', '_', base).strip('. ')
    return (base or 'upload')[:255]


class MediaLibraryService:
    """Handles secure media ingestion, inspection, organization, and platform compatibility."""

    @staticmethod
    def _validate_iso_bmff_structure(raw_bytes: bytes) -> None:
        """
        Walks top-level ISO BMFF / QuickTime container boxes (`ftyp`, `moov`, `mdat`, `free`, `wide`, `skip`)
        ensuring structural integrity beyond just checking the first 32 header bytes.
        """
        n = len(raw_bytes)
        if n < 12:
            raise ValidationError("Video file is too small to be a valid MP4/MOV container.")

        offset = 0
        seen_ftyp = False
        box_count = 0
        while offset < n:
            if offset + 8 > n:
                raise ValidationError("Corrupt MP4/MOV container: truncated atom header.")
            box_size, box_type = struct.unpack('>I4s', raw_bytes[offset:offset + 8])
            if not all(32 <= b <= 126 for b in box_type):
                raise ValidationError("Corrupt MP4/MOV container: invalid FourCC atom signature.")

            if box_size == 1:
                if offset + 16 > n:
                    raise ValidationError("Corrupt MP4/MOV container: truncated 64-bit box header.")
                box_size = struct.unpack('>Q', raw_bytes[offset + 8:offset + 16])[0]
            elif box_size == 0:
                box_size = n - offset

            if box_size < 8 or offset + box_size > n:
                raise ValidationError("Corrupt MP4/MOV container: invalid atom box boundaries.")

            if box_type == b'ftyp':
                seen_ftyp = True
            box_count += 1
            offset += box_size

        if not seen_ftyp or box_count == 0:
            raise ValidationError("Uploaded video does not contain a valid ISO BMFF ftyp container header.")

    @staticmethod
    def inspect_video_ffprobe(raw_bytes: bytes, ext: str) -> dict:
        """
        Runs FFprobe safely (shell=False, strict timeout) when installed on the host.
        When FFprobe is absent, explicitly returns ffprobe_status='INFRASTRUCTURE_UNAVAILABLE'
        unless CONTENT_STUDIO_REQUIRE_FFPROBE=True (in which case upload raises ValidationError).
        """
        ffprobe_bin = shutil.which('ffprobe')
        if not ffprobe_bin:
            if getattr(settings, 'CONTENT_STUDIO_REQUIRE_FFPROBE', False):
                raise ValidationError(
                    "Video codec verification failed: FFprobe binary is required in strict mode."
                )
            return {'ffprobe_status': 'INFRASTRUCTURE_UNAVAILABLE'}

        tmp_path = ''
        try:
            with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tf:
                tf.write(raw_bytes)
                tmp_path = tf.name

            proc = subprocess.run(
                [
                    ffprobe_bin,
                    '-v', 'error',
                    '-print_format', 'json',
                    '-show_format',
                    '-show_streams',
                    tmp_path,
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode != 0:
                raise ValidationError(f"Corrupt or unreadable video container (ffprobe exit {proc.returncode}).")

            info = json.loads(proc.stdout or '{}')
            streams = info.get('streams') or []
            video_streams = [s for s in streams if s.get('codec_type') == 'video']
            if not video_streams:
                raise ValidationError("Uploaded file contains no valid video stream.")

            v = video_streams[0]
            fmt = info.get('format') or {}
            duration = None
            if fmt.get('duration') is not None:
                try:
                    duration = float(fmt['duration'])
                except (TypeError, ValueError):
                    duration = None
            if duration is not None and duration > MAX_VIDEO_DURATION_SECONDS:
                raise ValidationError(f"Video exceeds maximum allowed duration ({int(MAX_VIDEO_DURATION_SECONDS)}s).")

            return {
                'ffprobe_status': 'VERIFIED',
                'video_codec': v.get('codec_name', ''),
                'container_format': fmt.get('format_name', ''),
                'width': int(v['width']) if v.get('width') else None,
                'height': int(v['height']) if v.get('height') else None,
                'duration_seconds': duration,
            }
        except subprocess.TimeoutExpired as exc:
            raise ValidationError("Video inspection timed out.") from exc
        except ValidationError:
            raise
        except Exception as exc:
            raise ValidationError(f"Video stream inspection failed: {exc}") from exc
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    @classmethod
    def validate_upload(cls, uploaded_file) -> dict:
        """
        Validates an uploaded media file cleanly before persisting.
        Returns extracted metadata dict: {media_type, ext, mime_type, width, height, file_size, ...}.
        Raises ValidationError if unsafe or invalid.
        """
        if not uploaded_file:
            raise ValidationError("No media file provided.")

        filename = sanitize_filename(getattr(uploaded_file, 'name', '') or '')
        ext = os.path.splitext(filename)[1].lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise ValidationError(
                f"File extension '{ext}' is not supported. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}."
            )

        is_video = ext in ALLOWED_VIDEO_EXTS
        media_type = SocialMediaAsset.MediaType.VIDEO if is_video else SocialMediaAsset.MediaType.IMAGE
        size = int(getattr(uploaded_file, 'size', 0) or 0)
        max_bytes = MAX_VIDEO_BYTES if is_video else MAX_IMAGE_BYTES
        if size <= 0:
            raise ValidationError("Uploaded file is empty.")
        if size > max_bytes:
            raise ValidationError(
                f"File exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB)."
            )

        declared_mime = (getattr(uploaded_file, 'content_type', '') or '').split(';')[0].strip().lower()
        expected_mimes = ALLOWED_MIME_BY_EXT.get(ext, set())
        if declared_mime and expected_mimes and declared_mime not in expected_mimes:
            raise ValidationError(
                f"MIME type '{declared_mime}' does not match extension '{ext}'."
            )

        pos = uploaded_file.tell() if hasattr(uploaded_file, 'tell') else 0
        if hasattr(uploaded_file, 'seek'):
            uploaded_file.seek(0)
        raw_bytes = uploaded_file.read()
        if hasattr(uploaded_file, 'seek'):
            uploaded_file.seek(pos)

        header = raw_bytes[:64]
        header_l = header.lstrip().lower()
        for bad in BLOCKED_MAGIC_PREFIXES:
            if header.startswith(bad) or header_l.startswith(bad.lower()):
                raise ValidationError("Executable, HTML, XML, SVG, or script uploads are strictly forbidden.")

        width, height, duration_seconds = None, None, None
        extra_meta = {}

        if not is_video:
            if ext == '.png' and not header.startswith(b'\x89PNG\r\n\x1a\n'):
                raise ValidationError("Invalid PNG file signature.")
            if ext in ('.jpg', '.jpeg') and not header.startswith(b'\xff\xd8\xff'):
                raise ValidationError("Invalid JPEG file signature.")
            if ext == '.webp' and not (header.startswith(b'RIFF') and b'WEBP' in header[:16]):
                raise ValidationError("Invalid WEBP file signature.")

            old_max_pixels = Image.MAX_IMAGE_PIXELS
            try:
                Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
                with warnings.catch_warnings():
                    warnings.simplefilter('error', Image.DecompressionBombWarning)
                    with Image.open(BytesIO(raw_bytes)) as img:
                        img_format = (img.format or '').upper()
                        allowed_pil = PIL_FORMAT_BY_EXT.get(ext, set())
                        if allowed_pil and img_format not in allowed_pil:
                            raise ValidationError(
                                f"Actual decoded image format '{img_format}' does not match extension '{ext}'."
                            )
                        img.verify()
                    with Image.open(BytesIO(raw_bytes)) as img2:
                        width, height = img2.size
                        if width <= 0 or height <= 0 or (width * height) > MAX_IMAGE_PIXELS:
                            raise ValidationError("Image dimensions exceed safety limits.")
                        img2.load()
                        # Check malformed EXIF metadata doesn't raise corruption errors silently
                        try:
                            _ = img2.getexif()
                        except Exception as exc:
                            raise ValidationError(f"Malformed image metadata: {exc}") from exc
            except ValidationError:
                raise
            except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
                raise ValidationError("Image rejected due to decompression-bomb pixel limit.") from exc
            except (UnidentifiedImageError, Exception) as exc:
                raise ValidationError(f"Uploaded file is not a valid image: {exc}") from exc
            finally:
                Image.MAX_IMAGE_PIXELS = old_max_pixels
        else:
            cls._validate_iso_bmff_structure(raw_bytes)
            ff_meta = cls.inspect_video_ffprobe(raw_bytes, ext)
            extra_meta.update(ff_meta)
            width = ff_meta.get('width')
            height = ff_meta.get('height')
            duration_seconds = ff_meta.get('duration_seconds')

        resolved_mime = declared_mime or sorted(expected_mimes)[0]
        return {
            'sanitized_filename': filename,
            'media_type': media_type,
            'ext': ext,
            'mime_type': resolved_mime,
            'width': width,
            'height': height,
            'duration_seconds': duration_seconds,
            'file_size': size,
            **extra_meta,
        }

    @classmethod
    def upload_asset(
        cls,
        business,
        uploaded_file,
        user=None,
        title: str = '',
        description: str = '',
        alt_text: str = '',
        tags: Optional[List[str]] = None,
        folder: Optional[SocialMediaFolder] = None,
        category: Optional[SocialContentCategory] = None,
    ) -> SocialMediaAsset:
        meta = cls.validate_upload(uploaded_file)
        if folder and folder.business_id != business.id:
            raise ValidationError("Selected folder does not belong to this business.")
        if category and category.business_id != business.id:
            raise ValidationError("Selected category does not belong to this business.")

        orig_name = meta['sanitized_filename']
        return SocialMediaAsset.objects.create(
            business=business,
            folder=folder,
            category=category,
            uploaded_by=user,
            title=(title or orig_name)[:255],
            original_filename=orig_name[:255],
            stored_file=uploaded_file,
            media_type=meta['media_type'],
            mime_type=meta['mime_type'],
            file_size=meta['file_size'],
            width=meta['width'],
            height=meta['height'],
            duration_seconds=meta['duration_seconds'],
            alt_text=alt_text[:500],
            description=description,
            tags=tags or [],
        )

    @classmethod
    def validate_assets_for_platform(
        cls,
        platform: str,
        media_format: str,
        assets: Iterable[SocialMediaAsset],
    ) -> Tuple[bool, str]:
        asset_list = list(assets)

        if platform == SocialPostTarget.Platform.INSTAGRAM:
            if media_format in (SocialPostTarget.MediaFormat.TEXT, SocialPostTarget.MediaFormat.LINK):
                return False, "Instagram Professional accounts require an image, carousel, video, or reel."
            if not asset_list:
                return False, "Instagram posts require at least one media asset."
            if media_format == SocialPostTarget.MediaFormat.IMAGE and len(asset_list) != 1:
                return False, "Single Image Instagram post must contain exactly 1 image."
            if media_format == SocialPostTarget.MediaFormat.IMAGE and asset_list[0].media_type != SocialMediaAsset.MediaType.IMAGE:
                return False, "Selected asset must be an image for an Instagram Image post."
            if media_format in (SocialPostTarget.MediaFormat.VIDEO, SocialPostTarget.MediaFormat.REEL):
                if len(asset_list) != 1 or asset_list[0].media_type != SocialMediaAsset.MediaType.VIDEO:
                    return False, "Instagram Reel/Video requires exactly 1 video asset."
            if media_format == SocialPostTarget.MediaFormat.CAROUSEL and not (2 <= len(asset_list) <= 10):
                return False, "Instagram Carousel posts must contain between 2 and 10 media assets."

            for a in asset_list:
                ext = os.path.splitext(a.original_filename or '')[1].lower()
                if a.media_type == SocialMediaAsset.MediaType.IMAGE and ext == '.webp':
                    return False, "Instagram Publishing API requires JPEG or PNG images; WEBP is not supported on Instagram."
                if a.media_type == SocialMediaAsset.MediaType.IMAGE and a.file_size > 8 * 1024 * 1024:
                    return False, f"Image '{a.original_filename}' exceeds Instagram's 8 MB image limit."

        elif platform == SocialPostTarget.Platform.FACEBOOK:
            if media_format == SocialPostTarget.MediaFormat.VIDEO:
                if len(asset_list) != 1 or asset_list[0].media_type != SocialMediaAsset.MediaType.VIDEO:
                    return False, "Facebook Video post requires exactly 1 video asset."
            elif media_format in (SocialPostTarget.MediaFormat.IMAGE, SocialPostTarget.MediaFormat.CAROUSEL):
                if not asset_list:
                    return False, "Attach at least one image for a Facebook Image/Multi-Image post."
                for a in asset_list:
                    if a.media_type != SocialMediaAsset.MediaType.IMAGE:
                        return False, "Facebook Multi-Image posts only accept image assets."
                if len(asset_list) > 10:
                    return False, "Facebook multi-image posts support up to 10 images."

        return True, ""

    @classmethod
    def delete_unused_asset(cls, asset: SocialMediaAsset) -> None:
        in_use = asset.post_targets.exclude(
            status=SocialPostTarget.TargetStatus.CANCELLED
        ).exists()
        if in_use:
            raise ValidationError("Cannot delete media asset currently attached to posts.")
        if asset.stored_file:
            asset.stored_file.delete(save=False)
        asset.delete()
