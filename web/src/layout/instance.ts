/**
 * What this Cairn server allows (PLAN A5): can people sign up, is e-mail set up (then "Forgot
 * your password?" opens the reset page), the server name and version.
 *
 * Reads the public GET /api/instance. Older servers do not have it: then it falls back to
 * GET /api/auth/options ({signup_open}). While loading, sign-up counts as closed, so a "Sign up"
 * button never flashes on an invite-only server.
 */
import { useQuery } from "@tanstack/react-query";
import { api, ApiError } from "@/api/client";

export type SignupMode = "open" | "closed";

export type Instance = {
  signup_mode: SignupMode;
  /** can someone register without an invite right now (the very first account counts too) */
  signup_open: boolean;
  instance_name: string;
  version: string;
  smtp_enabled: boolean;
};

type InstanceAnswer = Partial<Instance> & { signup_open?: boolean };

export async function fetchInstance(): Promise<Instance> {
  let raw: InstanceAnswer;
  try {
    raw = await api.get<InstanceAnswer>("/instance");
  } catch (err) {
    if (!(err instanceof ApiError) || err.status !== 404) throw err;
    raw = await api.get<InstanceAnswer>("/auth/options");
  }
  const mode: SignupMode = raw.signup_mode === "open" || (raw.signup_mode === undefined && raw.signup_open) ? "open" : "closed";
  return {
    signup_mode: mode,
    signup_open: raw.signup_open ?? mode === "open",
    instance_name: raw.instance_name || "Cairn",
    version: raw.version ?? "",
    smtp_enabled: !!raw.smtp_enabled,
  };
}

export const INSTANCE_KEY = ["instance"] as const;

export function useInstance() {
  const q = useQuery({ queryKey: INSTANCE_KEY, queryFn: fetchInstance, staleTime: 5 * 60_000, retry: 1 });
  return {
    ...q,
    /** true only when the server said sign-up is open */
    signupOpen: q.data?.signup_open === true,
    /** true only when the server said e-mail is set up (password reset by e-mail) */
    smtpEnabled: q.data?.smtp_enabled === true,
  };
}
