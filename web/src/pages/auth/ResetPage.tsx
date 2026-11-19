/**
 * Choose a new password with the link from the reset e-mail (PLAN C6): /reset?token=… or
 * /reset/:token. Using the link ends all sessions of the account; then the person logs in.
 *
 * API (lane L8): POST /api/auth/reset {token, password}.
 */
import { CheckCircle2 } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { api } from "@/api/client";
import { Button, ButtonLink } from "@/components/Button";
import { ErrorBox } from "@/components/ErrorBox";
import { Input } from "@/components/Input";
import { CairnMark } from "@/layout/Logo";

export default function ResetPage() {
  const [params] = useSearchParams();
  const token = useParams().token ?? params.get("token") ?? "";
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const mismatch = again.length > 0 && again !== password;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (password !== again) return;
    setBusy(true);
    setError(null);
    try {
      await api.post("/auth/reset", { token, password });
      setDone(true);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="w-full max-w-sm">
      <div className="mb-6 flex flex-col items-center gap-3 text-center">
        <CairnMark size={40} />
        <h1 className="text-xl font-semibold">Choose a new password</h1>
      </div>
      <div className="rounded-xl border border-line bg-surface p-6 text-sm shadow-sm">
        {!token ? (
          <p className="text-fg">
            This link is not complete. Open the link from the e-mail again, or <Link to="/forgot" className="text-accent underline">ask for a new one</Link>.
          </p>
        ) : done ? (
          <div className="space-y-3" role="status">
            <p className="flex items-center gap-2 font-medium text-fg">
              <CheckCircle2 size={16} className="text-ok" aria-hidden /> Your password is changed
            </p>
            <p className="text-muted">You are logged out everywhere. Log in with the new password.</p>
            <ButtonLink to="/login" variant="primary" className="w-full">
              Log in
            </ButtonLink>
          </div>
        ) : (
          <form onSubmit={submit} className="space-y-4">
            <Input label="New password" type="password" autoComplete="new-password" required minLength={8} hint="At least 8 characters." value={password} onChange={(e) => setPassword(e.target.value)} />
            <Input
              label="New password again"
              type="password"
              autoComplete="new-password"
              required
              value={again}
              onChange={(e) => setAgain(e.target.value)}
              error={mismatch ? "The two passwords are not the same." : undefined}
            />
            <ErrorBox error={error} />
            <Button type="submit" variant="primary" className="w-full" loading={busy} disabled={mismatch}>
              Save the new password
            </Button>
          </form>
        )}
      </div>
      <p className="mt-4 text-center text-sm text-muted">
        <Link to="/login" className="font-medium text-accent underline-offset-2 hover:underline">
          Back to log in
        </Link>
      </p>
    </div>
  );
}
