import logging
import socket
import ssl

import pytest

from app.email import client as email_client
from app.email.client import EmailDeliveryError, send_email


def test_logs_instead_of_sending_when_smtp_host_is_not_configured(app, caplog):
    """TestingConfig forces SMTP_HOST="" regardless of .env, so this is
    the path every other test in this suite exercises by default - a
    real network send must never happen during the test run."""
    with app.app_context():
        with caplog.at_level(logging.INFO):
            send_email(to="someone@example.com", subject="Hello", body="World")

    assert any("someone@example.com" in record.message for record in caplog.records)


def test_raises_email_delivery_error_when_the_smtp_server_is_unreachable(app):
    """No real SMTP server is reachable in this dev environment (same
    gap documented for Docker/Redis) - pointing at a closed port
    confirms send_email translates the resulting connection failure into
    EmailDeliveryError rather than letting a raw socket exception escape."""
    app.config["SMTP_HOST"] = "127.0.0.1"
    app.config["SMTP_PORT"] = 1  # reliably refused - no service binds port 1 without root

    with app.app_context():
        with pytest.raises(EmailDeliveryError):
            send_email(to="someone@example.com", subject="Hello", body="World")


def test_starttls_uses_a_context_that_verifies_the_server_certificate(app, monkeypatch):
    """Called without a context, smtplib's starttls() accepts any
    certificate for any host, so an on-path attacker could read the SMTP
    login and every message (invitation tokens included). The context
    send_email passes must check both the certificate and the hostname,
    and the upgrade must happen before any credentials are sent."""
    events = []

    class _FakeSMTP:
        def __init__(self, host, port, timeout):
            events.append(("connect", host))

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def starttls(self, context=None):
            events.append(("starttls", context))

        def login(self, username, password):
            events.append(("login", username))

        def send_message(self, message):
            events.append(("send", message["To"]))

    def _no_real_connection(*args, **kwargs):
        pytest.fail("send_email opened a real network connection in a stubbed test")

    monkeypatch.setattr(email_client.smtplib, "SMTP", _FakeSMTP)
    monkeypatch.setattr(socket, "create_connection", _no_real_connection)
    app.config["SMTP_HOST"] = "192.0.2.10"
    app.config["SMTP_PORT"] = 587
    app.config["SMTP_USE_TLS"] = True
    app.config["SMTP_USERNAME"] = "made-up-user"
    app.config["SMTP_PASSWORD"] = "made-up-password"

    with app.app_context():
        send_email(to="someone@example.com", subject="Hello", body="World")

    names = [name for name, _ in events]
    assert names == ["connect", "starttls", "login", "send"]

    context = events[1][1]
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
