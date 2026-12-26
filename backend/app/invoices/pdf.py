"""FD-045: invoice PDF generation (FR-027: logo, business info,
customer info, items, taxes/discounts, total, payment status).

Split into two functions deliberately:
- `build_invoice_pdf_html` is pure (no I/O, no native dependency) and
  does all the actual decision-making - it's what every test below
  can exercise directly and cheaply, asserting on the real rendered
  content rather than just trusting the PDF pipeline ran.
- `generate_invoice_pdf` is the thin wrapper that hands that HTML to
  WeasyPrint. WeasyPrint needs a system-level GTK3 runtime (Pango/
  Cairo/GDK-Pixbuf) that plain `pip install` cannot provide - on this
  project's Windows dev environment that meant installing it via
  MSYS2 (`pacman -S mingw-w64-x86_64-pango mingw-w64-x86_64-gdk-pixbuf2`)
  and adding `C:\\msys64\\mingw64\\bin` to `PATH` (see
  `backend/README.md`'s own setup section) - a one-time environment
  step, not something this code can do for itself. Production
  (Linux) typically gets these from system packages instead.

**No network access while rendering** (security report findings F4 and
F16). The organization logo used to be a tenant-set URL fetched by
WeasyPrint on every render, so a slow or hostile host - or an SVG/pixel
bomb it served - could hold a sync gunicorn worker for as long as it
liked. Now:
1. The logo is uploaded once (POST /organizations/{id}/logo), validated
   and re-encoded to a bounded PNG/JPEG by app.organizations.logo, and
   stored in organization_logos. `_logo_html` embeds those stored bytes
   as a `data:` URI. The retired URL (Organization.legacy_logo_url) is
   never used here.
2. `pdf_render_child.build_data_only_url_fetcher` gives WeasyPrint a url_fetcher that
   refuses every URL that isn't `data:` - nothing in the document can
   make it open a connection, read a file or follow a redirect.
3. Render-time size guard: more than `max_line_items` line items, or
   more than `max_html_bytes` of HTML text (the logo's data URI not
   counted - it is already bounded at upload), is a 422
   INVOICE_PDF_TOO_LARGE before WeasyPrint runs. Long free text
   (notes, addresses, descriptions) is covered by the HTML cap without
   adding length limits to the edit schemas, which resend stored text.
4. Per-field clipping: every tenant text field is cut to `_TEXT_LIMITS`
   characters (with an ellipsis) in the PDF only - stored data is
   untouched. Break-dense text (CJK, or words joined by U+200B) makes
   WeasyPrint's flex min-content pass re-lay out the remaining text per
   line, which is quadratic. The layout therefore avoids flex and auto
   table layout entirely (floats with explicit widths, `table-layout:
   fixed`), and the clipping keeps any one field small on top of that.
5. Hard time limit: `render_html_to_pdf` runs WeasyPrint in a child
   process (app/invoices/pdf_render_child.py) that is killed after
   INVOICE_PDF_RENDER_TIMEOUT_SECONDS (default 20) -> 422
   INVOICE_PDF_RENDER_TIMEOUT; on Linux it also gets an address-space
   limit (INVOICE_PDF_RENDER_MEMORY_MB, default 2048) and a CPU limit.
   The child runs as `python -I` with a minimal environment (no
   database URL, secret key or API keys - app.child_process).
The route adds a per-user rate limit and admission control (per-user,
per-organization and global slots plus a heavy-work-seconds budget shared
with logo processing, app/work_slots.py).
"""

import base64
import html as html_escape
import logging
import os
import subprocess
from decimal import Decimal

from app.child_process import run_isolated_child
from app.errors import APIError
from app.invoices.pdf_render_child import is_inline_data_url  # noqa: F401 (re-exported)
from app.models import LOGO_CONTENT_TYPES, DiscountType, Invoice, Organization
from app.payments.service import get_invoice_balance

logger = logging.getLogger(__name__)

_CHILD_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pdf_render_child.py")

DEFAULT_RENDER_TIMEOUT_SECONDS = 20.0
DEFAULT_RENDER_MEMORY_MB = 2048

# Per-field caps on tenant text in the PDF (characters; longer values are
# cut with an ellipsis). Generous for real data; bounded so no single field
# can drive WeasyPrint's quadratic layout cases (see _STYLE).
_TEXT_LIMITS = {
    "name": 200,
    "company": 200,
    "email": 254,
    "phone": 50,
    "address": 600,
    "notes": 3000,
    "payment_terms": 255,
    "description": 500,
    "invoice_number": 64,
}

# Defaults for the render-time size guard; the route passes the configured
# values (INVOICE_PDF_MAX_LINE_ITEMS / INVOICE_PDF_MAX_HTML_BYTES).
DEFAULT_MAX_LINE_ITEMS = 250
DEFAULT_MAX_HTML_BYTES = 512 * 1024

# Where the logo goes in the template. Filled in after the size check, so
# the (upload-bounded) data URI doesn't count against max_html_bytes.
# Every tenant-supplied value is HTML-escaped, so this marker can only
# come from the template itself.
_LOGO_SLOT = "<!--flowdesk-logo-slot-->"

_STATUS_LABELS = {
    "draft": "Draft",
    "sent": "Sent",
    "partially_paid": "Partially Paid",
    "paid": "Paid",
    "overdue": "Overdue",
    "cancelled": "Cancelled",
}

_STYLE = """
    body { font-family: "DejaVu Sans", Arial, sans-serif; font-size: 11pt; color: #1a1a1a; margin: 0; }
    /* No flex and no auto table layout anywhere (security report F16):
       WeasyPrint's min-content passes for those are quadratic on
       break-dense text (measured: 3,000 CJK chars in a flex item took
       44 s; 250 rows of 500-char descriptions in an auto-layout table did
       not finish in 120 s). Floats with explicit widths and fixed table
       layout measured 11 s for 20,000 chars and 6 s for those 250 rows. */
    .header { margin-bottom: 24px; }
    .header:after, .parties:after { content: ""; display: block; clear: both; }
    .header img { float: right; max-height: 64px; max-width: 220px; margin-left: 16px; }
    .header, .parties, table.items td { overflow-wrap: anywhere; }
    .business-name { font-size: 16pt; font-weight: bold; }
    .muted { color: #555555; font-size: 9.5pt; }
    h1 { font-size: 20pt; margin: 0 0 4px 0; }
    .status-badge { display: inline-block; padding: 2px 10px; border-radius: 4px; font-size: 9.5pt; font-weight: bold; background: #e8e8e8; }
    .parties { margin: 24px 0; }
    .parties .block { float: left; width: 48%; }
    .parties .block + .block { float: right; }
    .parties .label { font-size: 9pt; color: #777777; text-transform: uppercase; margin-bottom: 4px; }
    table.items { width: 100%; border-collapse: collapse; margin-top: 16px; table-layout: fixed; }
    table.items col.description { width: 46%; }
    table.items th { text-align: left; border-bottom: 2px solid #333333; padding: 6px 4px; font-size: 9.5pt; }
    table.items td { padding: 6px 4px; border-bottom: 1px solid #dddddd; }
    table.items th.num, table.items td.num { text-align: right; }
    table.totals { width: 280px; margin-left: auto; margin-top: 16px; border-collapse: collapse; table-layout: fixed; }
    table.totals td { padding: 4px 4px; }
    table.totals td.num { text-align: right; }
    table.totals tr.grand-total td { border-top: 2px solid #333333; font-weight: bold; font-size: 12pt; }
    .payment-status { margin-top: 24px; padding: 12px; background: #f5f5f5; border-radius: 4px; }
    .payment-status .label { font-size: 9pt; color: #777777; text-transform: uppercase; }
    .notes { margin-top: 24px; font-size: 9.5pt; color: #333333; }
"""


def _escape(value) -> str:
    return html_escape.escape(str(value)) if value is not None else ""


def _clip(value, kind: str) -> str:
    """Escaped tenant text, cut to `_TEXT_LIMITS[kind]` characters."""
    if value is None:
        return ""
    text = str(value)
    limit = _TEXT_LIMITS[kind]
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "\u2026"
    return html_escape.escape(text)


def _money(value: Decimal) -> str:
    return f"{value:,.2f}"


def _logo_html(organization: Organization) -> str:
    """The stored, upload-validated logo as an inline data: URI - or
    nothing. Never a URL: the legacy logo link is ignored."""
    logo = organization.logo_image
    if logo is None or logo.content_type not in LOGO_CONTENT_TYPES or not logo.data:
        return ""
    encoded = base64.b64encode(logo.data).decode("ascii")
    return f'<img src="data:{logo.content_type};base64,{encoded}" alt="{_clip(organization.name, "name")} logo">'


def _too_large(message: str, field: str) -> APIError:
    return APIError(message, status_code=422, code="INVOICE_PDF_TOO_LARGE", details={field: message})


def _discount_label(invoice: Invoice) -> str:
    if invoice.discount_type == DiscountType.PERCENTAGE:
        return f"Discount ({invoice.discount_value}%)"
    return "Discount"


def build_invoice_pdf_html(
    invoice: Invoice,
    organization: Organization,
    *,
    max_line_items: int = DEFAULT_MAX_LINE_ITEMS,
    max_html_bytes: int = DEFAULT_MAX_HTML_BYTES,
) -> str:
    """Pure HTML string, no rendering engine involved - everything
    FR-027 asks for (logo, business info, customer info, items,
    taxes/discounts, total, payment status), nothing from the request
    body: every value comes from already-server-computed columns
    (`Invoice.total` et al., FD-041) or a fresh balance query
    (FD-043's `get_invoice_balance`), never trusted client input.

    Raises APIError 422 INVOICE_PDF_TOO_LARGE when the invoice has more
    than `max_line_items` line items or the document text (logo excluded)
    exceeds `max_html_bytes` - see the module docstring."""
    if len(invoice.line_items) > max_line_items:
        raise _too_large(
            f"This invoice has too many line items to print as a PDF (the limit is {max_line_items}). "
            "Split it into smaller invoices.",
            "line_items",
        )
    document = _render_document(invoice, organization)
    if len(document.encode("utf-8")) > max_html_bytes:
        raise _too_large(
            "This invoice has too much text to print as a PDF. Shorten its notes, line item "
            "descriptions or the customer/organization address.",
            "content",
        )
    return document.replace(_LOGO_SLOT, _logo_html(organization), 1)


def _render_document(invoice: Invoice, organization: Organization) -> str:
    customer = invoice.customer
    amount_paid, balance_due = get_invoice_balance(invoice)
    status_label = _STATUS_LABELS[invoice.status.value]

    line_item_rows = "".join(
        f"""
        <tr>
            <td>{_clip(item.description, "description")}</td>
            <td class="num">{item.quantity}</td>
            <td class="num">{_money(item.unit_price)}</td>
            <td class="num">{f"{item.tax_rate}%" if item.tax_rate is not None else "-"}</td>
            <td class="num">{_money(item.line_total)}</td>
        </tr>
        """
        for item in invoice.line_items
    )
    if not line_item_rows:
        line_item_rows = '<tr><td colspan="5" class="muted">No line items.</td></tr>'

    notes_html = f'<div class="notes"><strong>Notes</strong><br>{_clip(invoice.notes, "notes")}</div>' if invoice.notes else ""
    payment_terms_html = f" &middot; {_clip(invoice.payment_terms, "payment_terms")}" if invoice.payment_terms else ""

    return f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <style>{_STYLE}</style>
    </head>
    <body>
        <div class="header">
            {_LOGO_SLOT}
            <div>
                <div class="business-name">{_clip(organization.name, "name")}</div>
                <div class="muted">
                    {_clip(organization.email, "email")}
                    {" &middot; " + _clip(organization.phone, "phone") if organization.phone else ""}
                </div>
                <div class="muted">{_clip(organization.address, "address")}</div>
            </div>
        </div>

        <h1>Invoice {_clip(invoice.invoice_number, "invoice_number")}</h1>
        <span class="status-badge">{_escape(status_label)}</span>

        <div class="parties">
            <div class="block">
                <div class="label">Billed to</div>
                <div><strong>{_clip(customer.name, "name")}</strong></div>
                <div class="muted">{_clip(customer.company, "company")}</div>
                <div class="muted">{_clip(customer.email, "email")}</div>
                <div class="muted">{_clip(customer.phone, "phone")}</div>
                <div class="muted">{_clip(customer.address, "address")}</div>
            </div>
            <div class="block">
                <div class="label">Invoice details</div>
                <div class="muted">Issue date: {invoice.issue_date.isoformat() if invoice.issue_date else "-"}</div>
                <div class="muted">Due date: {invoice.due_date.isoformat() if invoice.due_date else "-"}</div>
                <div class="muted">Currency: {_escape(invoice.currency)}{payment_terms_html}</div>
            </div>
        </div>

        <table class="items">
            <colgroup><col class="description"><col><col><col><col></colgroup>
            <thead>
                <tr>
                    <th>Description</th>
                    <th class="num">Qty</th>
                    <th class="num">Unit price</th>
                    <th class="num">Tax</th>
                    <th class="num">Line total</th>
                </tr>
            </thead>
            <tbody>
                {line_item_rows}
            </tbody>
        </table>

        <table class="totals">
            <tr><td>Subtotal</td><td class="num">{_money(invoice.subtotal)}</td></tr>
            <tr><td>Tax</td><td class="num">{_money(invoice.tax_total)}</td></tr>
            <tr><td>{_escape(_discount_label(invoice))}</td><td class="num">-{_money(invoice.discount_total)}</td></tr>
            <tr class="grand-total"><td>Total</td><td class="num">{_escape(invoice.currency)} {_money(invoice.total)}</td></tr>
        </table>

        <div class="payment-status">
            <div class="label">Payment status: {_escape(status_label)}</div>
            <div>Amount paid: {_escape(invoice.currency)} {_money(amount_paid)} &middot; Balance due: {_escape(invoice.currency)} {_money(balance_due)}</div>
        </div>

        {notes_html}
    </body>
    </html>
    """


def render_html_to_pdf(
    html_content: str,
    *,
    timeout_seconds: float = DEFAULT_RENDER_TIMEOUT_SECONDS,
    memory_mb: int = DEFAULT_RENDER_MEMORY_MB,
) -> bytes:
    """Renders HTML to PDF bytes in a child process (pdf_render_child.py,
    WeasyPrint with a data:-only URL fetcher), killed after
    `timeout_seconds`. Raises APIError 422 INVOICE_PDF_RENDER_TIMEOUT on
    timeout; RuntimeError (a 500) if the renderer itself fails."""
    try:
        completed = run_isolated_child(
            _CHILD_SCRIPT,
            html_content.encode("utf-8"),
            timeout_seconds=timeout_seconds,
            memory_mb=memory_mb,
        )
    except subprocess.TimeoutExpired:
        # subprocess.run has already killed and reaped the child.
        raise APIError(
            "This invoice took too long to turn into a PDF. Shorten very long text in it "
            "(notes, addresses or line item descriptions) and try again.",
            status_code=422,
            code="INVOICE_PDF_RENDER_TIMEOUT",
            details={"content": f"Rendering stopped after {timeout_seconds:g} seconds."},
        )
    if completed.returncode != 0 or not completed.stdout.startswith(b"%PDF"):
        logger.error(
            "Invoice PDF renderer failed (exit %s): %s",
            completed.returncode,
            completed.stderr[-2000:].decode("utf-8", "replace"),
        )
        raise RuntimeError("The PDF renderer failed.")
    return completed.stdout


def generate_invoice_pdf(
    invoice: Invoice,
    organization: Organization,
    *,
    max_line_items: int = DEFAULT_MAX_LINE_ITEMS,
    max_html_bytes: int = DEFAULT_MAX_HTML_BYTES,
    timeout_seconds: float = DEFAULT_RENDER_TIMEOUT_SECONDS,
    memory_mb: int = DEFAULT_RENDER_MEMORY_MB,
) -> bytes:
    """Size guard, then a time-bounded render. The route calls the two
    halves itself so admission control wraps only the render."""
    html_content = build_invoice_pdf_html(
        invoice, organization, max_line_items=max_line_items, max_html_bytes=max_html_bytes
    )
    return render_html_to_pdf(html_content, timeout_seconds=timeout_seconds, memory_mb=memory_mb)
