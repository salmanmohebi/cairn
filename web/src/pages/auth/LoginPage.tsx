import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { api } from "@/api/client";
import { qk, type Me } from "@/api/core";
import { Button } from "@/components/Button";
import { ErrorBox } from "@/components/ErrorBox";
import { Input } from "@/components/Input";
import { useInstance } from "@/layout/instance";
import { CairnMark } from "@/layout/Logo";

/** Only allow local redirects after login. */
export function safeNext(next: string | null): string {
  return next && next.startsWith("/") && !next.startsWith("//") ? next : "/";
}

export default function LoginPage() {
  const [params] = useSearchParams();
  // "Sign up" only when the server says sign-up is open (PLAN A5)
  const { signupOpen, smtpEnabled } = useInstance();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const me = await api.post<Me>("/auth/login", { email, password });
      qc.clear();
      qc.setQueryData(qk.me, me);
      navigate(safeNext(params.get("next")), { replace: true });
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
        <h1 className="text-xl font-semibold">Log in to Cairn</h1>
      </div>
      <form onSubmit={submit} className="space-y-4 rounded-xl border border-line bg-surface p-6 shadow-sm">
        <Input label="Email" type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        <Input label="Password" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        <ErrorBox error={error} />
        <Button type="submit" variant="primary" className="w-full" loading={busy}>
          Log in
        </Button>
      </form>
      <div className="mt-4 space-y-2 text-center text-sm text-muted">
        {signupOpen ? (
          <p>
            No account yet?{" "}
            <Link to={`/register${params.get("next") ? `?next=${encodeURIComponent(params.get("next")!)}` : ""}`} className="font-medium text-accent underline-offset-2 hover:underline">
              Sign up
            </Link>
          </p>
        ) : (
          <p>Have an invite link? Open it to join.</p>
        )}
        <p>
          {smtpEnabled ? (
            <Link to="/forgot" className="font-medium text-accent underline-offset-2 hover:underline">
              Forgot your password?
            </Link>
          ) : (
            <>Forgot your password? Ask an admin to reset it.</>
          )}
        </p>
        <p>
          <Link to="/#public-projects" className="underline underline-offset-2 hover:text-fg">
            See public projects
          </Link>
        </p>
      </div>
    </div>
  );
}
