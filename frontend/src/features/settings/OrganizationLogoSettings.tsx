import { useId, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { ApiError, apiUrl } from "@/api/client";
import { LOGO_ACCEPTED_TYPES, LOGO_MAX_BYTES, removeOrganizationLogo, uploadOrganizationLogo } from "@/api/settings";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/contexts/AuthContext";
import { ORGANIZATIONS_QUERY_KEY } from "@/contexts/OrganizationContext";
import type { MembershipRole, OrganizationPublic } from "@/types/organization";

// The invoice logo. Uploaded and stored once (PNG or JPEG); invoice PDFs
// embed the stored image. Owner and managers can change it, the same
// people who could edit the rest of the contact details.
export function OrganizationLogoSettings({ organization, role }: { organization: OrganizationPublic; role: MembershipRole }) {
  const { csrfToken } = useAuth();
  const queryClient = useQueryClient();
  const inputRef = useRef<HTMLInputElement>(null);
  const inputId = useId();
  const [busy, setBusy] = useState<"upload" | "remove" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState<string | null>(null);

  const canEdit = role === "owner" || role === "manager";
  const logoSrc = organization.logo ? apiUrl(organization.logo) : null;
  const legacyUrl = organization.legacy_logo_url ?? null;

  const run = async (kind: "upload" | "remove", action: () => Promise<OrganizationPublic>, done: string) => {
    setBusy(kind);
    setError(null);
    setStatus(null);
    try {
      await action();
      await queryClient.invalidateQueries({ queryKey: ORGANIZATIONS_QUERY_KEY });
      setStatus(done);
    } catch (caught) {
      if (caught instanceof ApiError) {
        setError(caught.details.file ?? caught.details.logo ?? caught.message);
      } else {
        setError("Something went wrong. Please try again.");
      }
    } finally {
      setBusy(null);
    }
  };

  const onFileChosen = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = ""; // choosing the same file again still fires a change
    if (!file || !csrfToken) return;
    if (!(LOGO_ACCEPTED_TYPES as readonly string[]).includes(file.type)) {
      setStatus(null);
      setError("Choose a PNG or JPEG image.");
      return;
    }
    if (file.size > LOGO_MAX_BYTES) {
      setStatus(null);
      setError("The logo must be 1 MB or smaller.");
      return;
    }
    void run("upload", () => uploadOrganizationLogo(organization.id, file, csrfToken), "Logo updated.");
  };

  const onRemove = () => {
    if (!csrfToken) return;
    void run("remove", () => removeOrganizationLogo(organization.id, csrfToken), "Logo removed.");
  };

  return (
    <section className="flex flex-col gap-4 rounded-md border border-border bg-card p-4 sm:p-6" aria-labelledby={`${inputId}-heading`}>
      <div>
        <h2 id={`${inputId}-heading`} className="text-lg font-medium">
          Logo
        </h2>
        <p className="text-sm text-muted-foreground">
          {canEdit
            ? "Printed at the top of every invoice. PNG or JPEG, up to 1 MB."
            : "Printed at the top of every invoice. Only the owner and managers can change it."}
        </p>
      </div>

      {legacyUrl && !logoSrc && (
        <div role="note" className="rounded-md border border-border bg-background p-3 text-sm">
          <p>Logo links are no longer used on invoices. Upload the image file to show your logo again.</p>
          <p className="mt-1 break-all text-xs text-muted-foreground">Previous link: {legacyUrl}</p>
        </div>
      )}

      <div className="flex flex-col gap-4 sm:flex-row sm:items-center">
        <div className="flex h-20 w-full max-w-56 items-center justify-center rounded-md border border-dashed border-border bg-background p-2">
          {logoSrc ? (
            <img src={logoSrc} alt={`${organization.name} logo`} className="max-h-16 max-w-full object-contain" />
          ) : (
            <span className="text-sm text-muted-foreground">No logo</span>
          )}
        </div>

        {canEdit && (
          <div className="flex flex-wrap items-center gap-2">
            <input
              ref={inputRef}
              id={inputId}
              type="file"
              accept={LOGO_ACCEPTED_TYPES.join(",")}
              className="sr-only"
              tabIndex={-1}
              aria-label={logoSrc ? "Replace logo" : "Upload logo"}
              onChange={onFileChosen}
              disabled={busy !== null}
            />
            <Button type="button" variant="outline" disabled={busy !== null} onClick={() => inputRef.current?.click()}>
              {busy === "upload" ? "Uploading…" : logoSrc ? "Replace logo" : "Upload logo"}
            </Button>
            {(logoSrc || legacyUrl) && (
              <Button type="button" variant="outline" disabled={busy !== null} onClick={onRemove}>
                {busy === "remove" ? "Removing…" : "Remove"}
              </Button>
            )}
          </div>
        )}
      </div>

      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      {status && !error && (
        <p role="status" className="text-sm text-success">
          {status}
        </p>
      )}
    </section>
  );
}
