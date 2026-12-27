/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_TURNSTILE_SITE_KEY?: string;
  readonly VITE_TURNSTILE_CHALLENGE_SITE_KEY?: string;
  readonly VITE_CF_ANALYTICS_TOKEN?: string;
  readonly VITE_LEGAL_CONTACT_EMAIL?: string;
  readonly VITE_SENTRY_DSN?: string;
  readonly VITE_APP_RELEASE?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
