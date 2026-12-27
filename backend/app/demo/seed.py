"""F-20 (spec Section 16): fictional demo data for one organization.

`flask seed-demo` creates exactly:

- 1 Owner, 2 Managers, 1 Accountant, 1 Customer Support user, 8 Employees
- 4 departments
- 30 tasks in every status, priority and due-date situation (some overdue)
- 12 customers, 20 customer requests in every status
- 15 invoices across the lifecycle (draft, sent, partially paid, paid,
  overdue, cancelled) with full and partial payments
- the activity log and notifications those actions produce, spread over
  the last 30 days

Everything goes through the same services the API uses, so totals,
balances, histories, activity entries and notifications follow the real
rules (transitions, payment caps, no future payment dates). Randomness
comes from a fixed seed, so every run produces the same dataset.

Names, the organization and the `@juniper-demo.example.com` addresses are
fictional (`example.com` is reserved for documentation). No password is
stored in the code: the caller passes one, or a random one is generated
and printed once.

Refused when the app runs with the production config, and when any demo
account already exists, so it never mixes into, or duplicates, real data.
"""

import random
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app.authz.permissions import PermissionScope
from app.customer_requests.service import assign_request, create_request, update_request_status
from app.customers.service import create_customer
from app.departments.service import create_department
from app.employees.service import update_employee_profile
from app.extensions import db
from app.invoices.service import cancel_invoice, create_invoice, issue_invoice, refresh_overdue_invoices
from app.models import (
    ActivityLog,
    DiscountType,
    Membership,
    MembershipRole,
    MembershipStatus,
    Notification,
    RequestPriority,
    RequestStatus,
    TaskPriority,
    TaskStatus,
    User,
)
from app.organizations.service import create_organization
from app.payments.service import record_payment
from app.tasks.service import assign_task, create_task, create_task_comment, update_task_status

DEMO_DOMAIN = "juniper-demo.example.com"
DEMO_ORGANIZATION = "Juniper Street Bakery"
HISTORY_DAYS = 30

# (role, first name, last name, email local part, job title, department index)
PEOPLE = [
    (MembershipRole.OWNER, "Rosa", "Albright", "owner", "Founder", None),
    (MembershipRole.MANAGER, "Theo", "Marchetti", "manager1", "Head of Production", 0),
    (MembershipRole.MANAGER, "Inez", "Halvorsen", "manager2", "Head of Retail", 1),
    (MembershipRole.ACCOUNTANT, "Priya", "Danforth", "accountant", "Bookkeeper", 3),
    (MembershipRole.CUSTOMER_SUPPORT, "Callum", "Ferro", "support", "Customer Care Lead", 1),
    (MembershipRole.EMPLOYEE, "Ada", "Quill", "employee1", "Baker", 0),
    (MembershipRole.EMPLOYEE, "Bram", "Ostrowski", "employee2", "Baker", 0),
    (MembershipRole.EMPLOYEE, "Celia", "Moreau", "employee3", "Pastry Chef", 0),
    (MembershipRole.EMPLOYEE, "Dev", "Rathore", "employee4", "Counter Assistant", 1),
    (MembershipRole.EMPLOYEE, "Elsa", "Brandt", "employee5", "Counter Assistant", 1),
    (MembershipRole.EMPLOYEE, "Femi", "Okafor", "employee6", "Delivery Driver", 2),
    (MembershipRole.EMPLOYEE, "Gus", "Lindqvist", "employee7", "Delivery Driver", 2),
    (MembershipRole.EMPLOYEE, "Hana", "Sato", "employee8", "Stock Controller", 2),
]

DEPARTMENTS = [
    ("Production", "Bread, pastry and cake making."),
    ("Retail", "The shop counter and customer orders."),
    ("Logistics", "Deliveries, stock and suppliers."),
    ("Finance", "Invoicing, payments and payroll."),
]

CUSTOMERS = [
    ("Marlow Street Café", "Hugo Penn"),
    ("Thistle & Fern Deli", "Mira Kowal"),
    ("Old Mill Hotel", "Dorian Achebe"),
    ("Brightwater School", "Lena Fairfax"),
    ("Copperleaf Catering", "Sami Rahal"),
    ("Kestrel Coffee Co.", "June Talbot"),
    ("Harbourview Bistro", "Nils Ekdahl"),
    ("Greenhouse Market", "Ola Bianchi"),
    ("Riverside Care Home", "Tomas Ruiz"),
    ("Lantern Theatre Bar", "Wren Castillo"),
    ("Saffron Lane Grocer", "Ivo Petrov"),
    ("Northgate Offices", "Beatrix Oyelaran"),
]

TASK_TITLES = [
    "Order flour for next week", "Service the deck oven", "Update allergen labels", "Plan the spring menu",
    "Train new counter staff", "Count weekly stock", "Fix the walk-in fridge seal", "Prepare wedding cake tasting",
    "Renew food hygiene certificate", "Photograph new pastries", "Reconcile supplier invoices", "Schedule van MOT",
    "Deep-clean the proofing room", "Redesign the loyalty card", "Quote for school lunches", "Test sourdough starter",
    "Reorganise dry store", "Book pest control visit", "Update opening hours online", "Cost the new croissant",
    "Replace counter display lights", "Review delivery routes", "Draft holiday rota", "Order cake boxes",
    "Check fire extinguishers", "Prepare farmers' market stall", "Calibrate the scales", "Write staff handbook section",
    "Sample new butter supplier", "Archive last year's receipts",
]

# Final status for each of the 30 tasks, in order.
TASK_STATUSES = (
    [TaskStatus.TODO] * 8
    + [TaskStatus.IN_PROGRESS] * 7
    + [TaskStatus.UNDER_REVIEW] * 5
    + [TaskStatus.COMPLETED] * 7
    + [TaskStatus.CANCELLED] * 3
)
_TASK_PATH = {
    TaskStatus.TODO: [],
    TaskStatus.IN_PROGRESS: [TaskStatus.IN_PROGRESS],
    TaskStatus.UNDER_REVIEW: [TaskStatus.IN_PROGRESS, TaskStatus.UNDER_REVIEW],
    TaskStatus.COMPLETED: [TaskStatus.IN_PROGRESS, TaskStatus.UNDER_REVIEW, TaskStatus.COMPLETED],
    TaskStatus.CANCELLED: [TaskStatus.CANCELLED],
}

REQUEST_TITLES = [
    "Change to standing order", "Late delivery complaint", "Gluten-free options", "Invoice copy needed",
    "Birthday cake enquiry", "Wrong item delivered", "Bulk discount question", "Allergen information request",
    "Cancel Friday delivery", "New wholesale account", "Damaged packaging", "Catering for 80 guests",
    "Update delivery address", "Feedback on rye loaf", "Sample box request", "Payment terms query",
    "Missing receipt", "Holiday opening hours", "Recurring order setup", "Vegan pastry range",
]
# Final status for each of the 20 requests, in order.
REQUEST_STATUSES = (
    [RequestStatus.NEW] * 4
    + [RequestStatus.ASSIGNED] * 4
    + [RequestStatus.IN_PROGRESS] * 4
    + [RequestStatus.WAITING_FOR_CUSTOMER] * 3
    + [RequestStatus.RESOLVED] * 3
    + [RequestStatus.CLOSED] * 2
)
_REQUEST_PATH = {
    RequestStatus.NEW: [],
    RequestStatus.ASSIGNED: [],  # assigning moves it to assigned
    RequestStatus.IN_PROGRESS: [RequestStatus.IN_PROGRESS],
    RequestStatus.WAITING_FOR_CUSTOMER: [RequestStatus.IN_PROGRESS, RequestStatus.WAITING_FOR_CUSTOMER],
    RequestStatus.RESOLVED: [RequestStatus.IN_PROGRESS, RequestStatus.RESOLVED],
    RequestStatus.CLOSED: [RequestStatus.IN_PROGRESS, RequestStatus.RESOLVED, RequestStatus.CLOSED],
}

# The 15 invoices' lifecycle states, in order.
INVOICE_STATES = ["draft"] * 3 + ["sent"] * 3 + ["partially_paid"] * 3 + ["paid"] * 4 + ["overdue"] + ["cancelled"]
LINE_ITEMS = [
    ("Sourdough loaves", "4.50"), ("Croissants (dozen)", "18.00"), ("Celebration cake", "65.00"),
    ("Wholesale rye loaves", "3.80"), ("Pastry platter", "42.00"), ("Delivery charge", "12.00"),
]


class DemoSeedRefused(Exception):
    """Raised before anything is written."""


def demo_email(local_part: str) -> str:
    return f"{local_part}@{DEMO_DOMAIN}"


def check_can_seed(env_name: str) -> None:
    if env_name == "production":
        raise DemoSeedRefused("Refusing to create demo data with the production configuration.")
    emails = [demo_email(person[3]) for person in PEOPLE]
    if db.session.query(User.id).filter(User.email.in_(emails)).first() is not None:
        raise DemoSeedRefused(
            f"Demo accounts (@{DEMO_DOMAIN}) already exist. The demo organization is created once; "
            "use a fresh database to create it again."
        )


def _spread_history(organization_id: uuid.UUID, now: datetime) -> None:
    """Spread this organization's activity entries and notifications over
    the last HISTORY_DAYS days, keeping their order, so the demo shows a
    history rather than one burst at seeding time. Demo rows only."""
    start = now - timedelta(days=HISTORY_DAYS)
    for model in (ActivityLog, Notification):
        rows = (
            db.session.query(model)
            .filter(model.organization_id == organization_id)
            .order_by(model.created_at, model.id)
            .all()
        )
        if not rows:
            continue
        step = (now - timedelta(hours=1) - start) / len(rows)
        for index, row in enumerate(rows):
            row.created_at = start + step * index
    db.session.commit()


def seed_demo(env_name: str, password: str) -> dict:
    """Creates the demo organization. Returns a summary with the accounts."""
    check_can_seed(env_name)
    rng = random.Random(16)
    today = date.today()

    # --- people -----------------------------------------------------------
    users = []
    for role, first, last, local, _title, _dept in PEOPLE:
        user = User(name=f"{first} {last}", email=demo_email(local))
        user.set_password(password)
        user.email_verified_at = datetime.now(timezone.utc)
        db.session.add(user)
        users.append(user)
    db.session.commit()

    owner_user = users[0]
    organization = create_organization(owner_user, DEMO_ORGANIZATION, currency="USD", timezone="UTC")
    org_id = organization.id
    owner = db.session.query(Membership).filter_by(organization_id=org_id, user_id=owner_user.id).one()

    members = [owner]
    for (role, *_rest), user in zip(PEOPLE[1:], users[1:]):
        membership = Membership(organization_id=org_id, user_id=user.id, role=role, status=MembershipStatus.ACTIVE)
        db.session.add(membership)
        members.append(membership)
    db.session.commit()
    managers = [m for m in members if m.role == MembershipRole.MANAGER]
    accountant = next(m for m in members if m.role == MembershipRole.ACCOUNTANT)
    support = next(m for m in members if m.role == MembershipRole.CUSTOMER_SUPPORT)
    employees = [m for m in members if m.role == MembershipRole.EMPLOYEE]

    # --- departments and profiles ----------------------------------------
    department_managers = [managers[0], managers[1], managers[0], owner]
    departments = [
        create_department(org_id, name=name, description=description, manager_membership_id=manager.id)
        for (name, description), manager in zip(DEPARTMENTS, department_managers)
    ]
    for (_role, _first, _last, _local, title, dept), membership in zip(PEOPLE, members):
        fields = {"job_title": title}
        if dept is not None:
            fields["department_id"] = departments[dept].id
        update_employee_profile(org_id, membership.id, fields, actor_membership_id=owner.id)
    db.session.commit()

    # --- tasks ------------------------------------------------------------
    priorities = list(TaskPriority)
    for index, (title, final) in enumerate(zip(TASK_TITLES, TASK_STATUSES)):
        creator = managers[index % 2]
        due = today + timedelta(days=rng.randint(-10, 21))
        if final in (TaskStatus.TODO, TaskStatus.IN_PROGRESS) and index % 4 == 0:
            due = today - timedelta(days=rng.randint(1, 6))  # some open work is overdue
        task = create_task(
            org_id,
            creator.id,
            title=title,
            description=f"{title}. Created for the demo organization.",
            priority=priorities[index % len(priorities)],
            department_id=departments[index % 3].id,
            start_date=due - timedelta(days=rng.randint(2, 10)),
            due_date=due,
            estimated_hours=Decimal(rng.choice(["1.5", "2", "4", "6", "8"])),
        )
        if index % 10 != 9:  # a few tasks stay unassigned
            assignee = employees[index % len(employees)]
            assign_task(org_id, task.id, actor_membership_id=creator.id, assignee_membership_id=assignee.id)
            if index % 3 == 0:
                create_task_comment(
                    org_id,
                    task.id,
                    scope=PermissionScope.FULL,
                    caller_membership_id=creator.id,
                    author_membership_id=creator.id,
                    body="Please keep me posted on this one.",
                )
        for status in _TASK_PATH[final]:
            update_task_status(
                org_id,
                task.id,
                scope=PermissionScope.FULL,
                caller_membership_id=creator.id,
                actor_membership_id=creator.id,
                new_status=status,
            )

    # --- customers and requests -------------------------------------------
    customers = [
        create_customer(
            org_id,
            name=name,
            email=f"{contact.split()[0].lower()}@{name.split()[0].lower().strip('&')}.example.com",
            phone=f"+1 555 01{index:02d}",
            company=name,
            address=f"{10 + index} Market Row, Springfield",
            notes=f"Main contact: {contact}.",
        )
        for index, (name, contact) in enumerate(CUSTOMERS)
    ]
    request_priorities = list(RequestPriority)
    handlers = [support, support, employees[3], employees[4]]
    for index, (title, final) in enumerate(zip(REQUEST_TITLES, REQUEST_STATUSES)):
        request = create_request(
            org_id,
            support.id,
            scope=PermissionScope.FULL,
            customer_id=customers[index % len(customers)].id,
            title=title,
            description=f"{title} from {CUSTOMERS[index % len(CUSTOMERS)][1]}.",
            category=rng.choice(["Orders", "Delivery", "Billing", "Product"]),
            priority=request_priorities[index % len(request_priorities)],
            due_date=today + timedelta(days=rng.randint(-3, 14)),
        )
        if final == RequestStatus.NEW:
            continue
        handler = handlers[index % len(handlers)]
        assign_request(
            org_id, request.id, scope=PermissionScope.FULL, actor_membership_id=managers[1].id,
            assignee_membership_id=handler.id,
        )
        for status in _REQUEST_PATH[final]:
            update_request_status(
                org_id,
                request.id,
                scope=PermissionScope.FULL,
                caller_membership_id=managers[1].id,
                actor_membership_id=managers[1].id,
                new_status=status,
                resolution_notes="Sorted with the customer by phone." if status == RequestStatus.RESOLVED else None,
            )

    # --- invoices and payments --------------------------------------------
    for index, state in enumerate(INVOICE_STATES):
        issue = today - timedelta(days=rng.randint(20, 45)) if state == "overdue" else today - timedelta(days=rng.randint(1, 15))
        due = issue + timedelta(days=14) if state == "overdue" else today + timedelta(days=rng.randint(5, 30))
        items = [
            {
                "description": description,
                "quantity": Decimal(rng.randint(2, 40)),
                "unit_price": Decimal(price),
                "tax_rate": Decimal("8.00"),
            }
            for description, price in rng.sample(LINE_ITEMS, k=rng.randint(1, 3))
        ]
        invoice = create_invoice(
            org_id,
            accountant.id,
            customer_id=customers[index % len(customers)].id,
            currency="USD",
            issue_date=issue,
            due_date=due,
            notes="Thank you for your business.",
            payment_terms="Net 14",
            discount_type=DiscountType.FLAT,
            discount_value=Decimal("0.00"),
            line_items=items,
        )
        if state == "draft":
            continue
        issue_invoice(org_id, invoice.id)
        if state == "cancelled":
            cancel_invoice(org_id, invoice.id)
            continue
        payments = []
        if state == "partially_paid":
            payments = [(invoice.total * Decimal("0.4")).quantize(Decimal("0.01"))]
        elif state == "paid":
            first = (invoice.total / 2).quantize(Decimal("0.01"))
            payments = [first, invoice.total - first]  # paid in two instalments
        for number, amount in enumerate(payments):
            record_payment(
                org_id,
                invoice.id,
                accountant.id,
                amount=amount,
                payment_date=issue + timedelta(days=number),
                method=["bank_transfer", "card"][number % 2],
                reference=f"DEMO-{index + 1:02d}-{number + 1}",
                notes=None,
                idempotency_key=f"demo-{invoice.id}-{number}",
            )
    refresh_overdue_invoices(org_id, organization.timezone)

    _spread_history(org_id, datetime.now(timezone.utc))
    return {
        "organization_id": org_id,
        "organization": DEMO_ORGANIZATION,
        "accounts": [(role.value, demo_email(local)) for role, _f, _l, local, _t, _d in PEOPLE],
    }

