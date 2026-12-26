"""WeasyPrint renderer that runs in its own short-lived process.

app.invoices.pdf.render_html_to_pdf starts this file as
`python -I <this file>`, writes the HTML to its stdin and reads the PDF
from its stdout, killing it after INVOICE_PDF_RENDER_TIMEOUT_SECONDS
(security report F16: some text makes WeasyPrint's layout quadratic, and
an in-process render can't be interrupted). Run by path in isolated mode,
it imports only the standard library and WeasyPrint - never the `app`
package, its config or .env.

It is also imported normally (by app.invoices.pdf and
app.analytics.export) for `build_data_only_url_fetcher`, so keep it free
of app imports.
"""

import sys


def is_inline_data_url(url) -> bool:
    """True only for a `data:` URL - the one kind a PDF renderer may
    resolve (it needs no network or filesystem access)."""
    return isinstance(url, str) and url.strip().lower().startswith("data:")


def build_data_only_url_fetcher():
    """A WeasyPrint `url_fetcher` that only decodes inline `data:` URLs
    and refuses everything else - http(s), file, ftp, relative paths -
    before any I/O happens. A `URLFetcher` subclass, not a bare callable,
    since WeasyPrint reads attributes (e.g. `_fail_on_errors`) directly
    off whatever object it is given. WeasyPrint is imported here, not at
    module level, so importing this module never needs GTK3."""
    from weasyprint.urls import URLFetcher

    class _DataOnlyURLFetcher(URLFetcher):
        def __init__(self):
            super().__init__(allowed_protocols={"data"}, allow_redirects=False, timeout=1)

        def fetch(self, url, headers=None):
            if not is_inline_data_url(url):
                raise ValueError("PDF rendering never fetches external resources.")
            return super().fetch(url, headers)

    return _DataOnlyURLFetcher()


def main() -> int:
    html = sys.stdin.buffer.read().decode("utf-8")
    from weasyprint import HTML

    pdf = HTML(string=html, url_fetcher=build_data_only_url_fetcher()).write_pdf()
    sys.stdout.buffer.write(pdf)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
