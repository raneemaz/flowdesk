"""Organization logo upload (security report F4/F16): logos are uploaded,
validated, re-encoded and stored once - invoice PDFs never fetch a URL -
and the settings API no longer accepts logo links."""

import io
import struct
import uuid
import zlib

import pytest
from PIL import Image

from app.extensions import db
from app.models import ActivityLog, Membership, MembershipRole, MembershipStatus, Organization, OrganizationLogo, User
from app.organizations.logo import process_logo_upload
from app.errors import APIError

PASSWORD = "correct horse battery"
OWNER = "owner@logo.example.com"
MANAGER = "manager@logo.example.com"
EMPLOYEE = "employee@logo.example.com"
ACCOUNTANT = "accountant@logo.example.com"
OUTSIDER = "outsider@logo.example.com"


@pytest.fixture(autouse=True)
def _clean(app):
    yield
    with app.app_context():
        db.session.query(ActivityLog).delete()
        db.session.query(OrganizationLogo).delete()
        db.session.query(Membership).delete()
        db.session.query(Organization).delete()
        db.session.query(User).delete()
        db.session.commit()


def _login(client, email, password=PASSWORD):
    response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    return response.get_json()["data"]["csrf_token"] if response.status_code == 200 else None


def _give_role(app, org_id, email, role):
    with app.app_context():
        user = db.session.query(User).filter_by(email=email).one()
        db.session.add(
            Membership(organization_id=uuid.UUID(org_id), user_id=user.id, role=role, status=MembershipStatus.ACTIVE)
        )
        db.session.commit()


@pytest.fixture
def org(app, client):
    for email in (OWNER, MANAGER, EMPLOYEE, ACCOUNTANT, OUTSIDER):
        client.post("/api/v1/auth/register", json={"name": email.split("@")[0], "email": email, "password": PASSWORD})
    csrf = _login(client, OWNER)
    created = client.post("/api/v1/organizations", json={"name": "Logo Org"}, headers={"X-CSRF-Token": csrf})
    org_id = created.get_json()["data"]["id"]
    _give_role(app, org_id, MANAGER, MembershipRole.MANAGER)
    _give_role(app, org_id, EMPLOYEE, MembershipRole.EMPLOYEE)
    _give_role(app, org_id, ACCOUNTANT, MembershipRole.ACCOUNTANT)
    return {"id": org_id}


def _png(width=40, height=20, mode="RGBA", color=(200, 30, 30, 255), **save_kwargs):
    buffer = io.BytesIO()
    Image.new(mode, (width, height), color).save(buffer, format="PNG", **save_kwargs)
    return buffer.getvalue()


def _jpeg(width=40, height=20, **save_kwargs):
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (10, 120, 200)).save(buffer, format="JPEG", **save_kwargs)
    return buffer.getvalue()


def _png_chunk(kind, payload):
    body = kind + payload
    return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)


def _png_header_only(width, height):
    """A PNG whose IHDR claims width x height, followed by a tiny IDAT and
    IEND - a 'decompression bomb' header that must be refused without
    decoding (Pillow needs an IDAT to identify the file at all)."""
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + _png_chunk(b"IDAT", zlib.compress(b"\0" * 100))
        + _png_chunk(b"IEND", b"")
    )


def _duplicate_scan(jpeg, copies):
    """The JPEG with its (single) scan segment - SOS header plus
    entropy-coded data - repeated `copies` times: the shape of the 'scan
    bomb' that made decoding take minutes."""
    sos = jpeg.index(b"\xff\xda")
    eoi = jpeg.rindex(b"\xff\xd9")
    return jpeg[:eoi] + jpeg[sos:eoi] * (copies - 1) + b"\xff\xd9"


def _hidden_progressive_frame(baseline, progressive):
    """The measured bypass of an earlier marker walker: right after SOI an
    `FF 00 <len>` 'segment' whose payload is a complete progressive frame
    (APP0, DQT, SOF2, DHT, SOS x N) ending in an `FF E1 <len>` header that
    covers the visible baseline SOF0/SOS. A walker that length-skips the
    00 marker sees only the baseline image; libjpeg and Pillow step over
    `FF 00` and decode the hidden progressive frame (78.8 s for a 300 KB
    file with repeated scans)."""
    hidden = progressive[2:-2]  # everything between SOI and EOI
    visible = baseline[2:-2]
    app1_header = b"\xff\xe1" + struct.pack(">H", len(visible) + 2)
    fake = b"\xff\x00" + struct.pack(">H", 2 + len(hidden) + len(app1_header))
    return b"\xff\xd8" + fake + hidden + app1_header + visible + b"\xff\xd9"


def _upload(client, csrf, org_id, data, filename="logo.png", content_type="image/png"):
    return client.post(
        f"/api/v1/organizations/{org_id}/logo",
        data={"file": (io.BytesIO(data), filename, content_type)},
        content_type="multipart/form-data",
        headers={"X-CSRF-Token": csrf},
    )


# --- Pure validation ------------------------------------------------------


def test_process_accepts_a_png_and_reencodes_it(app):
    with app.app_context():
        result = process_logo_upload(_png())

    assert result.content_type == "image/png"
    assert result.data.startswith(b"\x89PNG\r\n\x1a\n")
    assert (result.width, result.height) == (40, 20)
    assert len(result.sha256) == 64


def test_process_accepts_a_jpeg_and_strips_exif(app):
    exif = Image.Exif()
    exif[0x010F] = "SecretCameraMaker"  # Make
    with app.app_context():
        result = process_logo_upload(_jpeg(exif=exif.tobytes()))

    assert result.content_type == "image/jpeg"
    assert b"SecretCameraMaker" not in result.data
    assert b"Exif" not in result.data


def test_process_strips_png_text_chunks(app):
    from PIL import PngImagePlugin

    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", "private-note-in-metadata")
    with app.app_context():
        result = process_logo_upload(_png(pnginfo=info))

    assert b"private-note-in-metadata" not in result.data


def test_process_scales_a_large_logo_down(app):
    with app.app_context():
        result = process_logo_upload(_png(width=1600, height=400))

    assert max(result.width, result.height) <= 800
    assert result.width == 800 and result.height == 200


@pytest.mark.parametrize(
    "data",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg"><image href="http://169.254.169.254/"/></svg>',
        b"GIF89a" + b"\x00" * 32,
        b"RIFF\x00\x00\x00\x00WEBPVP8 ",
        b"just some text",
    ],
)
def test_process_refuses_anything_but_png_or_jpeg(app, data):
    with app.app_context(), pytest.raises(APIError) as excinfo:
        process_logo_upload(data)

    assert excinfo.value.status_code == 422
    assert excinfo.value.code == "LOGO_UNSUPPORTED_TYPE"


def test_process_refuses_a_huge_canvas_without_decoding_it(app):
    with app.app_context(), pytest.raises(APIError) as excinfo:
        process_logo_upload(_png_header_only(30000, 30000))

    assert excinfo.value.code == "LOGO_DIMENSIONS_TOO_LARGE"


def test_process_refuses_a_jpeg_with_a_duplicated_scan(app):
    bomb = _duplicate_scan(_jpeg(width=200, height=200), 200)

    with app.app_context(), pytest.raises(APIError) as excinfo:
        process_logo_upload(bomb)

    assert excinfo.value.status_code == 422
    assert excinfo.value.code == "LOGO_UNSUPPORTED_JPEG"


def test_process_refuses_a_progressive_jpeg_scan_bomb(app):
    progressive = _jpeg(width=200, height=200, progressive=True)
    bomb = _duplicate_scan(progressive, 50)

    with app.app_context():
        for data in (progressive, bomb):
            with pytest.raises(APIError) as excinfo:
                process_logo_upload(data)
            assert excinfo.value.code == "LOGO_UNSUPPORTED_JPEG"


@pytest.mark.parametrize("sof", [b"\xff\xc2", b"\xff\xc9", b"\xff\xca", b"\xff\xc3"])
def test_process_refuses_progressive_arithmetic_and_lossless_frames(app, sof):
    data = _jpeg().replace(b"\xff\xc0", sof, 1)

    with app.app_context(), pytest.raises(APIError) as excinfo:
        process_logo_upload(data)

    assert excinfo.value.code == "LOGO_UNSUPPORTED_JPEG"


def test_process_accepts_a_baseline_jpeg_whose_app_segment_contains_marker_bytes(app):
    """Marker walking skips APP segment payloads, so bytes that look like
    markers inside them (here an embedded SOF2, as in an EXIF thumbnail)
    don't count."""
    jpeg = _jpeg()
    payload = b"Junk" + b"\xff\xd8\xff\xc2\x00\x11" + b"\xff\xda" * 8
    segment = b"\xff\xef" + struct.pack(">H", len(payload) + 2) + payload
    data = jpeg[:2] + segment + jpeg[2:]

    with app.app_context():
        assert process_logo_upload(data).content_type == "image/jpeg"


def test_process_refuses_a_progressive_frame_hidden_behind_an_ff00_segment(app):
    progressive = _duplicate_scan(_jpeg(width=64, height=64, progressive=True), 40)
    data = _hidden_progressive_frame(_jpeg(width=64, height=64), progressive)

    with app.app_context(), pytest.raises(APIError) as excinfo:
        process_logo_upload(data)

    assert excinfo.value.status_code == 422
    assert excinfo.value.code == "LOGO_INVALID"


@pytest.mark.parametrize(
    "marker",
    [0x00, 0x01, 0xD8, 0xC8, 0xDC, 0xDE, 0xDF, 0xF0, 0xF7, 0xFD, 0xD0],
)
def test_process_refuses_markers_outside_the_whitelist(app, marker):
    """Only SOF0/SOF1, DHT, DQT, DRI, SOS, APPn, COM and EOI may appear at
    a marker position; anything else (including RST outside scan data and
    a second SOI) is refused before decoding."""
    jpeg = _jpeg()
    segment = bytes([0xFF, marker]) + struct.pack(">H", 6) + b"junk"
    data = jpeg[:2] + segment + jpeg[2:]

    with app.app_context(), pytest.raises(APIError) as excinfo:
        process_logo_upload(data)

    assert excinfo.value.code == "LOGO_INVALID"


def test_process_refuses_fill_bytes_before_the_first_scan(app):
    jpeg = _jpeg()
    data = jpeg[:2] + b"\xff" + jpeg[2:]  # FF FF E0 ...: fill before a header marker

    with app.app_context(), pytest.raises(APIError) as excinfo:
        process_logo_upload(data)

    assert excinfo.value.code == "LOGO_INVALID"


def test_process_accepts_fill_bytes_and_restart_markers_in_scan_data(app):
    """libjpeg allows fill bytes before the marker that ends a scan, and
    restart markers inside it; a real encoder with restart intervals
    produces both, so they stay accepted."""
    jpeg = _jpeg(width=64, height=64)
    eoi = jpeg.rindex(b"\xff\xd9")
    data = jpeg[:eoi] + b"\xff\xff" + jpeg[eoi:]

    with app.app_context():
        assert process_logo_upload(data).content_type == "image/jpeg"

    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), (1, 2, 3)).save(buffer, format="JPEG", restart_marker_blocks=1)
    with app.app_context():
        assert process_logo_upload(buffer.getvalue()).content_type == "image/jpeg"


def test_logo_child_refuses_a_jpeg_that_pillow_reads_as_progressive():
    """Second line of defence: whatever the marker check let through, the
    child refuses a frame Pillow itself parsed as progressive."""
    from app.child_process import run_isolated_child
    from app.organizations.logo import _CHILD_SCRIPT

    completed = run_isolated_child(
        _CHILD_SCRIPT,
        _jpeg(progressive=True),
        args=["JPEG", "4000000", "4096", "800"],
        timeout_seconds=30,
        memory_mb=1024,
    )
    header = completed.stdout.split(b"\n", 1)[0]

    assert completed.returncode == 0
    assert b'"code": "LOGO_UNSUPPORTED_JPEG"' in header


def test_process_times_out_a_slow_decode(app):
    """A 0.01 s limit is shorter than Python's own start-up, so the child
    is always still running when the limit passes: subprocess.run kills
    it and raises TimeoutExpired, which must surface as a 422
    LOGO_PROCESSING_TIMEOUT (never a 500, never a stored logo)."""
    app.config["ORG_LOGO_PROCESS_TIMEOUT_SECONDS"] = 0.01
    with app.app_context(), pytest.raises(APIError) as excinfo:
        process_logo_upload(_png(width=400, height=400))

    assert excinfo.value.status_code == 422
    assert excinfo.value.code == "LOGO_PROCESSING_TIMEOUT"


class _FakeCompleted:
    def __init__(self, stdout, returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, b"", returncode


@pytest.mark.parametrize(
    "stdout",
    [
        b'{"ok": true, "content_type": "image/gif", "width": 10, "height": 10}\n\x89PNG\r\n\x1a\n',
        b'{"ok": true, "content_type": "image/png", "width": 0, "height": 10}\n\x89PNG\r\n\x1a\n',
        b'{"ok": true, "content_type": "image/png", "width": 99999, "height": 10}\n\x89PNG\r\n\x1a\n',
        b'{"ok": true, "content_type": "image/png", "width": "10", "height": 10}\n\x89PNG\r\n\x1a\n',
        b'{"ok": true, "content_type": "image/png"}\n\x89PNG\r\n\x1a\n',
        b'{"ok": true, "content_type": "image/png", "width": 10, "height": 10}\nGIF89a',
        b'{"ok": true, "content_type": "image/png", "width": 10, "height": 10}\n\x89PNG\r\n\x1a\n' + b"\0" * 2048,
        b"not json",
    ],
)
def test_a_bad_child_result_is_logo_invalid_never_a_500(app, monkeypatch, stdout):
    import app.organizations.logo as logo_module

    app.config["ORG_LOGO_MAX_BYTES"] = 1024
    monkeypatch.setattr(logo_module, "run_isolated_child", lambda *args, **kwargs: _FakeCompleted(stdout))
    with app.app_context(), pytest.raises(APIError) as excinfo:
        process_logo_upload(_png())

    assert excinfo.value.status_code == 422
    assert excinfo.value.code == "LOGO_INVALID"


def test_the_child_error_text_is_never_shown(app, monkeypatch):
    import app.organizations.logo as logo_module

    stdout = b'{"ok": false, "code": "LOGO_UNSUPPORTED_JPEG", "message": "<script>evil</script>"}\n'
    monkeypatch.setattr(logo_module, "run_isolated_child", lambda *args, **kwargs: _FakeCompleted(stdout))
    with app.app_context(), pytest.raises(APIError) as excinfo:
        process_logo_upload(_png())

    assert excinfo.value.code == "LOGO_UNSUPPORTED_JPEG"
    assert "evil" not in excinfo.value.message
    assert "evil" not in str(excinfo.value.details)


def test_child_processes_get_a_minimal_environment():
    from app.child_process import minimal_child_env

    env = minimal_child_env(
        {
            "PATH": "/usr/bin",
            "SystemRoot": "C:\\Windows",
            "FONTCONFIG_PATH": "/etc/fonts",
            "DATABASE_URL": "postgresql://secret",
            "SECRET_KEY": "s3cret",
            "ANTHROPIC_API_KEY": "sk-ant",
            "MAIL_PASSWORD": "pw",
            "PYTHONPATH": "/evil",
        }
    )

    assert env == {"PATH": "/usr/bin", "SystemRoot": "C:\\Windows", "FONTCONFIG_PATH": "/etc/fonts"}


def test_process_refuses_a_file_over_the_size_limit(app):
    app.config["ORG_LOGO_MAX_BYTES"] = 1024
    with app.app_context(), pytest.raises(APIError) as excinfo:
        process_logo_upload(_png() + b"\x00" * 2048)

    assert excinfo.value.status_code == 413
    assert excinfo.value.code == "LOGO_TOO_LARGE"


def test_process_refuses_a_truncated_image(app):
    with app.app_context(), pytest.raises(APIError) as excinfo:
        process_logo_upload(_png(width=200, height=200)[:60])

    assert excinfo.value.code in {"LOGO_INVALID", "LOGO_DIMENSIONS_TOO_LARGE"}


def test_process_refuses_an_empty_file(app):
    with app.app_context(), pytest.raises(APIError) as excinfo:
        process_logo_upload(b"")

    assert excinfo.value.code == "LOGO_INVALID"


# --- Upload / replace / remove / serve -----------------------------------


def test_owner_uploads_a_logo_and_it_is_served_back(app, client, org):
    csrf = _login(client, OWNER)

    response = _upload(client, csrf, org["id"], _png())

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["logo"].startswith(f"/api/v1/organizations/{org['id']}/logo?v=")
    assert data["legacy_logo_url"] is None

    served = client.get(data["logo"])
    assert served.status_code == 200
    assert served.content_type == "image/png"
    assert served.headers["X-Content-Type-Options"] == "nosniff"
    assert served.data.startswith(b"\x89PNG")

    with app.app_context():
        entry = db.session.query(ActivityLog).filter_by(action="organization_updated").one()
        assert entry.metadata_["fields"] == ["logo"]


def test_replacing_a_logo_changes_its_url_and_type(client, org):
    csrf = _login(client, OWNER)
    first = _upload(client, csrf, org["id"], _png()).get_json()["data"]["logo"]

    second = _upload(client, csrf, org["id"], _jpeg(), filename="logo.jpg", content_type="image/jpeg")

    assert second.status_code == 200
    new_url = second.get_json()["data"]["logo"]
    assert new_url != first
    assert client.get(new_url).content_type == "image/jpeg"


def test_the_client_content_type_and_filename_are_ignored(client, org):
    """A PNG labelled as SVG is still stored and served as image/png - the
    server decides the type from the bytes."""
    csrf = _login(client, OWNER)

    response = _upload(client, csrf, org["id"], _png(), filename="logo.svg", content_type="image/svg+xml")

    assert response.status_code == 200
    assert client.get(response.get_json()["data"]["logo"]).content_type == "image/png"


def test_svg_upload_is_refused(client, org):
    csrf = _login(client, OWNER)

    response = _upload(
        client, csrf, org["id"], b'<svg xmlns="http://www.w3.org/2000/svg"></svg>', "logo.svg", "image/svg+xml"
    )

    assert response.status_code == 422
    assert response.get_json()["error"]["code"] == "LOGO_UNSUPPORTED_TYPE"


def test_an_oversized_body_is_refused_before_parsing(app, client, org):
    app.config["ORG_LOGO_MAX_BYTES"] = 1024
    csrf = _login(client, OWNER)

    response = _upload(client, csrf, org["id"], b"\x89PNG\r\n\x1a\n" + b"\x00" * 64 * 1024)

    assert response.status_code == 413
    assert response.get_json()["error"]["code"] == "LOGO_TOO_LARGE"


def test_upload_without_a_file_field_is_a_422(client, org):
    csrf = _login(client, OWNER)

    response = client.post(
        f"/api/v1/organizations/{org['id']}/logo",
        data={"other": "x"},
        content_type="multipart/form-data",
        headers={"X-CSRF-Token": csrf},
    )

    assert response.status_code == 422
    assert "file" in response.get_json()["error"]["details"]


def test_manager_may_upload_and_remove_the_logo(client, org):
    csrf = _login(client, MANAGER)

    assert _upload(client, csrf, org["id"], _png()).status_code == 200
    removed = client.delete(f"/api/v1/organizations/{org['id']}/logo", headers={"X-CSRF-Token": csrf})
    assert removed.status_code == 200
    assert removed.get_json()["data"]["logo"] is None


@pytest.mark.parametrize("email", [EMPLOYEE, ACCOUNTANT])
def test_other_roles_cannot_upload_or_remove(client, org, email):
    csrf = _login(client, email)

    assert _upload(client, csrf, org["id"], _png()).status_code == 403
    assert client.delete(f"/api/v1/organizations/{org['id']}/logo", headers={"X-CSRF-Token": csrf}).status_code == 403


def test_any_member_can_view_the_logo_but_outsiders_get_404(client, org):
    owner_csrf = _login(client, OWNER)
    url = _upload(client, owner_csrf, org["id"], _png()).get_json()["data"]["logo"]

    _login(client, EMPLOYEE)
    assert client.get(url).status_code == 200

    _login(client, OUTSIDER)
    assert client.get(url).status_code == 404


def test_logo_endpoints_require_login_and_csrf(app, client, org):
    # The org fixture leaves the Owner signed in on `client`; a fresh
    # client has no session.
    assert app.test_client().get(f"/api/v1/organizations/{org['id']}/logo").status_code == 401
    _login(client, OWNER)
    response = client.post(
        f"/api/v1/organizations/{org['id']}/logo",
        data={"file": (io.BytesIO(_png()), "logo.png", "image/png")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 403
    assert client.delete(f"/api/v1/organizations/{org['id']}/logo").status_code == 403


def test_getting_a_missing_logo_is_404(client, org):
    _login(client, OWNER)

    assert client.get(f"/api/v1/organizations/{org['id']}/logo").status_code == 404


def test_removing_when_there_is_no_logo_is_idempotent(app, client, org):
    csrf = _login(client, OWNER)

    response = client.delete(f"/api/v1/organizations/{org['id']}/logo", headers={"X-CSRF-Token": csrf})

    assert response.status_code == 200
    with app.app_context():
        assert db.session.query(ActivityLog).filter_by(action="organization_updated").count() == 0


# --- Retired logo URL -----------------------------------------------------


def test_logo_upload_waits_for_no_one_when_heavy_work_is_busy(app, client, org):
    """Logo decoding shares the global heavy-work slot with PDF renders;
    when it is taken the upload is refused at once (never queued)."""
    csrf = _login(client, OWNER)
    redis_client = app.config["SESSION_REDIS"]
    redis_client.set("flowdesk:heavy-slot:global:0", "someone-else", ex=60)
    try:
        response = _upload(client, csrf, org["id"], _png())
    finally:
        redis_client.delete("flowdesk:heavy-slot:global:0")

    assert response.status_code == 503
    assert response.get_json()["error"]["code"] == "LOGO_PROCESSING_BUSY"
    assert _upload(client, csrf, org["id"], _png()).status_code == 200
    assert redis_client.get("flowdesk:heavy-slot:global:0") is None


def test_logo_processing_is_charged_to_the_shared_heavy_work_budget(app, client, org):
    """Logo processing time counts against the same per-user and
    per-organization budget as PDF renders, so alternating uploads and
    renders can't hold the global slot for longer."""
    from app.work_slots import render_budget_remaining

    csrf = _login(client, OWNER)
    with app.app_context():
        owner_id = db.session.query(User).filter_by(email=OWNER).one().id

    assert _upload(client, csrf, org["id"], _png()).status_code == 200
    with app.app_context():
        full = app.config["INVOICE_PDF_RENDER_BUDGET_SECONDS"]
        assert render_budget_remaining(f"user:{owner_id}") < full
        assert render_budget_remaining(f"org:{org['id']}") < full

    app.config["INVOICE_PDF_RENDER_BUDGET_SECONDS"] = 0.0001
    response = _upload(client, csrf, org["id"], _png())

    assert response.status_code == 429
    assert response.get_json()["error"]["code"] == "LOGO_PROCESSING_BUDGET_EXCEEDED"


def test_slot_release_never_deletes_another_holders_slot(app):
    from app.work_slots import release_slot

    with app.app_context():
        redis_client = app.config["SESSION_REDIS"]
        redis_client.set("flowdesk:heavy-slot:test:0", "new-holder", ex=60)
        try:
            release_slot(redis_client, "flowdesk:heavy-slot:test:0", "expired-holder")
            assert redis_client.get("flowdesk:heavy-slot:test:0") == b"new-holder"

            release_slot(redis_client, "flowdesk:heavy-slot:test:0", "new-holder")
            assert redis_client.get("flowdesk:heavy-slot:test:0") is None
        finally:
            redis_client.delete("flowdesk:heavy-slot:test:0")


def test_settings_api_refuses_a_logo_url(client, org):
    csrf = _login(client, OWNER)

    response = client.patch(
        f"/api/v1/organizations/{org['id']}",
        json={"logo": "https://attacker.example/logo.svg"},
        headers={"X-CSRF-Token": csrf},
    )

    assert response.status_code == 422
    assert "Upload the image" in response.get_json()["error"]["details"]["logo"]


def test_creating_an_organization_with_a_logo_url_is_refused(client, org):
    csrf = _login(client, OUTSIDER)

    response = client.post(
        "/api/v1/organizations",
        json={"name": "New Org", "logo": "http://169.254.169.254/"},
        headers={"X-CSRF-Token": csrf},
    )

    assert response.status_code == 422
    assert "logo" in response.get_json()["error"]["details"]


def test_patch_logo_null_removes_the_logo_and_the_legacy_url(app, client, org):
    csrf = _login(client, OWNER)
    _upload(client, csrf, org["id"], _png())
    with app.app_context():
        db.session.query(Organization).filter_by(id=uuid.UUID(org["id"])).update(
            {"legacy_logo_url": "https://old.example/logo.png"}
        )
        db.session.commit()

    response = client.patch(f"/api/v1/organizations/{org['id']}", json={"logo": None}, headers={"X-CSRF-Token": csrf})

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["logo"] is None
    assert data["legacy_logo_url"] is None
    with app.app_context():
        assert db.session.get(OrganizationLogo, uuid.UUID(org["id"])) is None


def test_a_legacy_logo_url_is_readable_and_cleared_by_an_upload(app, client, org):
    with app.app_context():
        db.session.query(Organization).filter_by(id=uuid.UUID(org["id"])).update(
            {"legacy_logo_url": "https://old.example/logo.png"}
        )
        db.session.commit()
    csrf = _login(client, OWNER)

    listed = client.get("/api/v1/organizations").get_json()["data"][0]["organization"]
    assert listed["logo"] is None
    assert listed["legacy_logo_url"] == "https://old.example/logo.png"

    uploaded = _upload(client, csrf, org["id"], _png()).get_json()["data"]
    assert uploaded["legacy_logo_url"] is None
    assert uploaded["logo"] is not None


def test_logo_upload_is_rate_limited_per_user(monkeypatch):
    from app import create_app

    monkeypatch.setenv("RATELIMIT_ENABLED", "true")
    monkeypatch.setenv("ORG_LOGO_UPLOAD_RATE_LIMIT", "2 per hour")
    app = create_app("testing")
    client = app.test_client()
    try:
        client.post("/api/v1/auth/register", json={"name": "Owner", "email": OWNER, "password": PASSWORD})
        csrf = _login(client, OWNER)
        org_id = client.post("/api/v1/organizations", json={"name": "Limited Org"}, headers={"X-CSRF-Token": csrf}).get_json()[
            "data"
        ]["id"]

        statuses = [_upload(client, csrf, org_id, _png()).status_code for _ in range(3)]

        assert statuses == [200, 200, 429]
    finally:
        with app.app_context():
            db.session.query(ActivityLog).delete()
            db.session.query(OrganizationLogo).delete()
            db.session.query(Membership).delete()
            db.session.query(Organization).delete()
            db.session.query(User).delete()
            db.session.commit()
            db.session.remove()
            db.engine.dispose()
