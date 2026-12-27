import { ContactEmail, LegalDocument, type LegalSection } from "@/features/legal/LegalDocument";
import { LEGAL_UPDATED } from "@/features/legal/legal";

// Written to describe what FlowDesk actually does (see the backend and
// frontend code it names) - update it whenever data collection, storage
// or a third-party service changes.
const SECTIONS: LegalSection[] = [
  {
    id: "who-we-are",
    heading: "Who we are and our role",
    body: (
      <>
        <p>
          FlowDesk is a workspace for running a business: tasks, customer requests, invoices, payments and a team in
          one place. In this policy “FlowDesk”, “we” and “us” mean the operator of the FlowDesk service.
        </p>
        <p>We handle personal data in two different roles:</p>
        <ul>
          <li>
            <strong>As controller</strong> for your FlowDesk account (your name, email and password) and for the data
            we need to run and secure the service.
          </li>
          <li>
            <strong>As processor</strong> for everything an organization puts into FlowDesk: its customers, requests,
            tasks, invoices, payments and employee details. The organization that owns the workspace is the controller
            of that data and decides what goes in. If you are one of that organization’s customers or employees, please
            contact the organization first; we will help them answer your request.
          </li>
        </ul>
      </>
    ),
  },
  {
    id: "what-we-collect",
    heading: "What we collect",
    body: (
      <>
        <ul>
          <li>
            <strong>Account details:</strong> your name and email address, and your password. We never store the
            password itself, only a one-way Argon2 hash of it.
          </li>
          <li>
            <strong>Workspace content:</strong> what you and your colleagues enter, such as organization details,
            departments and roles, employee profiles, tasks, comments, customer records and contact details, customer
            requests, invoices and payments.
          </li>
          <li>
            <strong>Activity records:</strong> who did what and when inside an organization (for example “created an
            invoice”), shown on the Activity page, plus in-app notifications.
          </li>
          <li>
            <strong>Security data:</strong> your IP address and request details when you sign in or sign up, used for
            rate limiting and for the Cloudflare Turnstile bot check.
          </li>
          <li>
            <strong>Usage statistics:</strong> privacy-friendly page-view counts from Cloudflare Web Analytics, which
            uses no cookies and does not identify you.
          </li>
        </ul>
        <p>We do not collect payment card details. FlowDesk records payments you receive; it does not take payments.</p>
      </>
    ),
  },
  {
    id: "how-we-use",
    heading: "How we use it, and our legal bases",
    body: (
      <ul>
        <li>
          <strong>To provide FlowDesk</strong>: create and run your account, show your workspace to the people your
          organization has given access, and send invitation emails. Basis: performing our contract with you.
        </li>
        <li>
          <strong>To keep FlowDesk secure</strong>: rate-limit sign-in attempts, block bots, keep an audit trail and
          investigate abuse. Basis: our legitimate interest in protecting the service and its users.
        </li>
        <li>
          <strong>To run AI features you ask for</strong>: AI reports and the AI assistant (see section 4). Basis:
          performing our contract, at the request of a user in your organization.
        </li>
        <li>
          <strong>To understand overall use</strong> of the site through anonymous page-view counts. Basis: legitimate
          interest.
        </li>
        <li>
          <strong>To meet legal obligations</strong>, such as answering lawful requests from authorities. Basis: legal
          obligation.
        </li>
      </ul>
    ),
  },
  {
    id: "ai-features",
    heading: "AI features",
    body: (
      <>
        <p>
          When someone in your organization generates an AI report, asks the AI assistant a question, or receives the
          weekly AI summary, FlowDesk sends Anthropic (the provider of the Claude models) the question and the
          organization’s summary figures it needs to answer, such as task counts, invoice totals and per-employee task
          statistics. It only sends what the person asking is already allowed to see.
        </p>
        <p>
          The AI can only read; it cannot change or delete anything in FlowDesk. Anthropic processes this data for us
          as a service provider and, under its commercial terms, does not use it to train its models.
        </p>
      </>
    ),
  },
  {
    id: "sharing",
    heading: "Who we share it with",
    body: (
      <>
        <p>We do not sell personal data or use it for advertising. We share it only with service providers that run FlowDesk for us:</p>
        <ul>
          <li>Render: hosts the FlowDesk servers and database.</li>
          <li>Vercel: hosts the FlowDesk website.</li>
          <li>Cloudflare: the Turnstile bot check and Web Analytics.</li>
          <li>Anthropic: the AI features described in section 4.</li>
          <li>Our email delivery provider: sends invitation emails.</li>
        </ul>
        <p>
          Inside an organization, what each member can see depends on the role the organization gives them. We may
          also disclose data if the law requires it, or to protect the rights and safety of our users or the public.
        </p>
      </>
    ),
  },
  {
    id: "transfers",
    heading: "International transfers",
    body: (
      <p>
        Our providers may process data outside your country, including in the United States. Where data from the
        European Economic Area, the UK or Switzerland is transferred, we rely on the safeguards the law provides, such
        as the European Commission’s Standard Contractual Clauses in our providers’ terms.
      </p>
    ),
  },
  {
    id: "cookies",
    heading: "Cookies and browser storage",
    body: (
      <>
        <p>FlowDesk uses only what it needs to work. There are no advertising or tracking cookies.</p>
        <ul>
          <li>
            <strong>Session cookie:</strong> keeps you signed in. It is strictly necessary and expires after 7 days, or
            when you log out.
          </li>
          <li>
            <strong>Session storage:</strong> a security token that protects your requests from forgery. It is cleared
            when you close the tab.
          </li>
          <li>
            <strong>Local storage:</strong> your interface preferences, such as the last organization you opened and
            whether the sidebar is collapsed.
          </li>
        </ul>
        <p>The Turnstile bot check runs on sign-in and sign-up pages to tell people from bots.</p>
      </>
    ),
  },
  {
    id: "retention",
    heading: "How long we keep it",
    body: (
      <ul>
        <li>Account details: for as long as your account exists.</li>
        <li>
          Workspace content: until the organization deletes it or asks us to delete its workspace. Deleting a task or
          customer request in FlowDesk removes it permanently, but the activity record keeps an entry saying who
          deleted it and when, including its title.
        </li>
        <li>Activity records: for the life of the organization, as its audit trail.</li>
        <li>Sign-in sessions: up to 7 days.</li>
        <li>Deleted data may remain in backups until those backups expire.</li>
      </ul>
    ),
  },
  {
    id: "security",
    heading: "How we protect it",
    body: (
      <p>
        All traffic is encrypted with HTTPS. Passwords are hashed with Argon2. Every request is checked against the
        organization and role it belongs to, so one organization can never see another’s data. Sign-in is rate-limited
        and protected by a bot check, and changing your password signs out your other devices. No system is perfectly
        secure, but we work to protect your data and will tell you and the authorities about a breach where the law
        requires it.
      </p>
    ),
  },
  {
    id: "your-rights",
    heading: "Your rights",
    body: (
      <>
        <p>Depending on where you live, you have the right to:</p>
        <ul>
          <li>access the personal data we hold about you and get a copy of it;</li>
          <li>correct it (you can change your name yourself in Settings › My account);</li>
          <li>have it deleted;</li>
          <li>restrict or object to how we use it;</li>
          <li>receive it in a portable format.</li>
        </ul>
        <p>
          To use these rights, email <ContactEmail />. We will reply within one month. If your data is in an
          organization’s workspace, we may pass your request to that organization, since they control that data. You
          can also complain to your local data protection authority.
        </p>
      </>
    ),
  },
  {
    id: "children",
    heading: "Children",
    body: <p>FlowDesk is a business tool and is not meant for anyone under 16. We do not knowingly collect their data.</p>,
  },
  {
    id: "changes",
    heading: "Changes to this policy",
    body: (
      <p>
        If we change this policy, we will update the date at the top. If a change is significant, we will tell signed-in
        users in FlowDesk before it takes effect.
      </p>
    ),
  },
  {
    id: "contact",
    heading: "Contact",
    body: (
      <p>
        Questions about this policy or your data: <ContactEmail />.
      </p>
    ),
  },
];

export function PrivacyPolicyPage() {
  return (
    <LegalDocument
      title="Privacy Policy"
      updated={LEGAL_UPDATED}
      intro={
        <p>
          This policy explains what personal data FlowDesk collects, why, who it is shared with, and the choices and
          rights you have.
        </p>
      }
      sections={SECTIONS}
      other={{ to: "/terms", label: "Terms of Service" }}
    />
  );
}
