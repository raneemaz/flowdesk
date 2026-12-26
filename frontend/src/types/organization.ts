// Mirrors backend/openapi.yaml's OrganizationPublic/MembershipPublic
// schemas exactly (Organization.to_public_dict / Membership.to_public_dict).
export interface OrganizationPublic {
  id: string;
  name: string;
  slug: string;
  /** API path of the uploaded logo image (with a content-hash version),
   * or null. Never an external URL - pass it through `apiUrl`. */
  logo: string | null;
  /** A logo link set before logos were uploaded. Read-only, never shown
   * as an image or used on invoices; cleared by uploading/removing a logo.
   * Optional only so older fixtures still type-check. */
  legacy_logo_url?: string | null;
  email: string | null;
  phone: string | null;
  address: string | null;
  currency: string;
  timezone: string;
  date_format: string | null;
  created_at: string;
}

export type MembershipRole = "owner" | "manager" | "employee" | "accountant" | "customer_support";
export type MembershipStatus = "active" | "inactive" | "suspended";

export interface MembershipPublic {
  /** The viewer's own membership id in this organization. Optional only so
   * older fixtures/tests that predate it still type-check. */
  membership_id?: string;
  organization: OrganizationPublic;
  role: MembershipRole;
  status: MembershipStatus;
  joined_at: string;
}
