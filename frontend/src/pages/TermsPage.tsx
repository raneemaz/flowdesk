import { Link } from "react-router-dom";

import { ContactEmail, LegalDocument, type LegalSection } from "@/features/legal/LegalDocument";
import { LEGAL_UPDATED } from "@/features/legal/legal";

const SECTIONS: LegalSection[] = [
  {
    id: "agreement",
    heading: "Agreeing to these terms",
    body: (
      <>
        <p>
          These terms are an agreement between you and FlowDesk (“we”, “us”) for your use of the FlowDesk service. By
          creating an account or using FlowDesk you accept them. If you use FlowDesk for a business, you confirm you are
          allowed to accept these terms for it.
        </p>
        <p>
          How we handle personal data is explained in our <Link to="/privacy">Privacy Policy</Link>, which is part of
          these terms.
        </p>
      </>
    ),
  },
  {
    id: "accounts",
    heading: "Your account",
    body: (
      <ul>
        <li>You must be at least 16 and give accurate account details.</li>
        <li>
          Keep your password secret and tell us at <ContactEmail subject="FlowDesk question" /> if you think someone else has used your account.
          You are responsible for what happens under your account.
        </li>
        <li>One person per account: don’t share sign-ins.</li>
      </ul>
    ),
  },
  {
    id: "organizations",
    heading: "Organizations and roles",
    body: (
      <p>
        The person who creates an organization becomes its owner. Owners and managers decide who joins, which role each
        member has, and what members can see and do. They can change roles or remove access at any time. If you join an
        organization, its owner controls the workspace content, including what you add to it.
      </p>
    ),
  },
  {
    id: "your-content",
    heading: "Your content",
    body: (
      <>
        <p>
          You and your organization own everything you put into FlowDesk. You give us permission to store, process and
          display it only as needed to run the service for you, including sending it to our service providers as our
          Privacy Policy describes.
        </p>
        <p>
          You are responsible for having the right to add the content you add, including your customers’ and
          employees’ personal data, and for telling them about it where the law requires.
        </p>
      </>
    ),
  },
  {
    id: "acceptable-use",
    heading: "Acceptable use",
    body: (
      <>
        <p>Don’t use FlowDesk to:</p>
        <ul>
          <li>break the law or infringe anyone’s rights;</li>
          <li>store or send malware, spam or content that is abusive or harmful;</li>
          <li>try to access other organizations’ data, other accounts, or parts of the service you weren’t given;</li>
          <li>
            probe, scan or test the service’s security without our written permission, or get around rate limits, bot
            checks or other protections;
          </li>
          <li>overload the service, or automate sign-ups or heavy use of the AI features.</li>
        </ul>
      </>
    ),
  },
  {
    id: "ai-and-figures",
    heading: "AI features, invoices and figures",
    body: (
      <>
        <p>
          AI reports and the AI assistant are generated automatically and can be incomplete or wrong. Check anything
          important against your own records before you rely on it. Use of the AI features is limited per account to
          keep the service fair and available.
        </p>
        <p>
          FlowDesk helps you prepare invoices and track payments, but you are responsible for their accuracy and for
          meeting your own tax, accounting and legal obligations. FlowDesk is not accounting, tax or legal advice.
        </p>
      </>
    ),
  },
  {
    id: "availability",
    heading: "Availability and changes",
    body: (
      <p>
        We work to keep FlowDesk running and your data safe, but we don’t promise it will always be available or free
        of errors, and we may change, add or remove features. We will give reasonable notice of changes that
        significantly affect how you use FlowDesk. Keep your own copies of information you can’t afford to lose.
      </p>
    ),
  },
  {
    id: "price",
    heading: "Price",
    body: (
      <p>
        FlowDesk is currently free. If we introduce paid plans, we will tell you in advance, and nothing will be
        charged unless you choose a paid plan.
      </p>
    ),
  },
  {
    id: "ending",
    heading: "Suspension and ending your account",
    body: (
      <>
        <p>
          You can stop using FlowDesk at any time, and ask us to delete your account at <ContactEmail subject="FlowDesk question" />. We may suspend or
          close an account that breaks these terms, or where we must to protect the service, other users, or to follow
          the law. Where reasonable we will tell you first and give you a chance to export your data.
        </p>
        <p>
          When an account or workspace is deleted, we delete its data as our Privacy Policy describes.
        </p>
      </>
    ),
  },
  {
    id: "disclaimers",
    heading: "Disclaimers and liability",
    body: (
      <>
        <p>
          FlowDesk is provided “as is” and “as available”. To the extent the law allows, we disclaim all warranties not
          set out in these terms, including fitness for a particular purpose.
        </p>
        <p>
          To the extent the law allows, we are not liable for indirect or consequential losses, or for lost profits,
          revenue or data. Nothing in these terms limits liability that cannot be limited by law, such as for fraud, or
          for death or personal injury caused by negligence, and nothing here affects your rights as a consumer.
        </p>
      </>
    ),
  },
  {
    id: "changes",
    heading: "Changes to these terms",
    body: (
      <p>
        We may update these terms. We will change the date at the top and, for significant changes, tell signed-in users
        in FlowDesk before they take effect. If you keep using FlowDesk after that, the new terms apply; if you don’t
        agree, you can stop using it and ask us to delete your account.
      </p>
    ),
  },
  {
    id: "contact",
    heading: "Contact",
    body: (
      <p>
        Questions about these terms: <ContactEmail subject="FlowDesk question" />.
      </p>
    ),
  },
];

export function TermsPage() {
  return (
    <LegalDocument
      title="Terms of Service"
      updated={LEGAL_UPDATED}
      intro={<p>These terms explain the rules for using FlowDesk, what you can expect from us, and what we expect from you.</p>}
      sections={SECTIONS}
      other={{ to: "/privacy", label: "Privacy Policy" }}
    />
  );
}
