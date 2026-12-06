# Media Library & Upload Security (`MediaLibraryService`)

## Allowed Formats & Size Limits
- **Images**: `.jpg`, `.jpeg`, `.png`, `.webp` (`MAX_IMAGE_BYTES = 10 MB`).
- **Videos**: `.mp4`, `.mov` (`MAX_VIDEO_BYTES = 100 MB`).

## Security Controls
1. **Extension & MIME Check**: Rejects any extension outside `{.jpg, .jpeg, .png, .webp, .mp4, .mov}` and rejects mismatched declared MIME types (`.svg`, `.html`, `.xml`, `.js`, `.exe` are strictly blocked).
2. **Magic-Byte Inspection**: Inspects header bytes to reject executable headers (`MZ`, `#!`, `\x7fELF`) and script/markup prefixes (`<svg`, `<?xml`, `<html`, `<script`, `<!doctype`).
3. **Container & Image Decoding**:
   - Images are verified via Pillow `Image.verify()` plus magic signature verification and dimension extraction (`width`, `height`).
   - Videos require valid ISO Base Media (`ftyp`, `moov`, or `wide`) container headers.
4. **Private Tenant-Isolated Serving**:
   - Stored under `content_studio/assets/<business_id>/<uuid><ext>`.
   - Accessed in the UI exclusively through `/business/content-studio/media/<pk>/serve/`, which verifies login, business membership, and `business=request_business`, returning `X-Content-Type-Options: nosniff`.
5. **Safe Deletion**: `delete_unused_asset()` prevents deleting assets referenced by any `SocialPostTarget`, preventing broken scheduled posts.
