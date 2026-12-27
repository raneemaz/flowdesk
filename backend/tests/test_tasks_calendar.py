"""F-02: the task calendar endpoint. The calendar used to load the first
100 tasks of the visible range and draw only those, so in a busy month
most tasks silently vanished. This endpoint returns, for every day in
the range that has tasks, the full count plus the first few tasks, so the
calendar can say "+N more"."""

import uuid
from datetime import date

import pytest

from app.extensions import db
from app.models import Membership, MembershipRole, MembershipStatus, Organization, Task, TaskPriority, User

PREVIEW = 3


@pytest.fixture(autouse=True)
def _clean(app):
    yield
    with app.app_context():
        db.session.query(Task).delete()
        db.session.query(Membership).delete()
        db.session.query(Organization).delete()
        db.session.query(User).delete()
        db.session.commit()


def _login(client, email, password="correct horse battery"):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password}).get_json()["data"]["csrf_token"]


def _register_and_login(client, email, name="Test User", password="correct horse battery"):
    client.post("/api/v1/auth/register", json={"name": name, "email": email, "password": password})
    return _login(client, email, password)


def _create_org(client, csrf_token, name="Org One"):
    return client.post("/api/v1/organizations", json={"name": name}, headers={"X-CSRF-Token": csrf_token}).get_json()[
        "data"
    ]


def _membership_id(app, org_id, email):
    with app.app_context():
        user = db.session.query(User).filter_by(email=email).one()
        return str(db.session.query(Membership).filter_by(user_id=user.id, organization_id=org_id).one().id)


def _give_role(app, org_id, email, role):
    with app.app_context():
        user = db.session.query(User).filter_by(email=email).one()
        membership = Membership(organization_id=org_id, user_id=user.id, role=role, status=MembershipStatus.ACTIVE)
        db.session.add(membership)
        db.session.commit()
        return str(membership.id)


def _bulk_tasks(app, org_id, creator_id, due, count, **kwargs):
    with app.app_context():
        db.session.add_all(
            [
                Task(
                    organization_id=uuid.UUID(org_id),
                    creator_membership_id=uuid.UUID(creator_id),
                    title=f"{kwargs.get('prefix', 'Task')} {i}",
                    due_date=due,
                    priority=kwargs.get("priority", TaskPriority.MEDIUM),
                    assignee_membership_id=kwargs.get("assignee"),
                )
                for i in range(count)
            ]
        )
        db.session.commit()


def _calendar(client, org_id, **params):
    return client.get(f"/api/v1/organizations/{org_id}/tasks/calendar", query_string=params)


def _owner_org(client, app, email="owner@example.com"):
    csrf = _register_and_login(client, email)
    org = _create_org(client, csrf)
    return org, _membership_id(app, org["id"], email)


def test_a_day_with_150_tasks_reports_all_150_and_previews_a_few(client, app):
    org, owner_id = _owner_org(client, app)
    _bulk_tasks(app, org["id"], owner_id, date(2026, 12, 15), 150)

    response = _calendar(client, org["id"], due_date_from="2026-12-01", due_date_to="2026-12-31")

    assert response.status_code == 200
    days = response.get_json()["data"]
    assert len(days) == 1
    assert days[0]["date"] == "2026-12-15"
    assert days[0]["total"] == 150
    assert len(days[0]["tasks"]) == PREVIEW
    assert response.get_json()["meta"]["preview_limit"] == PREVIEW


def test_every_task_in_a_busy_month_is_counted(client, app):
    """150 tasks spread over a month: the per-day totals add up to 150,
    which the old first-100 load could never show."""
    org, owner_id = _owner_org(client, app)
    for day in range(1, 31):
        _bulk_tasks(app, org["id"], owner_id, date(2026, 12, day), 5)

    days = _calendar(client, org["id"], due_date_from="2026-12-01", due_date_to="2026-12-31").get_json()["data"]

    assert [d["date"] for d in days] == [f"2026-12-{day:02d}" for day in range(1, 31)]
    assert sum(d["total"] for d in days) == 150


def test_days_are_bounded_by_the_range_and_empty_days_are_left_out(client, app):
    org, owner_id = _owner_org(client, app)
    _bulk_tasks(app, org["id"], owner_id, date(2026, 11, 30), 2)
    _bulk_tasks(app, org["id"], owner_id, date(2026, 12, 2), 1)
    _bulk_tasks(app, org["id"], owner_id, date(2027, 1, 1), 2)

    days = _calendar(client, org["id"], due_date_from="2026-12-01", due_date_to="2026-12-31").get_json()["data"]

    assert days == [{"date": "2026-12-02", "total": 1, "tasks": days[0]["tasks"]}]


def test_the_preview_shows_the_most_urgent_tasks_first(client, app):
    org, owner_id = _owner_org(client, app)
    _bulk_tasks(app, org["id"], owner_id, date(2026, 12, 10), 5, prefix="Low", priority=TaskPriority.LOW)
    _bulk_tasks(app, org["id"], owner_id, date(2026, 12, 10), 1, prefix="Urgent", priority=TaskPriority.URGENT)
    _bulk_tasks(app, org["id"], owner_id, date(2026, 12, 10), 1, prefix="High", priority=TaskPriority.HIGH)

    day = _calendar(client, org["id"], due_date_from="2026-12-10", due_date_to="2026-12-10").get_json()["data"][0]

    assert [t["priority"] for t in day["tasks"]] == ["urgent", "high", "low"]
    assert day["total"] == 7


def test_an_employee_only_counts_their_own_tasks(client, app):
    org, owner_id = _owner_org(client, app)
    _register_and_login(client, "employee@example.com", name="Employee")
    employee_id = _give_role(app, org["id"], "employee@example.com", MembershipRole.EMPLOYEE)
    _bulk_tasks(app, org["id"], owner_id, date(2026, 12, 5), 4)
    _bulk_tasks(app, org["id"], owner_id, date(2026, 12, 5), 2, assignee=uuid.UUID(employee_id))
    _login(client, "employee@example.com")

    days = _calendar(client, org["id"], due_date_from="2026-12-01", due_date_to="2026-12-31").get_json()["data"]

    assert [(d["date"], d["total"]) for d in days] == [("2026-12-05", 2)]
    assert all(t["assignee_membership_id"] == employee_id for t in days[0]["tasks"])


def test_another_organizations_tasks_are_not_counted(client, app):
    org, owner_id = _owner_org(client, app)
    other_org, other_owner = _owner_org(client, app, email="other@example.com")
    _bulk_tasks(app, other_org["id"], other_owner, date(2026, 12, 5), 3)
    _login(client, "owner@example.com")

    assert _calendar(client, org["id"], due_date_from="2026-12-01", due_date_to="2026-12-31").get_json()["data"] == []
    assert _calendar(client, other_org["id"], due_date_from="2026-12-01", due_date_to="2026-12-31").status_code == 404


@pytest.mark.parametrize(
    "params, field",
    [
        ({}, "due_date_from"),
        ({"due_date_from": "2026-12-01"}, "due_date_to"),
        ({"due_date_from": "2026-12-31", "due_date_to": "2026-12-01"}, None),
        ({"due_date_from": "2026-01-01", "due_date_to": "2026-12-31"}, None),
        ({"due_date_from": "2026-12-01", "due_date_to": "2026-12-31", "page": "2"}, "page"),
    ],
)
def test_bad_ranges_are_refused(client, app, params, field):
    org, _owner_id = _owner_org(client, app)

    response = _calendar(client, org["id"], **params)

    assert response.status_code == 422
    if field:
        assert field in response.get_json()["error"]["details"]


def test_a_42_day_month_grid_is_accepted(client, app):
    org, _owner_id = _owner_org(client, app)

    response = _calendar(client, org["id"], due_date_from="2026-11-29", due_date_to="2027-01-09")

    assert response.status_code == 200


def test_unauthenticated_gets_401(client):
    response = client.get(
        "/api/v1/organizations/00000000-0000-0000-0000-000000000000/tasks/calendar",
        query_string={"due_date_from": "2026-12-01", "due_date_to": "2026-12-31"},
    )
    assert response.status_code == 401
