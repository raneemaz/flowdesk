import { useEffect, useState } from "react";

import { ApiError } from "@/api/client";

export type LinkAddressState =
  | { status: "loading" }
  | { status: "ready"; email: string }
  | { status: "invalid" }
  | { status: "error"; message: string };

// Asks the server which address an emailed link is for, so the page can
// show it in full before anything is set ("Not your address? Don't
// continue."). The address always comes from the server, looked up by
// the token: a value carried in the link itself could be edited by
// whoever forwards it.
export function useLinkAddress(
  token: string,
  lookup: (input: { token: string }) => Promise<{ email: string }>,
  invalidCode: string,
): LinkAddressState {
  const [state, setState] = useState<LinkAddressState>(token ? { status: "loading" } : { status: "invalid" });

  useEffect(() => {
    if (!token) return;
    let cancelled = false;
    lookup({ token }).then(
      (result) => {
        if (!cancelled) setState({ status: "ready", email: result.email });
      },
      (error: unknown) => {
        if (cancelled) return;
        if (error instanceof ApiError && error.code === invalidCode) {
          setState({ status: "invalid" });
        } else {
          setState({
            status: "error",
            message: error instanceof ApiError ? error.message : "Something went wrong. Reload the page to try again.",
          });
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [token, lookup, invalidCode]);

  return state;
}
