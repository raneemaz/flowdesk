import base64
import io
from decimal import Decimal

import pytest

from app.errors import APIError
from app.extensions import db
from app.invoices.pdf import build_invoice_pdf_html, is_inline_data_url
from app.invoices.service import build_line_item, recalculate_invoice
from app.models import (
    Customer,
    DiscountType,
    Invoice,
    InvoiceLineItem,
    InvoiceStatus,
    Membership,
    MembershipRole,
    Organization,
    OrganizationLogo,
    Payment,
    User,
)


@pytest.fixture(autouse=True)
def _clean(app):
    yield
    with app.app_context():
        db.session.query(Payment).delete()
        db.session.query(InvoiceLineItem).delete()
        db.session.query(Invoice).delete()
        db.session.query(Customer).delete()
        db.session.query(Membership).delete()
        db.session.query(Organization).delete()
        db.session.query(User).delete()
        db.session.commit()


@pytest.fixture
def db_session(app):
    with app.app_context():
        yield db.session


def _make_user(email="creator@example.com"):
    user = User(name="A Creator", email=email)
    user.set_password("correct horse battery staple")
    return user


def _make_org(**kwargs):
    kwargs.setdefault("name", "Acme Inc")
    kwargs.setdefault("slug", "acme-inc")
    return Organization(**kwargs)


def _make_membership(org, user, role=MembershipRole.OWNER):
    return Membership(organization_id=org.id, user_id=user.id, role=role)


def _make_customer(org, **kwargs):
    kwargs.setdefault("name", "Jane Customer")
    return Customer(organization_id=org.id, **kwargs)


def _make_invoice(db_session, org, customer, creator, **kwargs):
    kwargs.setdefault("invoice_number", "INV-0001")
    kwargs.setdefault("currency", "USD")
    invoice = Invoice(organization_id=org.id, customer_id=customer.id, created_by=creator.id, **kwargs)
    db_session.add(invoice)
    db_session.flush()
    return invoice


def test_build_html_includes_organization_and_customer_names(db_session):
    user = _make_user()
    org = _make_org()
    db_session.add_all([user, org])
    db_session.flush()
    creator = _make_membership(org, user)
    customer = _make_customer(org, name="Northwind Traders")
    db_session.add_all([creator, customer])
    db_session.flush()
    invoice = _make_invoice(db_session, org, customer, creator)

    html = build_invoice_pdf_html(invoice, org)

    assert "Acme Inc" in html
    assert "Northwind Traders" in html
    assert invoice.invoice_number in html


def test_build_html_includes_line_items(db_session):
    user = _make_user()
    org = _make_org()
    db_session.add_all([user, org])
    db_session.flush()
    creator = _make_membership(org, user)
    customer = _make_customer(org)
    db_session.add_all([creator, customer])
    db_session.flush()
    invoice = _make_invoice(db_session, org, customer, creator)
    invoice.line_items.append(
        build_line_item(
            org.id, invoice.id, description="Consulting hours", quantity=Decimal("3"), unit_price=Decimal("50.00"), tax_rate=Decimal("10")
        )
    )
    recalculate_invoice(invoice)
    db_session.flush()

    html = build_invoice_pdf_html(invoice, org)

    assert "Consulting hours" in html
    assert "150.00" in html  # line_total
    assert "10%" in html  # tax_rate


def test_build_html_shows_a_message_when_there_are_no_line_items(db_session):
    user = _make_user()
    org = _make_org()
    db_session.add_all([user, org])
    db_session.flush()
    creator = _make_membership(org, user)
    customer = _make_customer(org)
    db_session.add_all([creator, customer])
    db_session.flush()
    invoice = _make_invoice(db_session, org, customer, creator)

    html = build_invoice_pdf_html(invoice, org)

    assert "No line items" in html


def test_build_html_includes_totals_and_discount_label(db_session):
    user = _make_user()
    org = _make_org()
    db_session.add_all([user, org])
    db_session.flush()
    creator = _make_membership(org, user)
    customer = _make_customer(org)
    db_session.add_all([creator, customer])
    db_session.flush()
    invoice = _make_invoice(
        db_session, org, customer, creator, discount_type=DiscountType.PERCENTAGE, discount_value=Decimal("10.00")
    )
    invoice.line_items.append(
        build_line_item(org.id, invoice.id, description="Widget", quantity=Decimal("1"), unit_price=Decimal("100.00"), tax_rate=None)
    )
    recalculate_invoice(invoice)
    db_session.flush()

    html = build_invoice_pdf_html(invoice, org)

    assert "Discount (10.00%)" in html
    assert "90.00" in html  # total after 10% discount
    assert "100.00" in html  # subtotal


def test_build_html_includes_payment_status_amount_paid_and_balance_due(db_session):
    user = _make_user()
    org = _make_org()
    db_session.add_all([user, org])
    db_session.flush()
    creator = _make_membership(org, user)
    customer = _make_customer(org)
    db_session.add_all([creator, customer])
    db_session.flush()
    invoice = _make_invoice(db_session, org, customer, creator, status=InvoiceStatus.SENT)
    invoice.line_items.append(
        build_line_item(org.id, invoice.id, description="Widget", quantity=Decimal("1"), unit_price=Decimal("100.00"), tax_rate=None)
    )
    recalculate_invoice(invoice)
    db_session.flush()
    payment = Payment(
        organization_id=org.id,
        invoice_id=invoice.id,
        amount=Decimal("40.00"),
        payment_date="2026-01-15",
        method="cash",
        recorded_by=creator.id,
        idempotency_key="key-1",
    )
    db_session.add(payment)
    db_session.flush()

    html = build_invoice_pdf_html(invoice, org)

    assert "Payment status: Sent" in html
    assert "Amount paid: USD 40.00" in html
    assert "Balance due: USD 60.00" in html


def test_build_html_escapes_customer_supplied_text(db_session):
    user = _make_user()
    org = _make_org()
    db_session.add_all([user, org])
    db_session.flush()
    creator = _make_membership(org, user)
    customer = _make_customer(org, name="<script>alert(1)</script>")
    db_session.add_all([creator, customer])
    db_session.flush()
    invoice = _make_invoice(db_session, org, customer, creator)

    html = build_invoice_pdf_html(invoice, org)

    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_build_html_omits_logo_when_none(db_session):
    user = _make_user()
    org = _make_org()
    db_session.add_all([user, org])
    db_session.flush()
    creator = _make_membership(org, user)
    customer = _make_customer(org)
    db_session.add_all([creator, customer])
    db_session.flush()
    invoice = _make_invoice(db_session, org, customer, creator)

    html = build_invoice_pdf_html(invoice, org)

    assert "<img" not in html


def _png_bytes():
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (8, 4), (255, 0, 0)).save(buffer, format="PNG")
    return buffer.getvalue()


def _attach_logo(db_session, org, data=None, content_type="image/png"):
    data = data if data is not None else _png_bytes()
    logo = OrganizationLogo(
        organization_id=org.id, content_type=content_type, data=data, byte_size=len(data), width=8, height=4, sha256="0" * 64
    )
    org.logo_image = logo
    db_session.add(logo)
    db_session.flush()
    return data


def test_build_html_embeds_the_stored_logo_as_a_data_uri(db_session):
    user = _make_user()
    org = _make_org()
    db_session.add_all([user, org])
    db_session.flush()
    data = _attach_logo(db_session, org)
    creator = _make_membership(org, user)
    customer = _make_customer(org)
    db_session.add_all([creator, customer])
    db_session.flush()
    invoice = _make_invoice(db_session, org, customer, creator)

    html = build_invoice_pdf_html(invoice, org)

    assert f'<img src="data:image/png;base64,{base64.b64encode(data).decode()}"' in html
    assert "http://" not in html and "https://" not in html


@pytest.mark.parametrize(
    "legacy_url",
    ["https://example.com/logo.png", "http://169.254.169.254/latest/meta-data/", "file:///etc/passwd"],
)
def test_build_html_never_uses_the_legacy_logo_url(db_session, legacy_url):
    user = _make_user()
    org = _make_org(legacy_logo_url=legacy_url)
    db_session.add_all([user, org])
    db_session.flush()
    creator = _make_membership(org, user)
    customer = _make_customer(org)
    db_session.add_all([creator, customer])
    db_session.flush()
    invoice = _make_invoice(db_session, org, customer, creator)

    html = build_invoice_pdf_html(invoice, org)

    assert "<img" not in html
    assert legacy_url not in html


def test_build_html_refuses_too_many_line_items(db_session):
    user = _make_user()
    org = _make_org()
    db_session.add_all([user, org])
    db_session.flush()
    creator = _make_membership(org, user)
    customer = _make_customer(org)
    db_session.add_all([creator, customer])
    db_session.flush()
    invoice = _make_invoice(db_session, org, customer, creator)
    for index in range(4):
        invoice.line_items.append(
            build_line_item(org.id, invoice.id, description=f"Item {index}", quantity=Decimal("1"), unit_price=Decimal("1.00"), tax_rate=None)
        )
    recalculate_invoice(invoice)
    db_session.flush()

    with pytest.raises(APIError) as excinfo:
        build_invoice_pdf_html(invoice, org, max_line_items=3)

    assert excinfo.value.status_code == 422
    assert excinfo.value.code == "INVOICE_PDF_TOO_LARGE"
    assert "line_items" in excinfo.value.details


def test_build_html_clips_long_text_fields(db_session):
    """Each tenant text field is cut to its own limit, so two huge fields
    stay a small page instead of reaching the size guard."""
    user = _make_user()
    org = _make_org(address="A" * 50_000)
    db_session.add_all([user, org])
    db_session.flush()
    creator = _make_membership(org, user)
    customer = _make_customer(org)
    db_session.add_all([creator, customer])
    db_session.flush()
    invoice = _make_invoice(db_session, org, customer, creator, notes="N" * 50_000)

    html = build_invoice_pdf_html(invoice, org, max_html_bytes=64 * 1024)

    assert "A" * 600 not in html
    assert "N" * 3000 not in html
    assert "\u2026" in html


def test_build_html_refuses_oversized_text(db_session):
    """Many line items, each at its full description limit, still add up:
    the size guard refuses the page before WeasyPrint lays it out."""
    user = _make_user()
    org = _make_org()
    db_session.add_all([user, org])
    db_session.flush()
    creator = _make_membership(org, user)
    customer = _make_customer(org)
    db_session.add_all([creator, customer])
    db_session.flush()
    invoice = _make_invoice(db_session, org, customer, creator)
    for _ in range(200):
        invoice.line_items.append(
            build_line_item(org.id, invoice.id, description="D" * 500, quantity=Decimal("1"), unit_price=Decimal("1.00"), tax_rate=None)
        )
    recalculate_invoice(invoice)
    db_session.flush()

    with pytest.raises(APIError) as excinfo:
        build_invoice_pdf_html(invoice, org, max_html_bytes=64 * 1024)

    assert excinfo.value.code == "INVOICE_PDF_TOO_LARGE"
    assert "content" in excinfo.value.details


def test_build_html_size_guard_does_not_count_the_logo(db_session):
    """The stored logo is bounded at upload; a large one must not push an
    otherwise small invoice over the text limit."""
    user = _make_user()
    org = _make_org()
    db_session.add_all([user, org])
    db_session.flush()
    _attach_logo(db_session, org, data=_png_bytes() + b"\x00" * 200_000)
    creator = _make_membership(org, user)
    customer = _make_customer(org)
    db_session.add_all([creator, customer])
    db_session.flush()
    invoice = _make_invoice(db_session, org, customer, creator)

    html = build_invoice_pdf_html(invoice, org, max_html_bytes=64 * 1024)

    assert "data:image/png;base64," in html


@pytest.mark.parametrize(
    "url, allowed",
    [
        ("data:image/png;base64,AAAA", True),
        ("DATA:image/jpeg;base64,AAAA", True),
        ("https://example.com/logo.png", False),
        ("http://169.254.169.254/latest/meta-data/", False),
        ("file:///etc/passwd", False),
        ("ftp://example.com/x", False),
        ("logo.png", False),
    ],
)
def test_only_data_urls_are_resolvable(url, allowed):
    assert is_inline_data_url(url) is allowed


# ---------------------------------------------------------------------------
# Route-level: exercises the real WeasyPrint rendering pipeline end to end,
# not just the HTML template above. Requires WeasyPrint's native GTK3
# dependency to actually be importable in this process (see pdf.py's own
# module docstring for how that's set up on this Windows dev machine).
# ---------------------------------------------------------------------------


def _login(client, email, password="correct horse battery"):
    login_response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    return login_response.get_json()["data"]["csrf_token"]


def _register_and_login(client, email, name="Test User", password="correct horse battery"):
    client.post("/api/v1/auth/register", json={"name": name, "email": email, "password": password})
    return _login(client, email, password)


def _create_org_via_api(client, csrf_token, name="Org One"):
    return client.post("/api/v1/organizations", json={"name": name}, headers={"X-CSRF-Token": csrf_token}).get_json()[
        "data"
    ]


def _give_role(app, organization_id, email, role):
    from app.models import MembershipStatus

    with app.app_context():
        user = db.session.query(User).filter_by(email=email).one()
        membership = Membership(organization_id=organization_id, user_id=user.id, role=role, status=MembershipStatus.ACTIVE)
        db.session.add(membership)
        db.session.commit()


def _make_customer_via_api(app, organization_id, name="Jane Customer"):
    import uuid as uuid_module

    with app.app_context():
        customer = Customer(organization_id=uuid_module.UUID(organization_id), name=name)
        db.session.add(customer)
        db.session.commit()
        return str(customer.id)


def _create_invoice_via_api(client, csrf_token, org_id, customer_id):
    return client.post(
        f"/api/v1/organizations/{org_id}/invoices",
        json={
            "customer_id": customer_id,
            "currency": "USD",
            "line_items": [{"description": "Widget", "quantity": "1", "unit_price": "100.00"}],
        },
        headers={"X-CSRF-Token": csrf_token},
    ).get_json()["data"]


def test_pdf_endpoint_returns_a_real_pdf(client, app):
    csrf_token = _register_and_login(client, "owner@example.com")
    org = _create_org_via_api(client, csrf_token)
    customer_id = _make_customer_via_api(app, org["id"])
    invoice = _create_invoice_via_api(client, csrf_token, org["id"], customer_id)

    response = client.get(f"/api/v1/organizations/{org['id']}/invoices/{invoice['id']}/pdf")

    assert response.status_code == 200
    assert response.content_type == "application/pdf"
    assert response.data.startswith(b"%PDF")
    assert len(response.data) > 100


def test_pdf_unauthenticated_request_returns_401(client):
    response = client.get(
        "/api/v1/organizations/00000000-0000-0000-0000-000000000000/invoices/"
        "00000000-0000-0000-0000-000000000000/pdf"
    )
    assert response.status_code == 401


@pytest.mark.parametrize("role", [MembershipRole.MANAGER, MembershipRole.EMPLOYEE, MembershipRole.CUSTOMER_SUPPORT])
def test_pdf_roles_without_invoice_payment_manage_cannot_download(client, app, role):
    csrf_token = _register_and_login(client, f"owner-{role.value}@example.com")
    org = _create_org_via_api(client, csrf_token)
    customer_id = _make_customer_via_api(app, org["id"])
    invoice = _create_invoice_via_api(client, csrf_token, org["id"], customer_id)
    other_email = f"{role.value}@example.com"
    other_csrf = _register_and_login(client, other_email)
    _give_role(app, org["id"], other_email, role)

    response = client.get(f"/api/v1/organizations/{org['id']}/invoices/{invoice['id']}/pdf")

    assert response.status_code == 403


def test_pdf_for_a_cross_org_invoice_returns_404(client, app):
    owner_a_csrf = _register_and_login(client, "ownera@example.com")
    org_a = _create_org_via_api(client, owner_a_csrf, name="Org A")
    customer_a = _make_customer_via_api(app, org_a["id"])
    invoice_a = _create_invoice_via_api(client, owner_a_csrf, org_a["id"], customer_a)

    owner_b_csrf = _register_and_login(client, "ownerb@example.com")
    org_b = _create_org_via_api(client, owner_b_csrf, name="Org B")

    response = client.get(f"/api/v1/organizations/{org_b['id']}/invoices/{invoice_a['id']}/pdf")

    assert response.status_code == 404


@pytest.mark.parametrize(
    "url",
    ["https://example.com/logo.png", "http://169.254.169.254/latest/meta-data/", "file:///etc/passwd"],
)
def test_data_only_url_fetcher_refuses_everything_but_data_urls(monkeypatch, url):
    """Requires the real WeasyPrint import (GTK3 on PATH) to build the
    fetcher. Proves it refuses before ever delegating to the base
    `URLFetcher.fetch` (made to raise if reached), and that a data: URL
    still resolves."""
    from weasyprint.urls import URLFetcher

    from app.invoices.pdf_render_child import build_data_only_url_fetcher

    fetcher = build_data_only_url_fetcher()
    assert fetcher("data:text/plain;base64,aGk=").read() == b"hi"

    def _fail_if_reached(self, url, headers=None):
        raise AssertionError("must not delegate to the real fetcher for a non-data URL")

    monkeypatch.setattr(URLFetcher, "fetch", _fail_if_reached)

    with pytest.raises(ValueError):
        fetcher(url)


def test_pdf_with_a_stored_logo_renders(client, app):
    csrf_token = _register_and_login(client, "ownerlogo@example.com")
    org = _create_org_via_api(client, csrf_token)
    upload = client.post(
        f"/api/v1/organizations/{org['id']}/logo",
        data={"file": (io.BytesIO(_png_bytes()), "logo.png", "image/png")},
        content_type="multipart/form-data",
        headers={"X-CSRF-Token": csrf_token},
    )
    assert upload.status_code == 200
    customer_id = _make_customer_via_api(app, org["id"])
    invoice = _create_invoice_via_api(client, csrf_token, org["id"], customer_id)

    response = client.get(f"/api/v1/organizations/{org['id']}/invoices/{invoice['id']}/pdf")

    assert response.status_code == 200
    assert response.data.startswith(b"%PDF")


def test_pdf_ignores_a_legacy_logo_url(client, app):
    """An org that still has an old logo URL renders without it. (The
    render runs in a child process, so network refusal itself is covered
    by test_data_only_url_fetcher_refuses_everything_but_data_urls and the
    HTML-level tests above, which show the URL never reaches the document.)"""
    csrf_token = _register_and_login(client, "ownerlegacy@example.com")
    org = _create_org_via_api(client, csrf_token)
    with app.app_context():
        import uuid as uuid_module

        db.session.query(Organization).filter_by(id=uuid_module.UUID(org["id"])).update(
            {"legacy_logo_url": "http://169.254.169.254/latest/meta-data/"}
        )
        db.session.commit()
    customer_id = _make_customer_via_api(app, org["id"])
    invoice = _create_invoice_via_api(client, csrf_token, org["id"], customer_id)

    response = client.get(f"/api/v1/organizations/{org['id']}/invoices/{invoice['id']}/pdf")

    assert response.status_code == 200
    assert response.data.startswith(b"%PDF")


def test_pdf_endpoint_returns_422_for_an_oversized_invoice(client, app):
    app.config["INVOICE_PDF_MAX_LINE_ITEMS"] = 1
    csrf_token = _register_and_login(client, "ownerbig@example.com")
    org = _create_org_via_api(client, csrf_token)
    customer_id = _make_customer_via_api(app, org["id"])
    invoice = client.post(
        f"/api/v1/organizations/{org['id']}/invoices",
        json={
            "customer_id": customer_id,
            "currency": "USD",
            "line_items": [
                {"description": "A", "quantity": "1", "unit_price": "1.00"},
                {"description": "B", "quantity": "1", "unit_price": "1.00"},
            ],
        },
        headers={"X-CSRF-Token": csrf_token},
    ).get_json()["data"]

    response = client.get(f"/api/v1/organizations/{org['id']}/invoices/{invoice['id']}/pdf")

    assert response.status_code == 422
    assert response.get_json()["error"]["code"] == "INVOICE_PDF_TOO_LARGE"


def _pdf_setup(client, app, email):
    csrf_token = _register_and_login(client, email)
    org = _create_org_via_api(client, csrf_token)
    customer_id = _make_customer_via_api(app, org["id"])
    invoice = _create_invoice_via_api(client, csrf_token, org["id"], customer_id)
    with app.app_context():
        user_id = str(db.session.query(User).filter_by(email=email).one().id)
    return org["id"], user_id, f"/api/v1/organizations/{org['id']}/invoices/{invoice['id']}/pdf"


@pytest.mark.parametrize(
    "slot, status, code",
    [
        ("global:0", 503, "PDF_RENDER_BUSY"),
        ("pdf-org:{org}:0", 503, "PDF_RENDER_BUSY"),
        ("pdf-user:{user}:0", 429, "PDF_RENDER_IN_PROGRESS"),
    ],
)
def test_pdf_endpoint_is_refused_at_once_when_a_slot_is_taken(client, app, slot, status, code):
    org_id, user_id, url = _pdf_setup(client, app, f"ownerbusy-{code.lower()}-{status}@example.com")
    key = "flowdesk:heavy-slot:" + slot.format(org=org_id, user=user_id)
    redis_client = app.config["SESSION_REDIS"]
    redis_client.set(key, "someone-else", ex=60)
    try:
        response = client.get(url)
    finally:
        redis_client.delete(key)

    assert response.status_code == status
    assert response.get_json()["error"]["code"] == code


def test_pdf_render_slots_are_released_after_a_render(client, app):
    org_id, user_id, url = _pdf_setup(client, app, "ownerslot@example.com")

    assert client.get(url).status_code == 200
    assert client.get(url).status_code == 200
    redis_client = app.config["SESSION_REDIS"]
    for slot in ("global:0", f"pdf-org:{org_id}:0", f"pdf-user:{user_id}:0"):
        assert redis_client.get(f"flowdesk:heavy-slot:{slot}") is None


def test_pdf_render_is_killed_after_the_time_limit(client, app):
    org_id, user_id, url = _pdf_setup(client, app, "ownertimeout@example.com")
    app.config["INVOICE_PDF_RENDER_TIMEOUT_SECONDS"] = 0.01

    response = client.get(url)

    assert response.status_code == 422
    assert response.get_json()["error"]["code"] == "INVOICE_PDF_RENDER_TIMEOUT"
    assert app.config["SESSION_REDIS"].get("flowdesk:heavy-slot:global:0") is None


def test_render_seconds_are_charged_and_the_budget_enforced(client, app):
    """Each render's time counts against the user's and the
    organization's budget; once spent, further renders are refused, so one
    tenant can't keep the shared render slot to itself."""
    from app.work_slots import render_budget_remaining

    org_id, user_id, url = _pdf_setup(client, app, "ownerbudget@example.com")

    assert client.get(url).status_code == 200
    with app.app_context():
        assert render_budget_remaining(f"org:{org_id}") < app.config["INVOICE_PDF_RENDER_BUDGET_SECONDS"]
        assert render_budget_remaining(f"user:{user_id}") < app.config["INVOICE_PDF_RENDER_BUDGET_SECONDS"]

    app.config["INVOICE_PDF_RENDER_BUDGET_SECONDS"] = 0.0001
    response = client.get(url)

    assert response.status_code == 429
    assert response.get_json()["error"]["code"] == "PDF_RENDER_BUDGET_EXCEEDED"


def test_pdf_layout_avoids_quadratic_layout_modes():
    """Flex and automatic table layout are quadratic in WeasyPrint for
    break-dense text; the template must use neither."""
    from app.invoices.pdf import _STYLE

    assert "display: flex" not in _STYLE and "display:flex" not in _STYLE
    assert "table.items { width: 100%; border-collapse: collapse; margin-top: 16px; table-layout: fixed; }" in _STYLE
    assert "table-layout: fixed" in _STYLE.split("table.totals {", 1)[1].split("}", 1)[0]


def test_build_html_clips_long_tenant_text(db_session):
    user = _make_user()
    org = _make_org(address="\u5730" * 5000)
    db_session.add_all([user, org])
    db_session.flush()
    creator = _make_membership(org, user)
    customer = _make_customer(org, address="A\u200b" * 5000)
    db_session.add_all([creator, customer])
    db_session.flush()
    invoice = _make_invoice(db_session, org, customer, creator, notes="N" * 10_000)

    html = build_invoice_pdf_html(invoice, org)

    assert "\u5730" * 599 + "\u2026" in html
    assert "\u5730" * 600 not in html
    assert "N" * 2999 + "\u2026" in html
    assert "N" * 3000 not in html
    assert ("A\u200b" * 301) not in html


def test_pdf_endpoint_is_rate_limited_per_user(monkeypatch):
    from app import create_app

    monkeypatch.setenv("RATELIMIT_ENABLED", "true")
    monkeypatch.setenv("INVOICE_PDF_RATE_LIMIT", "2 per minute")
    app = create_app("testing")
    client = app.test_client()
    try:
        csrf_token = _register_and_login(client, "ownerratelimit@example.com")
        org = _create_org_via_api(client, csrf_token)
        customer_id = _make_customer_via_api(app, org["id"])
        invoice = _create_invoice_via_api(client, csrf_token, org["id"], customer_id)
        url = f"/api/v1/organizations/{org['id']}/invoices/{invoice['id']}/pdf"

        statuses = [client.get(url).status_code for _ in range(3)]

        assert statuses == [200, 200, 429]
    finally:
        with app.app_context():
            db.session.query(Payment).delete()
            db.session.query(InvoiceLineItem).delete()
            db.session.query(Invoice).delete()
            db.session.query(Customer).delete()
            db.session.query(Membership).delete()
            db.session.query(Organization).delete()
            db.session.query(User).delete()
            db.session.commit()
            db.session.remove()
            db.engine.dispose()
