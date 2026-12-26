import { z } from "zod";

// Deliberately minimal - the backend is the source of truth (spec
// Section 32's "never duplicate business logic between frontend and
// backend"). These only catch obviously-empty/malformed input before a
// request is even sent; the backend's own validation errors (422) are
// what get surfaced for anything these don't catch, e.g. password
// length or uniqueness.
export const loginSchema = z.object({
  email: z.string().min(1, "Email is required").email("Enter a valid email address."),
  password: z.string().min(1, "Password is required."),
});

export type LoginFormValues = z.infer<typeof loginSchema>;

// Email-first sign-up: only the address. The name and password are
// chosen on the confirmation page (newAccountSchema).
export const registerSchema = z.object({
  email: z.string().min(1, "Email is required").email("Enter a valid email address."),
});

export type RegisterFormValues = z.infer<typeof registerSchema>;

// The /verify-email page: the person who opened the emailed link chooses
// the account's name and password.
export const newAccountSchema = z
  .object({
    name: z.string().trim().min(1, "Name is required."),
    password: z.string().min(8, "Password must be at least 8 characters."),
    confirmPassword: z.string().min(1, "Please confirm your password."),
  })
  // Confirmation is a frontend-only UX check - the backend never sees
  // or validates confirmPassword.
  .refine((values) => values.password === values.confirmPassword, {
    message: "Passwords do not match.",
    path: ["confirmPassword"],
  });

export type NewAccountFormValues = z.infer<typeof newAccountSchema>;

export const forgotPasswordSchema = z.object({
  email: z.string().min(1, "Email is required").email("Enter a valid email address."),
});

export type ForgotPasswordFormValues = z.infer<typeof forgotPasswordSchema>;

export const resetPasswordSchema = z
  .object({
    password: z.string().min(8, "Password must be at least 8 characters."),
    confirmPassword: z.string().min(1, "Please confirm your password."),
  })
  .refine((values) => values.password === values.confirmPassword, {
    message: "Passwords do not match.",
    path: ["confirmPassword"],
  });

export type ResetPasswordFormValues = z.infer<typeof resetPasswordSchema>;
