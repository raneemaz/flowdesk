import json
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from app.ai.providers import AICompletionResponse, AIProvider
from app.ai.schemas import WeeklyReportOutput
from app.ai.service import AIReportGenerationError
from app.ai_reports.service import generate_and_store_report, save_ai_report
from app.ai_reports.tasks import _is_due_now, _preceding_week, run_due_weekly_reports
from app.extensions import db
from app.models import (
    AIReport,
    Customer,
    Invoice,
    Membership,
    MembershipRole,
    MembershipStatus,
    Organization,
    Task,
    User,
    UserStatus,
)


@pytest.fixture(autouse=True)
def _clean(app):
    yield
    with app.app_context():
        db.session.query(Task).delete()
        db.session.query(Invoice).delete()
        db.session.query(Customer).delete()
        db.session.query(AIReport).delete()
        db.session.query(Membership).delete()
        db.session.query(Organization).delete()
        db.session.query(User).delete()
        db.session.commit()


# Inside the week every test below reports on (2025-12-29 .. 2026-01-04).
_IN_REPORTED_WEEK = datetime(2025, 12, 31, 12, 0, tzinfo=timezone.utc)


def _make_org_with_owner(slug, timezone_name="UTC", *, active=True, creator=None, created_at=None):
    """`active` adds a task created inside the reported week - the job
    only reports on organizations with activity that week."""
    org = Organization(name="Acme Inc", slug=slug, timezone=timezone_name)
    if created_at is not None:
        org.created_at = created_at
    db.session.add(org)
    db.session.commit()
    user = creator
    if user is None:
        user = User(name="Owner", email=f"{slug}@example.com")
        user.set_password("correct horse battery")
        db.session.add(user)
        db.session.commit()
    org.created_by_user_id = user.id
    membership = Membership(
        organization_id=org.id, user_id=user.id, role=MembershipRole.OWNER, status=MembershipStatus.ACTIVE
    )
    db.session.add(membership)
    db.session.commit()
    if active:
        _add_task(org, membership, _IN_REPORTED_WEEK)
    return org


def _add_task(org, membership, when):
    db.session.add(
        Task(
            organization_id=org.id,
            title="Activity",
            creator_membership_id=membership.id,
            created_at=when,
            updated_at=when,
        )
    )
    db.session.commit()


VALID_RESPONSE = json.dumps(
    {
        "business_overview": "x",
        "employee_productivity": "x",
        "financial_overview": "x",
        "operational_problems": "x",
        "recommendations": [],
        "missing_data": [],
    }
)


class _FakeProvider(AIProvider):
    def complete(self, request, *, timeout_seconds):
        return AICompletionResponse(text=VALID_RESPONSE, model="claude-haiku-5-5", input_tokens=1, output_tokens=1)


# --- _is_due_now / _preceding_week (unit-level, no DB) ----------------------


def test_is_due_now_true_at_monday_six_am_utc():
    org = Organization(name="x", slug="x", timezone="UTC")
    now = datetime(2026, 1, 5, 6, 30, tzinfo=timezone.utc)  # 2026-01-05 is a Monday
    assert _is_due_now(org, now) is True


@pytest.mark.parametrize(
    "hour,weekday_date",
    [
        (5, 5),  # Monday 05:xx - too early
        (7, 5),  # Monday 07:xx - too late
    ],
)
def test_is_due_now_false_outside_the_target_hour(hour, weekday_date):
    org = Organization(name="x", slug="x", timezone="UTC")
    now = datetime(2026, 1, weekday_date, hour, 0, tzinfo=timezone.utc)
    assert _is_due_now(org, now) is False


def test_is_due_now_false_on_a_different_weekday():
    org = Organization(name="x", slug="x", timezone="UTC")
    now = datetime(2026, 1, 6, 6, 0, tzinfo=timezone.utc)  # Tuesday
    assert _is_due_now(org, now) is False


def test_is_due_now_respects_the_organizations_own_timezone_not_utc():
    """06:00 UTC is 01:00 in New York (UTC-5 in January) - not due
    there, even though it's exactly the target hour in UTC."""
    org = Organization(name="x", slug="x", timezone="America/New_York")
    now = datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc)
    assert _is_due_now(org, now) is False


def test_is_due_now_falls_back_to_utc_for_an_invalid_timezone():
    org = Organization(name="x", slug="x", timezone="not-a-real-timezone")
    now = datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc)
    assert _is_due_now(org, now) is True


def test_preceding_week_is_the_monday_through_sunday_just_before():
    period_start, period_end = _preceding_week(date(2026, 1, 5))  # a Monday
    assert period_start == date(2025, 12, 29)  # the Monday 7 days back
    assert period_end == date(2026, 1, 4)  # the Sunday just before


# --- run_due_weekly_reports (DB-backed, fake provider) ----------------------


def test_run_due_weekly_reports_generates_for_an_organization_whose_local_time_is_due(app, monkeypatch):
    monkeypatch.setattr("app.ai.service.build_default_provider", lambda: _FakeProvider())
    with app.app_context():
        org = _make_org_with_owner("org-due", timezone_name="UTC")
        now = datetime(2026, 1, 5, 6, 15, tzinfo=timezone.utc)  # Monday 06:15 UTC

        results = run_due_weekly_reports(now=now)

        assert len(results) == 1
        assert results[0]["organization_id"] == org.id
        assert results[0]["status"] == "generated"
        report = db.session.query(AIReport).filter_by(organization_id=org.id).one()
        assert report.period_start == date(2025, 12, 29)
        assert report.period_end == date(2026, 1, 4)


def test_run_due_weekly_reports_skips_an_organization_whose_local_time_is_not_due(app, monkeypatch):
    monkeypatch.setattr("app.ai.service.build_default_provider", lambda: _FakeProvider())
    with app.app_context():
        _make_org_with_owner("org-not-due", timezone_name="UTC")
        now = datetime(2026, 1, 5, 14, 0, tzinfo=timezone.utc)  # Monday 2pm UTC - not 6am

        results = run_due_weekly_reports(now=now)

        assert results == []
        assert db.session.query(AIReport).count() == 0


def test_run_due_weekly_reports_uses_each_organizations_own_timezone(app, monkeypatch):
    """One org in UTC (due at 06:00 UTC) and one in a timezone where
    06:00 UTC is NOT 06:00 local - only the UTC one should generate at
    this instant, proving per-organization timezone handling, not a
    single blanket UTC check."""
    monkeypatch.setattr("app.ai.service.build_default_provider", lambda: _FakeProvider())
    with app.app_context():
        due_org = _make_org_with_owner("org-tz-due", timezone_name="UTC")
        not_due_org = _make_org_with_owner("org-tz-notdue", timezone_name="America/New_York")
        now = datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc)

        results = run_due_weekly_reports(now=now)

        assert len(results) == 1
        assert results[0]["organization_id"] == due_org.id
        assert db.session.query(AIReport).filter_by(organization_id=not_due_org.id).count() == 0


def test_run_due_weekly_reports_marks_an_existing_report_as_skipped_not_failed(app, monkeypatch):
    monkeypatch.setattr("app.ai.service.build_default_provider", lambda: _FakeProvider())
    with app.app_context():
        org = _make_org_with_owner("org-already-exists", timezone_name="UTC")
        existing_output = WeeklyReportOutput(
            period_start=date(2025, 12, 29),
            period_end=date(2026, 1, 4),
            business_overview="x",
            employee_productivity="x",
            financial_overview="x",
            operational_problems="x",
            recommendations=[],
            missing_data=[],
            model="claude-haiku-5-5",
            generated_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        save_ai_report(org.id, "weekly", {}, existing_output)
        now = datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc)

        results = run_due_weekly_reports(now=now)

        assert len(results) == 1
        assert results[0]["status"] == "skipped"
        assert db.session.query(AIReport).filter_by(organization_id=org.id).count() == 1  # still just the one


def test_run_due_weekly_reports_marks_a_provider_failure_as_failed_and_does_not_persist(app):
    """No ANTHROPIC_API_KEY is configured in the test environment (the
    real default) - build_default_provider() fails, which
    generate_report_for_organization already wraps as
    AIReportGenerationError; this job must mark that organization
    "failed" and persist nothing for it, not raise and abort the
    whole sweep."""
    with app.app_context():
        org = _make_org_with_owner("org-provider-fails", timezone_name="UTC")
        now = datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc)

        results = run_due_weekly_reports(now=now)

        assert len(results) == 1
        assert results[0]["organization_id"] == org.id
        assert results[0]["status"] == "failed"
        assert db.session.query(AIReport).count() == 0


def test_run_due_weekly_reports_does_not_let_one_organizations_failure_block_another(app, monkeypatch):
    with app.app_context():
        failing_org = _make_org_with_owner("org-fails", timezone_name="UTC")
        succeeding_org = _make_org_with_owner("org-succeeds", timezone_name="UTC")
        now = datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc)

        def fake_generate_and_store_report(organization, *, period_start, period_end, **kwargs):
            if organization.id == failing_org.id:
                raise AIReportGenerationError("simulated provider failure")
            return generate_and_store_report(
                organization, period_start=period_start, period_end=period_end, provider=_FakeProvider()
            )

        monkeypatch.setattr("app.ai_reports.tasks.generate_and_store_report", fake_generate_and_store_report)

        results = run_due_weekly_reports(now=now)

        statuses = {r["organization_id"]: r["status"] for r in results}
        assert statuses[failing_org.id] == "failed"
        assert statuses[succeeding_org.id] == "generated"
        assert db.session.query(AIReport).filter_by(organization_id=succeeding_org.id).count() == 1
        assert db.session.query(AIReport).filter_by(organization_id=failing_org.id).count() == 0


# --- product decisions: activity filter, budgets, fair share (F5/F12) -------


def test_an_organization_with_no_activity_in_the_week_is_skipped_without_an_ai_call(app, monkeypatch):
    calls = []

    class _RecordingProvider(_FakeProvider):
        def complete(self, request, *, timeout_seconds):
            calls.append(1)
            return super().complete(request, timeout_seconds=timeout_seconds)

    monkeypatch.setattr("app.ai.service.build_default_provider", lambda: _RecordingProvider())
    with app.app_context():
        org = _make_org_with_owner("org-idle", active=False)
        now = datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc)

        results = run_due_weekly_reports(now=now)

        assert results == [{"organization_id": org.id, "status": "skipped", "detail": "no_activity"}]
        assert calls == []
        assert db.session.query(AIReport).count() == 0


def test_activity_outside_the_reported_week_does_not_count(app, monkeypatch):
    monkeypatch.setattr("app.ai.service.build_default_provider", lambda: _FakeProvider())
    with app.app_context():
        org = _make_org_with_owner("org-old-activity", active=False)
        owner = db.session.query(Membership).filter_by(organization_id=org.id).one()
        _add_task(org, owner, datetime(2025, 12, 20, 12, 0, tzinfo=timezone.utc))  # the week before
        now = datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc)

        results = run_due_weekly_reports(now=now)

        assert results[0]["detail"] == "no_activity"


def test_an_overdue_refresh_bumping_invoice_updated_at_is_not_activity(app, monkeypatch):
    """app.invoices.service._refresh_overdue_invoices updates invoices
    whenever they're read - only a new invoice counts as activity."""
    monkeypatch.setattr("app.ai.service.build_default_provider", lambda: _FakeProvider())
    with app.app_context():
        org = _make_org_with_owner("org-invoice-refresh", active=False)
        owner = db.session.query(Membership).filter_by(organization_id=org.id).one()
        customer = Customer(organization_id=org.id, name="Customer")
        db.session.add(customer)
        db.session.commit()
        db.session.add(
            Invoice(
                organization_id=org.id,
                customer_id=customer.id,
                invoice_number="INV-1",
                currency="USD",
                created_by=owner.id,
                created_at=datetime(2025, 11, 1, tzinfo=timezone.utc),
                updated_at=_IN_REPORTED_WEEK,
            )
        )
        db.session.commit()
        now = datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc)

        results = run_due_weekly_reports(now=now)

        assert results[0]["detail"] == "no_activity"


def test_an_organization_whose_creator_budget_is_used_up_is_skipped(app, monkeypatch):
    from app.ai.limits import AIUsageContext, reserve_ai_call

    monkeypatch.setattr("app.ai.service.build_default_provider", lambda: _FakeProvider())
    app.config["AI_CREATOR_MONTHLY_REQUEST_BUDGET"] = 1
    with app.app_context():
        creator = User(name="Creator", email="creator-budget@example.com")
        creator.set_password("correct horse battery")
        db.session.add(creator)
        db.session.commit()
        first = _make_org_with_owner("org-creator-a", creator=creator)
        second = _make_org_with_owner("org-creator-b", creator=creator)
        reserve_ai_call(AIUsageContext.scheduled(first), 1)
        now = datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc)

        results = run_due_weekly_reports(now=now)

        details = {r["organization_id"]: r["detail"] for r in results}
        assert details[first.id] == "creator_budget_exhausted"
        assert details[second.id] == "creator_budget_exhausted"


def test_an_organization_whose_budget_is_used_up_is_skipped(app, monkeypatch):
    from app.ai.limits import AIUsageContext, reserve_ai_call

    monkeypatch.setattr("app.ai.service.build_default_provider", lambda: _FakeProvider())
    # One report is two calls (finance, then the rest). The spent
    # organization has one call left - not enough for a report, so it is
    # refused before paying for the finance call.
    app.config["AI_ORG_MONTHLY_REQUEST_BUDGET"] = 2
    with app.app_context():
        spent = _make_org_with_owner("org-spent")
        fresh = _make_org_with_owner("org-fresh")
        now = datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc)
        reserve_ai_call(AIUsageContext.scheduled(spent), 1)  # budgets count the real current month

        results = run_due_weekly_reports(now=now)

        statuses = {r["organization_id"]: (r["status"], r["detail"]) for r in results}
        assert statuses[spent.id] == ("skipped", "organization_budget_exhausted")
        assert statuses[fresh.id][0] == "generated"


def test_once_the_deployment_ceiling_is_reached_the_rest_of_the_run_is_skipped(app, monkeypatch):
    monkeypatch.setattr("app.ai.service.build_default_provider", lambda: _FakeProvider())
    app.config["AI_DEPLOYMENT_MONTHLY_REQUEST_CEILING"] = 2  # one report's two calls
    with app.app_context():
        _make_org_with_owner("org-ceiling-a")
        _make_org_with_owner("org-ceiling-b")
        _make_org_with_owner("org-ceiling-c")
        now = datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc)

        results = run_due_weekly_reports(now=now)

        assert [r["status"] for r in results] == ["generated", "skipped", "skipped"]
        assert {r["detail"] for r in results[1:]} == {"deployment_budget_exhausted"}
        assert db.session.query(AIReport).count() == 1


def test_due_organizations_are_processed_round_robin_by_creator(app, monkeypatch):
    """F5: one account's many organizations can't all go ahead of another
    account's first organization when the deployment ceiling runs out."""
    monkeypatch.setattr("app.ai.service.build_default_provider", lambda: _FakeProvider())
    app.config["AI_DEPLOYMENT_MONTHLY_REQUEST_CEILING"] = 4  # two reports of two calls
    with app.app_context():
        base = datetime(2025, 1, 1, tzinfo=timezone.utc)
        attacker = User(name="Attacker", email="attacker-fair@example.com")
        attacker.set_password("correct horse battery")
        db.session.add(attacker)
        db.session.commit()
        attacker_orgs = [
            _make_org_with_owner(f"org-attacker-{i}", creator=attacker, created_at=base + timedelta(days=i))
            for i in range(4)
        ]
        legit = _make_org_with_owner("org-legit", created_at=base + timedelta(days=10))
        now = datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc)

        results = run_due_weekly_reports(now=now)

        generated = [r["organization_id"] for r in results if r["status"] == "generated"]
        assert generated == [attacker_orgs[0].id, legit.id]


def test_an_unexpected_error_for_one_organization_does_not_end_the_sweep(app, monkeypatch):
    with app.app_context():
        broken = _make_org_with_owner("org-broken")
        healthy = _make_org_with_owner("org-healthy")
        now = datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc)

        def fake_generate_and_store_report(organization, *, period_start, period_end, **kwargs):
            if organization.id == broken.id:
                raise RuntimeError("unexpected")
            return generate_and_store_report(
                organization, period_start=period_start, period_end=period_end, provider=_FakeProvider()
            )

        monkeypatch.setattr("app.ai_reports.tasks.generate_and_store_report", fake_generate_and_store_report)

        results = run_due_weekly_reports(now=now)

        statuses = {r["organization_id"]: r["status"] for r in results}
        assert statuses == {broken.id: "failed", healthy.id: "generated"}


def _add_owner(org, email, joined_at):
    user = User(name="Owner", email=email)
    user.set_password("correct horse battery")
    db.session.add(user)
    db.session.commit()
    membership = Membership(
        organization_id=org.id,
        user_id=user.id,
        role=MembershipRole.OWNER,
        status=MembershipStatus.ACTIVE,
        joined_at=joined_at,
    )
    db.session.add(membership)
    db.session.commit()
    return user, membership


def test_a_demoted_creators_organization_is_charged_to_the_longest_standing_owner(app):
    """F13: the account budget follows the owner of record. Once the
    creator stops being an active Owner, the organization is charged to
    its longest-standing active Owner instead - never to the creator."""
    from app.ai.limits import AIUsageContext, owner_of_record_id

    with app.app_context():
        org = _make_org_with_owner("org-record-demoted")
        creator_id = org.created_by_user_id
        later, _ = _add_owner(org, "owner-record-later@example.com", datetime(2026, 3, 1, tzinfo=timezone.utc))
        earlier, _ = _add_owner(org, "owner-record-earlier@example.com", datetime(2026, 2, 1, tzinfo=timezone.utc))
        assert owner_of_record_id(org) == creator_id

        creator_membership = db.session.query(Membership).filter_by(organization_id=org.id, user_id=creator_id).one()
        creator_membership.role = MembershipRole.MANAGER
        db.session.commit()

        assert owner_of_record_id(org) == earlier.id
        assert AIUsageContext.scheduled(org).account_user_id == earlier.id
        assert AIUsageContext.for_member(org, None).account_user_id == earlier.id
        assert later.id != earlier.id


def test_an_organization_with_no_active_owner_uses_no_account_budget(app):
    from app.ai.limits import AIUsageContext, owner_of_record_id

    with app.app_context():
        org = _make_org_with_owner("org-record-none")
        other, other_membership = _add_owner(org, "owner-record-suspended@example.com", datetime(2026, 2, 1, tzinfo=timezone.utc))
        creator_membership = (
            db.session.query(Membership).filter_by(organization_id=org.id, user_id=org.created_by_user_id).one()
        )
        creator_membership.status = MembershipStatus.INACTIVE
        other.status = UserStatus.SUSPENDED
        db.session.commit()

        assert owner_of_record_id(org) is None
        assert AIUsageContext.scheduled(org).account_user_id is None


def test_organizations_owned_of_record_by_one_account_share_its_account_budget(app):
    """Handing an organization to another account moves it into that
    account's budget: one account's organizations - created or handed
    over - all draw on the same bucket."""
    from app.ai.limits import AIBudgetExhaustedError, AIUsageContext, reserve_ai_call

    app.config["AI_CREATOR_MONTHLY_REQUEST_BUDGET"] = 2
    app.config["AI_WEEKLY_REPORT_RESERVED_PERCENT"] = 0
    with app.app_context():
        owner = User(name="Owner", email="owner-record-shared@example.com")
        owner.set_password("correct horse battery")
        db.session.add(owner)
        db.session.commit()
        own = _make_org_with_owner("org-record-own", creator=owner)
        handed = _make_org_with_owner("org-record-handed")
        handed_creator = db.session.query(Membership).filter_by(
            organization_id=handed.id, user_id=handed.created_by_user_id
        ).one()
        db.session.add(
            Membership(
                organization_id=handed.id, user_id=owner.id, role=MembershipRole.OWNER, status=MembershipStatus.ACTIVE
            )
        )
        handed_creator.status = MembershipStatus.INACTIVE
        db.session.commit()

        assert AIUsageContext.scheduled(handed).account_user_id == owner.id
        reserve_ai_call(AIUsageContext.scheduled(own), 1)
        reserve_ai_call(AIUsageContext.scheduled(handed), 1)
        with pytest.raises(AIBudgetExhaustedError) as exc_info:
            reserve_ai_call(AIUsageContext.scheduled(own), 1)
        assert exc_info.value.scope == "creator"


def test_run_weekly_report_for_organization_reports_on_one_organization(app, monkeypatch):
    """The unit the Celery sweep queues once per due organization."""
    from app.ai_reports.tasks import run_weekly_report_for_organization

    monkeypatch.setattr("app.ai.service.build_default_provider", lambda: _FakeProvider())
    with app.app_context():
        org = _make_org_with_owner("org-single-unit")
        quiet = _make_org_with_owner("org-single-quiet", active=False)

        result = run_weekly_report_for_organization(org.id, date(2025, 12, 29), date(2026, 1, 4))
        skipped = run_weekly_report_for_organization(quiet.id, date(2025, 12, 29), date(2026, 1, 4))
        missing = run_weekly_report_for_organization(uuid.uuid4(), date(2025, 12, 29), date(2026, 1, 4))

        assert result["status"] == "generated"
        assert skipped["detail"] == "no_activity"
        assert missing["detail"] == "not_found"


def test_plan_due_weekly_reports_lists_only_due_organizations(app):
    from app.ai_reports.tasks import plan_due_weekly_reports

    with app.app_context():
        due = _make_org_with_owner("org-plan-due")
        _make_org_with_owner("org-plan-not-due", "Asia/Tokyo")

        plan = plan_due_weekly_reports(now=datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc))

        assert [item["organization_id"] for item in plan] == [due.id]
        assert plan[0]["period_start"] == date(2025, 12, 29)
        assert plan[0]["period_end"] == date(2026, 1, 4)


def test_a_second_run_for_the_same_organization_and_week_skips_while_the_first_holds_the_lock(app, monkeypatch):
    """A double-fired Beat tick can't run two generations of one report
    at once."""
    from app.ai.limits import acquire_weekly_report_lock, release_ai_slots
    from app.ai_reports.tasks import run_weekly_report_for_organization

    monkeypatch.setattr("app.ai.service.build_default_provider", lambda: _FakeProvider())
    with app.app_context():
        org = _make_org_with_owner("org-weekly-lock")
        held = acquire_weekly_report_lock(org.id, date(2025, 12, 29))
        assert held is not None

        second = run_weekly_report_for_organization(org.id, date(2025, 12, 29), date(2026, 1, 4))
        assert second["status"] == "skipped"
        assert second["detail"] == "already_running"

        release_ai_slots(held)
        first = run_weekly_report_for_organization(org.id, date(2025, 12, 29), date(2026, 1, 4))
        assert first["status"] == "generated"
        assert acquire_weekly_report_lock(org.id, date(2025, 12, 29)) is not None
