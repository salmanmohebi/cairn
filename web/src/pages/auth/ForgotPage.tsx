/**
 * "Forgot your password?" (PLAN C6). Only reachable when the server can send e-mail
 * (instance.smtp_enabled); otherwise the page says to ask an admin.
 *
 * API (lane L8): POST /api/auth/forgot {email}. The answer is always the same, whether the
 * address has an account or not, so the page never tells who has an account.
 */
import { MailCheck } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link } from "react-router";
import { api } from "@/api/client";
import { Button } from "@/components/Button";
import { ErrorBox } from "@/components/ErrorBox";
import { Input } from "@/components/Input";
import { PageSpinner } from "@/components/Spinner";
import { useInstance } from "@/layout/instance";
import { CairnMark } from "@/layout/Logo";

export default function ForgotPage() {
  const instance = useInstance();
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.post("/auth/forgot", { email });
      setSent(true);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  if (instance.isLoading) return <PageSpinner />;
  return (
    <div className="w-full max-w-sm">
      <div className="mb-6 flex flex-col items-center gap-3 text-center">
        <CairnMark size={40} />
        <h1 className="text-xl font-semibold">Reset your password</h1>
      </div>
      <div className="rounded-xl border border-line bg-surface p-6 text-sm shadow-sm">
        {!instance.smtpEnabled ? (
          <p className="text-fg">This server cannot send e-mail. Ask an admin to reset your password.</p>
        ) : sent ? (
          <div className="space-y-2" role="status">
            <p className="flex items-center gap-2 font-medium text-fg">
              <MailCheck size={16} className="text-ok" aria-hidden /> Check your e-mail
            </p>
            <p className="text-muted">If this address has an account, we sent a link to reset the password. The link works for 30 minutes, once.</p>
          </div>
        ) : (
          <form onSubmit={submit} className="space-y-4">
            <p className="text-muted">Enter the e-mail address of your account. We send you a link to choose a new password.</p>
            <Input label="Email" type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
            <ErrorBox error={error} />
            <Button type="submit" variant="primary" className="w-full" loading={busy}>
              Send the link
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
