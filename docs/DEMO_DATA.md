# Demo data (development only)

`flask seed-demo` creates one fictional organization, **Juniper Street Bakery**,
with the dataset in spec Section 16:

- 13 people: 1 Owner, 2 Managers, 1 Accountant, 1 Customer Support user and 8 Employees
- 4 departments
- 30 tasks across every status and priority, some of them overdue
- 12 customers and 20 customer requests across every status
- 15 invoices (3 draft, 3 sent, 3 partially paid, 4 paid in two instalments,
  1 overdue, 1 cancelled)
- the activity log and notifications those actions produce, spread over the
  last 30 days

It goes through the same services as the API, so totals, balances, history and
notifications follow the normal rules. It's built from a fixed seed, so every
run gives the same data.

## Run it

From `backend/`, against a development database:

```
flask --app wsgi seed-demo --password <choose one>
```

Without `--password` (or `DEMO_PASSWORD`), it generates a password and prints
it once. No demo password is stored in the repository.

It refuses to run with the production configuration, and if the demo accounts
already exist. To start over, use a fresh database.

## Accounts

Every account uses the password you chose.

| Role | Email |
| --- | --- |
| Owner | `owner@juniper-demo.example.com` |
| Manager | `manager1@juniper-demo.example.com`, `manager2@juniper-demo.example.com` |
| Accountant | `accountant@juniper-demo.example.com` |
| Customer Support | `support@juniper-demo.example.com` |
| Employee | `employee1@juniper-demo.example.com` to `employee8@juniper-demo.example.com` |

The names and addresses are fictional (`example.com` is reserved for
documentation). Never create these accounts on a production deployment.
