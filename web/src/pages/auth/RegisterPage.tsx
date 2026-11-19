import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { api } from "@/api/client";
import { qk, useAuthOptions, type Me } from "@/api/core";
import { Button } from "@/components/Button";
import { ErrorBox } from "@/components/ErrorBox";
import { Input } from "@/components/Input";
import { CairnMark } from "@/layout/Logo";
import { safeNext } from "./LoginPage";

export default function RegisterPage() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [form, setForm] = useState({ name: "", email: "", password: "" });
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const signupOpen = useAuthOptions().data?.signup_open ?? true;
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const me = await api.post<Me>("/auth/register", form);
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
        <h1 className="text-xl font-semibold">Create your account</h1>
        <p className="text-sm text-muted">Think, share and work together with your team and your agents.</p>
      </div>
      {!signupOpen && (
        <p className="mb-4 rounded-md border border-line bg-subtle px-3 py-2 text-sm text-muted">
          Sign-up is turned off on this server. Have an invite link? Open it to join.
        </p>
      )}
      {signupOpen && (
      <form onSubmit={submit} className="space-y-4 rounded-xl border border-line bg-surface p-6 shadow-sm">
        <Input label="Name" autoComplete="name" required value={form.name} onChange={set("name")} />
        <Input label="Email" type="email" autoComplete="email" required value={form.email} onChange={set("email")} />
        <Input label="Password" type="password" autoComplete="new-password" required minLength={8} hint="At least 8 characters." value={form.password} onChange={set("password")} />
        <ErrorBox error={error} />
        <Button type="submit" variant="primary" className="w-full" loading={busy}>
          Sign up
        </Button>
      </form>
      )}
      <p className="mt-4 text-center text-sm text-muted">
        Already have an account?{" "}
        <Link to="/login" className="font-medium text-accent hover:underline">
          Log in
        </Link>
      </p>
    </div>
  );
}
