"""Organization logo upload: validate once, store the bytes, never fetch.

Security report findings F4/F16: the invoice PDF used to fetch a
tenant-set logo URL on every render, so a slow or hostile host (or an
SVG/pixel bomb it served) could hold a sync gunicorn worker. The logo is
now uploaded here, checked and re-encoded once, and stored in
organization_logos; app.invoices.pdf embeds the stored bytes as a data:
URI and its URL fetcher refuses every other URL.

What an upload must pass, in order (cheapest first). Steps 1-3 run in
this process and are linear in the file size; nothing here decodes pixels.
1. Size: at most ORG_LOGO_MAX_BYTES (default 1 MiB) of file data. The
   route also refuses an oversized request body (Content-Length) before
   parsing it.
2. Magic bytes: PNG (89 50 4E 47 0D 0A 1A 0A) or JPEG (FF D8 FF) only.
   SVG, GIF, WebP and everything else are refused - SVG in particular
   could reference URLs or expand <use> chains inside WeasyPrint.
3. JPEG marker check (`check_jpeg_structure`), before any decoding:
   - At every marker position only these markers are accepted: SOF0/SOF1
     (C0, C1), DHT (C4), DQT (DB), DRI (DD), SOS (DA), APP0-15 (E0-EF),
     COM (FE) and EOI (D9). Anything else - 00, TEM (01), a second SOI
     (D8), JPG/DHP/EXP (C8, DE, DF), DNL (DC), reserved F0-FD, every
     other SOF and DAC - is LOGO_INVALID or LOGO_UNSUPPORTED_JPEG.
     Fill bytes (FF FF ...) and RST0-7 are only accepted inside or right
     after entropy-coded data, as libjpeg allows. The whitelist matters:
     libjpeg and Pillow step over bytes this walker would otherwise skip
     as a "segment" (an `FF 00` with a length was a measured bypass that
     hid a progressive frame), so with it both always see the same
     segments as this check.
   - Exactly one frame, SOF0/SOF1 only (no progressive, arithmetic,
     lossless or hierarchical frames), and at most MAX_JPEG_SCANS (4)
     scans - a sequential JPEG needs at most one scan per component.
     libjpeg decodes every scan, so a ~300 KB progressive file repeating
     a small scan 20,000 times took ~80 s to decode.
4. Everything that touches pixels runs in a separate, time-limited
   process (app/organizations/logo_process_child.py via
   app.child_process.run_isolated_child, killed after
   ORG_LOGO_PROCESS_TIMEOUT_SECONDS, default 10 -> 422
   LOGO_PROCESSING_TIMEOUT; on Linux also limited to
   ORG_LOGO_PROCESS_MEMORY_MB of address space):
   - header-only dimension check before decoding: each side
     1..ORG_LOGO_MAX_SIDE (4096) and at most ORG_LOGO_MAX_PIXELS
     (4,000,000) pixels; Pillow's decompression-bomb warning is an error;
   - a JPEG that Pillow itself parsed as progressive is refused (a second
     line of defence behind step 3);
   - full decode with Pillow restricted to the one matching decoder,
     EXIF orientation applied, scaled to fit ORG_LOGO_STORED_MAX_SIDE
     (800 px), and re-encoded from pixels only (PNG stays PNG, JPEG stays
     JPEG), which drops every metadata chunk and any trailing data.
The route also holds the shared heavy-work slot while this runs and
charges the time to the user's and organization's heavy-work budget
(app/work_slots.py).
"""

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass

from flask import current_app

from app.activity.service import log_activity
from app.child_process import run_isolated_child
from app.errors import APIError
from app.extensions import db
from app.models import Membership, Organization, OrganizationLogo

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"

_CHILD_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logo_process_child.py")

# Defaults; each is overridable through app config (see app/config.py).
DEFAULT_MAX_BYTES = 1024 * 1024
DEFAULT_MAX_PIXELS = 4_000_000
DEFAULT_MAX_SIDE = 4096
DEFAULT_STORED_MAX_SIDE = 800
DEFAULT_PROCESS_TIMEOUT_SECONDS = 10.0
DEFAULT_PROCESS_MEMORY_MB = 1024

MAX_JPEG_SCANS = 4
_JPEG_ALLOWED_SOF = {0xC0, 0xC1}  # baseline / extended sequential, Huffman-coded
_JPEG_DHT, _JPEG_DQT, _JPEG_DRI, _JPEG_SOS, _JPEG_EOI, _JPEG_COM = 0xC4, 0xDB, 0xDD, 0xDA, 0xD9, 0xFE
_JPEG_APP = set(range(0xE0, 0xF0))
# Every marker allowed at a marker position (outside entropy-coded data).
_JPEG_ALLOWED_MARKERS = _JPEG_ALLOWED_SOF | {_JPEG_DHT, _JPEG_DQT, _JPEG_DRI, _JPEG_SOS, _JPEG_EOI, _JPEG_COM} | _JPEG_APP
# Recognisable but refused frame types, reported as "unsupported JPEG"
# rather than "damaged": other SOFn and DAC (arithmetic coding).
_JPEG_UNSUPPORTED_FRAME_MARKERS = {0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCC, 0xCD, 0xCE, 0xCF}

LOGO_URL_NO_LONGER_SUPPORTED = (
    "Logo links are no longer supported. Upload the image instead "
    "(POST /organizations/{organization_id}/logo, PNG or JPEG)."
)

_UNSUPPORTED_JPEG_MESSAGE = (
    "Save the logo as a standard (baseline) JPEG or as a PNG - progressive and "
    "arithmetic-coded JPEGs aren't supported."
)
_INVALID_MESSAGE = "The logo file is damaged or not a valid PNG/JPEG image."

# Error codes the logo child may report, each with the parent's own message
# (the child's text is never shown).
_CHILD_ERROR_MESSAGES = {
    "LOGO_DIMENSIONS_TOO_LARGE": lambda max_side, max_pixels: (
        f"The logo can be at most {max_side} pixels on a side and {max_pixels:,} pixels in total."
    ),
    "LOGO_UNSUPPORTED_JPEG": lambda max_side, max_pixels: _UNSUPPORTED_JPEG_MESSAGE,
    "LOGO_UNSUPPORTED_TYPE": lambda max_side, max_pixels: "Upload the logo as a PNG or JPEG image.",
    "LOGO_INVALID": lambda max_side, max_pixels: _INVALID_MESSAGE,
}


@dataclass(frozen=True)
class ProcessedLogo:
    content_type: str
    data: bytes
    width: int
    height: int
    sha256: str


def _logo_error(message: str, code: str, status_code: int = 422) -> APIError:
    return APIError(message, status_code=status_code, code=code, details={"file": message})


def _config(name: str, default):
    try:
        return type(default)(current_app.config.get(name, default))
    except RuntimeError:  # outside an app context (pure unit use)
        return default


def max_logo_bytes() -> int:
    return _config("ORG_LOGO_MAX_BYTES", DEFAULT_MAX_BYTES)


def logo_too_large_message(max_bytes: int | None = None) -> str:
    max_bytes = max_logo_bytes() if max_bytes is None else max_bytes
    if max_bytes % (1024 * 1024) == 0:
        size = f"{max_bytes // (1024 * 1024)} MB"
    else:
        size = f"{max(1, max_bytes // 1024)} KB"
    return f"The logo must be {size} or smaller."


def sniff_logo_type(raw: bytes) -> str | None:
    """'PNG', 'JPEG', or None - from the file's own leading bytes, never
    from the filename or the client's Content-Type."""
    if raw.startswith(PNG_MAGIC):
        return "PNG"
    if raw.startswith(JPEG_MAGIC):
        return "JPEG"
    return None


def check_jpeg_structure(raw: bytes) -> None:
    """Walks the JPEG's markers (no pixel decoding; linear in the size) and
    refuses anything but a single-frame SOF0/SOF1 Huffman JPEG built only
    from whitelisted markers with at most MAX_JPEG_SCANS scans. See the
    module docstring, step 3."""
    damaged = _logo_error(_INVALID_MESSAGE, "LOGO_INVALID")
    n = len(raw)
    if n < 4 or raw[0] != 0xFF or raw[1] != 0xD8:
        raise damaged
    i = 2  # past SOI
    frames = 0
    scans = 0
    after_entropy = False
    while True:
        if i + 1 >= n or raw[i] != 0xFF:
            raise damaged  # ran out of data before EOI, or a non-marker byte
        i += 1
        if raw[i] == 0xFF:
            # Fill bytes before a marker: only where libjpeg allows them,
            # straight after entropy-coded data.
            if not after_entropy:
                raise damaged
            while i < n and raw[i] == 0xFF:
                i += 1
            if i >= n:
                raise damaged
        marker = raw[i]
        i += 1
        after_entropy = False
        if marker in _JPEG_UNSUPPORTED_FRAME_MARKERS:
            raise _logo_error(_UNSUPPORTED_JPEG_MESSAGE, "LOGO_UNSUPPORTED_JPEG")
        if marker not in _JPEG_ALLOWED_MARKERS:
            raise damaged  # 00, 01, D0-D8, C8, DC, DE, DF, F0-FD, ...
        if marker == _JPEG_EOI:
            break
        if i + 2 > n:
            raise damaged
        length = int.from_bytes(raw[i : i + 2], "big")
        if length < 2 or i + length > n:
            raise damaged
        if marker in _JPEG_ALLOWED_SOF:
            frames += 1
            if frames > 1:
                raise damaged
        elif marker == _JPEG_SOS:
            if frames != 1:
                raise damaged  # a scan before the frame header
            scans += 1
            if scans > MAX_JPEG_SCANS:
                raise _logo_error(
                    f"The JPEG has more than {MAX_JPEG_SCANS} scans. Save it as a standard JPEG or a PNG.",
                    "LOGO_UNSUPPORTED_JPEG",
                )
        i += length
        if marker == _JPEG_SOS:
            # Skip entropy-coded data up to the next real marker: an FF
            # followed by a stuffed 00 or by RST0-7 is still data.
            while True:
                j = raw.find(b"\xff", i)
                if j == -1 or j + 1 >= n:
                    raise damaged
                following = raw[j + 1]
                if following == 0x00 or 0xD0 <= following <= 0xD7:
                    i = j + 2
                    continue
                i = j
                break
            after_entropy = True
    if frames != 1 or scans == 0:
        raise damaged


def process_logo_upload(raw: bytes) -> ProcessedLogo:
    """Validates and re-encodes an uploaded logo. Raises APIError (413/422,
    with a specific code) for anything that isn't a reasonable PNG/JPEG.
    No DB, no network; the pixel work runs in a time-limited child process."""
    max_bytes = max_logo_bytes()
    max_pixels = _config("ORG_LOGO_MAX_PIXELS", DEFAULT_MAX_PIXELS)
    max_side = _config("ORG_LOGO_MAX_SIDE", DEFAULT_MAX_SIDE)
    stored_max_side = _config("ORG_LOGO_STORED_MAX_SIDE", DEFAULT_STORED_MAX_SIDE)
    timeout = _config("ORG_LOGO_PROCESS_TIMEOUT_SECONDS", DEFAULT_PROCESS_TIMEOUT_SECONDS)
    memory_mb = _config("ORG_LOGO_PROCESS_MEMORY_MB", DEFAULT_PROCESS_MEMORY_MB)

    if not raw:
        raise _logo_error("The logo file is empty.", "LOGO_INVALID")
    if len(raw) > max_bytes:
        raise _logo_error(logo_too_large_message(max_bytes), "LOGO_TOO_LARGE", status_code=413)

    image_format = sniff_logo_type(raw)
    if image_format is None:
        raise _logo_error("Upload the logo as a PNG or JPEG image.", "LOGO_UNSUPPORTED_TYPE")
    if image_format == "JPEG":
        check_jpeg_structure(raw)

    try:
        completed = run_isolated_child(
            _CHILD_SCRIPT,
            raw,
            args=[image_format, str(max_pixels), str(max_side), str(stored_max_side)],
            timeout_seconds=timeout,
            memory_mb=memory_mb,
        )
    except subprocess.TimeoutExpired:
        raise _logo_error(
            "The logo took too long to process. Save it again as a plain PNG or baseline JPEG and retry.",
            "LOGO_PROCESSING_TIMEOUT",
        )

    header_line, _, data = completed.stdout.partition(b"\n")
    try:
        header = json.loads(header_line or b"null")
    except ValueError:
        header = None
    if completed.returncode != 0 or not isinstance(header, dict):
        # The child died (e.g. hit its memory limit) or wrote garbage:
        # the file is what made it fail, so it's the uploader's 422.
        current_app.logger.warning(
            "Logo processing child failed (exit %s): %s",
            completed.returncode,
            completed.stderr[-2000:].decode("utf-8", "replace"),
        )
        raise _logo_error(_INVALID_MESSAGE, "LOGO_INVALID")
    if not header.get("ok"):
        # The child only picks a code; the text shown to the user is
        # always the parent's own.
        code = header.get("code")
        if not isinstance(code, str) or code not in _CHILD_ERROR_MESSAGES:
            code = "LOGO_INVALID"
        message = _CHILD_ERROR_MESSAGES[code](max_side, max_pixels)
        raise _logo_error(message, code)

    # Never trust the child's header: the type must match what the magic
    # bytes said, the size must fit what we asked for, and the output must
    # be a bounded image of that type. Anything off is the file's fault.
    expected = "image/jpeg" if image_format == "JPEG" else "image/png"
    magic = JPEG_MAGIC if image_format == "JPEG" else PNG_MAGIC
    width, height = header.get("width"), header.get("height")
    if (
        header.get("content_type") != expected
        or type(width) is not int
        or type(height) is not int
        or not (1 <= width <= stored_max_side)
        or not (1 <= height <= stored_max_side)
        or not data.startswith(magic)
        or len(data) > max_bytes
    ):
        raise _logo_error(_INVALID_MESSAGE, "LOGO_INVALID")
    return ProcessedLogo(
        content_type=expected,
        data=data,
        width=width,
        height=height,
        sha256=hashlib.sha256(data).hexdigest(),
    )


def reject_logo_url(value) -> None:
    """The organization settings API no longer accepts a logo URL. An
    explicit null is still allowed (it removes the logo); any string is a
    422 that tells the caller to upload the image instead."""
    if value is not None:
        raise APIError(
            "Validation failed",
            status_code=422,
            code="VALIDATION_ERROR",
            details={"logo": LOGO_URL_NO_LONGER_SUPPORTED},
        )


def save_organization_logo(actor_membership: Membership, raw: bytes) -> Organization:
    """Stores (or replaces) the organization's logo. Clears the legacy
    logo URL, which the upload supersedes."""
    processed = process_logo_upload(raw)
    organization = actor_membership.organization

    logo = organization.logo_image
    if logo is None:
        logo = OrganizationLogo(organization_id=organization.id)
        organization.logo_image = logo
    logo.content_type = processed.content_type
    logo.data = processed.data
    logo.byte_size = len(processed.data)
    logo.width = processed.width
    logo.height = processed.height
    logo.sha256 = processed.sha256
    organization.legacy_logo_url = None

    log_activity(
        organization.id,
        actor_membership.id,
        "organization_updated",
        "organization",
        organization.id,
        metadata={"fields": ["logo"]},
    )
    db.session.commit()
    return organization


def clear_logo(organization: Organization) -> bool:
    """Drops the stored logo and any legacy logo URL from the session (no
    commit, no activity entry). Returns whether there was anything to
    remove."""
    changed = organization.logo_image is not None or organization.legacy_logo_url is not None
    if organization.logo_image is not None:
        db.session.delete(organization.logo_image)
        organization.logo_image = None
    organization.legacy_logo_url = None
    return changed


def remove_organization_logo(actor_membership: Membership) -> Organization:
    """Removes the stored logo and any legacy logo URL. Idempotent: logs
    nothing when there was neither."""
    organization = actor_membership.organization
    if clear_logo(organization):
        log_activity(
            organization.id,
            actor_membership.id,
            "organization_updated",
            "organization",
            organization.id,
            metadata={"fields": ["logo"]},
        )
    db.session.commit()
    return organization
