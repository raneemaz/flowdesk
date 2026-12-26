"""Decodes, checks and re-encodes one uploaded logo in its own process.

Started by app.organizations.logo.process_logo_upload (through
app.child_process.run_isolated_child) as

    python -I logo_process_child.py FORMAT MAX_PIXELS MAX_SIDE STORED_MAX_SIDE

with the file's bytes on stdin, and killed if it runs past
ORG_LOGO_PROCESS_TIMEOUT_SECONDS. The parent has already checked the size,
the magic bytes and (for JPEG) the marker structure; this process does
everything that touches pixels, so a decoder pathology the cheap checks
missed costs at most the time limit, never a worker.

Output on stdout: one line of JSON, then (on success) the re-encoded
image bytes:
    {"ok": true, "content_type": "image/png", "width": W, "height": H}\\n<bytes>
    {"ok": false, "code": "LOGO_...", "message": "..."}\\n

Imports only the standard library and Pillow - never the `app` package.
"""

import json
import sys
import warnings
from io import BytesIO


def _fail(code: str, message: str) -> int:
    sys.stdout.buffer.write(json.dumps({"ok": False, "code": code, "message": message}).encode() + b"\n")
    sys.stdout.buffer.flush()
    return 0


def _to_rgb_mode(image, has_alpha: bool):
    """RGB/RGBA copy. 16/32-bit integer modes (e.g. 16-bit grayscale PNGs)
    can't always convert straight to RGB, so they go through 8-bit L."""
    target = "RGBA" if has_alpha else "RGB"
    try:
        return image.convert(target)
    except ValueError:
        if not image.mode.startswith("I"):
            raise
        return image.convert("I").point(lambda value: value * (1 / 256)).convert("L").convert(target)


def process(raw: bytes, image_format: str, max_pixels: int, max_side: int, stored_max_side: int) -> int:
    from PIL import Image, ImageOps

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            # formats=[...]: only the decoder the magic bytes named.
            with Image.open(BytesIO(raw), formats=[image_format]) as source:
                width, height = source.size  # header only, nothing decoded yet
                if width < 1 or height < 1 or width > max_side or height > max_side or width * height > max_pixels:
                    return _fail(
                        "LOGO_DIMENSIONS_TOO_LARGE",
                        f"The logo can be at most {max_side} pixels on a side and {max_pixels:,} pixels in total.",
                    )
                # Second line of defence behind the parent's marker check:
                # whatever Pillow itself parsed as the frame must not be
                # progressive (libjpeg decodes every progressive scan).
                if image_format == "JPEG" and ("progressive" in source.info or "progression" in source.info):
                    return _fail(
                        "LOGO_UNSUPPORTED_JPEG",
                        "Save the logo as a standard (baseline) JPEG or as a PNG - progressive and "
                        "arithmetic-coded JPEGs aren't supported.",
                    )
                source.load()
                image = ImageOps.exif_transpose(source)
                has_alpha = image_format == "PNG" and (
                    image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info
                )
                image = _to_rgb_mode(image, has_alpha)
                image.thumbnail((stored_max_side, stored_max_side))
                image.info = {}  # pixels only: no EXIF/ICC/XMP/text carried into the output

                out = BytesIO()
                if image_format == "JPEG":
                    image.save(out, format="JPEG", quality=90, optimize=True)
                    content_type = "image/jpeg"
                else:
                    image.save(out, format="PNG", optimize=True)
                    content_type = "image/png"
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        return _fail("LOGO_DIMENSIONS_TOO_LARGE", "The logo image is too large to process.")
    except Exception:  # untrusted input to a C decoder: any failure is a bad file
        return _fail("LOGO_INVALID", "The logo file is damaged or not a valid PNG/JPEG image.")

    header = {"ok": True, "content_type": content_type, "width": image.width, "height": image.height}
    sys.stdout.buffer.write(json.dumps(header).encode() + b"\n" + out.getvalue())
    sys.stdout.buffer.flush()
    return 0


def main(argv: list[str]) -> int:
    image_format, max_pixels, max_side, stored_max_side = argv[0], int(argv[1]), int(argv[2]), int(argv[3])
    if image_format not in ("PNG", "JPEG"):
        return _fail("LOGO_UNSUPPORTED_TYPE", "Upload the logo as a PNG or JPEG image.")
    return process(sys.stdin.buffer.read(), image_format, max_pixels, max_side, stored_max_side)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
