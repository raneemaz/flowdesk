import pytest

from app.email.client import EmailDeliveryError
from app.extensions import db
from app.invitations.service import create_invitation
from app.models import Invitation, Membership, MembershipRole, MembershipStatus, Organization, User


@pytest.fixture(autouse=True)
def _clean(app):
    yield
    with app.app_context():
        db.session.query(Invitation).delete()
        db.session.query(Membership).delete()
        db.session.query(Organization).delete()
        db.session.query(User).delete()
        db.session.commit()


def _make_owner_membership(app, email="owner@example.com"):
    with app.app_context():
        organization = Organization(name="Org", slug="org")
        user = User(name="Owner", email=email)
        user.set_password("correct horse battery")
        db.session.add_all([organization, user])
        db.session.flush()
        membership = Membership(organization_id=organization.id, user_id=user.id, role=MembershipRole.OWNER)
        db.session.add(membership)
        db.session.commit()
        return membership.id, organization.id


def test_a_failed_email_send_does_not_roll_back_the_invitation(app):
    """A flaky/unreachable mail server must never erase the
    organization's real intent to invite this person - see Section 14's
    'a failed [external] call must never corrupt business data', applied
    here to email instead of the AI provider it was written for."""
    membership_id, organization_id = _make_owner_membership(app)

    def _failing_send(*, to, subject, body):
        raise EmailDeliveryError("smtp server unreachable")

    with app.app_context():
        membership = db.session.get(Membership, membership_id)
        organization = db.session.get(Organization, organization_id)

        invitation, email_delivery = create_invitation(
            membership, organization, "invitee@example.com", MembershipRole.EMPLOYEE, send_email_fn=_failing_send
        )

        assert email_delivery == "failed"
        # Still persisted and still pending - not rolled back.
        reloaded = db.session.get(Invitation, invitation.id)
        assert reloaded is not None
        assert reloaded.status == "pending"


def test_a_successful_email_send_is_reported_as_sent(app):
    membership_id, organization_id = _make_owner_membership(app, email="owner2@example.com")
    sent = []

    def _capturing_send(*, to, subject, body):
        sent.append((to, subject, body))

    with app.app_context():
        membership = db.session.get(Membership, membership_id)
        organization = db.session.get(Organization, organization_id)

        invitation, email_delivery = create_invitation(
            membership, organization, "invitee2@example.com", MembershipRole.EMPLOYEE, send_email_fn=_capturing_send
        )

        assert email_delivery == "sent"
        assert sent[0][0] == "invitee2@example.com"
        assert "token=" in sent[0][2]


# --- F3: the organization name in the invitation email ----------------------


def _send_and_capture(app, organization_name, email="owner-f3@example.com", invitee="invitee-f3@example.com"):
    membership_id, organization_id = _make_owner_membership(app, email=email)
    sent = []

    def _capturing_send(*, to, subject, body):
        sent.append((to, subject, body))

    with app.app_context():
        organization = db.session.get(Organization, organization_id)
        organization.name = organization_name
        db.session.commit()
        membership = db.session.get(Membership, membership_id)
        create_invitation(membership, organization, invitee, MembershipRole.EMPLOYEE, send_email_fn=_capturing_send)
    return sent[0]


def test_the_invitation_subject_never_contains_the_organization_name(app):
    _, subject, _ = _send_and_capture(app, "Urgent: verify your mailbox now")

    assert subject == "You're invited to join an organization on FlowDesk"
    assert "verify" not in subject


def test_the_invitation_body_defangs_urls_and_domains_in_the_organization_name(app):
    _, _, body = _send_and_capture(
        app, "Account notice - log in at https://evil.example/login or www.evil.example or evil.example.com"
    )

    first_line = body.splitlines()[0]
    assert "https://" not in first_line
    assert "www." not in first_line
    assert "evil.example" not in first_line
    assert "(The organization name is chosen by the organization itself, not by FlowDesk.)" in body
    # The FlowDesk accept link itself is still there.
    assert "token=" in body


def test_the_invitation_body_shortens_a_long_organization_name(app):
    _, _, body = _send_and_capture(app, "A" * 255)

    first_line = body.splitlines()[0]
    quoted = first_line.split('"')[1]
    assert len(quoted) <= 60
    assert quoted.endswith("...")


def test_the_invitation_body_keeps_an_ordinary_organization_name(app):
    _, _, body = _send_and_capture(app, "Acme & Sons (UK) Ltd.")

    assert 'the organization "Acme & Sons (UK) Ltd."' in body


def test_the_invitation_body_drops_phone_numbers_from_the_organization_name(app):
    _, _, body = _send_and_capture(app, "Refund desk call +1 (555) 012-3456 today")

    first_line = body.splitlines()[0]
    assert not any(ch.isdigit() for ch in first_line.split('"')[1])
    assert "Refund desk call" in first_line


def test_separators_cannot_smuggle_a_number_through(app):
    _, _, body = _send_and_capture(app, "Call 5*5*5_0_1_2_3")

    assert not any(ch.isdigit() for ch in body.splitlines()[0].split('"')[1])


def test_lookalike_letters_cannot_spell_a_phone_number(app):
    # Latin O and l, Cyrillic \u0417 (3) and Arabic-Indic digits.
    _, _, body = _send_and_capture(app, "Call 5O5-l2\u04174 or \u0665\u0665\u0665 OlOO")

    quoted = body.splitlines()[0].split('"')[1]
    assert quoted == "Call or"


def test_ordinary_words_with_o_and_l_are_left_alone(app):
    _, _, body = _send_and_capture(app, "Hollow Tools 2 Go")

    assert 'the organization "Hollow Tools 2 Go"' in body


def test_a_short_number_in_the_organization_name_is_kept(app):
    _, _, body = _send_and_capture(app, "Studio 54")

    assert 'the organization "Studio 54"' in body


def test_recipient_spellings_of_one_mailbox_share_a_rate_limit_identity():
    from app.invitations.routes import recipient_rate_limit_identity

    same = {
        recipient_rate_limit_identity(address)
        for address in (
            "John.Smith@gmail.com",
            "johnsmith+promo@gmail.com",
            " j.o.h.n.s.m.i.t.h@googlemail.com ",
            "JOHNSMITH+x+y@GMAIL.COM",
        )
    }
    assert same == {"johnsmith@gmail.com"}
    # Dots matter outside Gmail; plus tags are stripped everywhere.
    assert recipient_rate_limit_identity("john.smith+a@example.com") == "john.smith@example.com"
    assert recipient_rate_limit_identity("john.smith@example.com") != recipient_rate_limit_identity(
        "johnsmith@example.com"
    )
