import { apiFetch } from "@/api/client";
import type { UserPublic } from "@/types/user";

// Email-first sign-up: only the address. The name and password are
// chosen on the /verify-email page, by whoever opens the emailed link.
export interface RegisterInput {
  email: string;
  /** Cloudflare Turnstile token, when the bot check is enabled. */
  turnstile_token?: string;
}

export interface LoginInput {
  email: string;
  password: string;
  turnstile_token?: string;
}

export interface LoginResult {
  user: UserPublic;
  csrf_token: string;
}

export interface VerifyEmailInput {
  /** The token from the emailed link (the /verify-email URL fragment). */
  token: string;
  /** The new account's name and password, chosen now. */
  name: string;
  password: string;
}

export interface ResendVerificationInput {
  email: string;
  turnstile_token?: string;
}

export interface RequestPasswordResetInput {
  email: string;
  turnstile_token?: string;
}

export interface ResetPasswordInput {
  /** The token from the emailed link (the /reset-password URL fragment). */
  token: string;
  new_password: string;
}

// Register never creates a usable account by itself (email verification
// is required, docs/API.md): it always answers the same 202 "check your
// email" with no data, whether or not the address already has an
// account, and never starts a session. No request/response field here
// duplicates backend validation (e.g. password length) beyond what's
// needed for the request body's shape; the backend remains the source
// of truth and its error messages are surfaced as-is on failure.
export function register(input: RegisterInput): Promise<null> {
  return apiFetch<null>("/auth/register", { method: "POST", body: input });
}

/** Confirms a sign-up from its emailed link and creates the account with the chosen name and password. */
export function verifyEmail(input: VerifyEmailInput): Promise<{ email: string }> {
  return apiFetch<{ email: string }>("/auth/verify-email", { method: "POST", body: input });
}

/**
 * The address a still-usable confirmation link is for, so the page can show
 * it before anything is set. Rejects with INVALID_VERIFICATION_LINK otherwise.
 */
export function lookupVerificationLink(input: { token: string }): Promise<{ email: string }> {
  return apiFetch<{ email: string }>("/auth/verify-email/lookup", { method: "POST", body: input });
}

/** Re-sends the address's still-valid link. Always resolves the same way, whatever the address (no enumeration). */
export function resendVerification(input: ResendVerificationInput): Promise<null> {
  return apiFetch<null>("/auth/resend-verification", { method: "POST", body: input });
}

/** Emails a reset link if the address has an account. Always resolves the same way. */
export function requestPasswordReset(input: RequestPasswordResetInput): Promise<null> {
  return apiFetch<null>("/auth/request-password-reset", { method: "POST", body: input });
}

/** Sets a new password from a reset link; every session of the account is signed out. */
export function resetPassword(input: ResetPasswordInput): Promise<{ email: string }> {
  return apiFetch<{ email: string }>("/auth/reset-password", { method: "POST", body: input });
}

/** The address of the account a still-usable reset link is for. Rejects with INVALID_RESET_LINK otherwise. */
export function lookupResetLink(input: { token: string }): Promise<{ email: string }> {
  return apiFetch<{ email: string }>("/auth/reset-password/lookup", { method: "POST", body: input });
}

export function login(input: LoginInput): Promise<LoginResult> {
  return apiFetch<LoginResult>("/auth/login", { method: "POST", body: input });
}

export function logout(csrfToken: string): Promise<null> {
  return apiFetch<null>("/auth/logout", { method: "POST", csrfToken });
}

// The current session's CSRF token, for a tab that has no copy of the one
// POST /auth/login returned (see AuthContext's logout).
export async function getCsrfToken(): Promise<string> {
  const data = await apiFetch<{ csrf_token: string }>("/auth/csrf-token");
  return data.csrf_token;
}

export function getCurrentUser(): Promise<UserPublic> {
  return apiFetch<UserPublic>("/auth/me");
}
