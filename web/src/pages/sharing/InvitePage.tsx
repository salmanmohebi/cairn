import { CheckCircle2, LogIn, UserPlus } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { ApiError } from "@/api/client";
import { useMe } from "@/api/core";
import { ROLE_INFO, useAcceptInvite, useInviteInfo, useRegisterWithInvite } from "@/api/sharing";
import { Badge, Button, ButtonLink, ErrorBox, Input, PageSpinner, TimeAgo } from "@/components";
import { formatDate } from "@/components/TimeAgo";
import { CairnMark } from "@/layout/Logo";

/** /invite/:token: see what the invite is for, log in or make an account, then join. */
export default function InvitePage() {
  const { token = "" } = useParams();
  const { data: me } = useMe();
  const { data: info, isLoading, error } = useInviteInfo(token);
  const next = `/invite/${encodeURIComponent(token)}`;

  if (isLoading) return <PageSpinner />;
  if (!info) {
    const gone = error instanceof ApiError && error.status === 404;
    return (
      <Frame title="This invite does not work">
        <p className="text-sm text-muted">{gone ? "The link may be wrong, or it was cancelled. Ask the person who invited you for a new link." : null}</p>
        {!gone && <ErrorBox error={error} />}
        <ButtonLink to="/" className="w-full justify-center">
          Go to Cairn
        </ButtonLink>
      </Frame>
    );
  }
  const role = ROLE_INFO[info.role];
  return (
    <Frame title={`Join ${info.project_name}`}>
      <div className="rounded-lg bg-subtle p-3 text-sm">
        <p className="text-fg">
          {info.invited_by ? <span className="font-medium">{info.invited_by}</span> : "Someone"} invited you as <Badge tone="accent">{role?.label ?? info.role}</Badge>
        </p>
        <p className="mt-1 text-xs text-muted">{role?.help}.</p>
        {info.project_public && (
          <p className="mt-2 text-xs text-muted">This project is public: everyone can read all of it{info.role === "guest" ? ", so as a guest you can also read more than the parts you were invited to" : ""}.</p>
        )}
        {info.project_description && <p className="mt-2 line-clamp-3 text-xs text-muted">{info.project_description}</p>}
        {info.expires_at && info.valid && (
          <p className="mt-2 text-xs text-muted">
            The link works until {formatDate(info.expires_at)} (<TimeAgo date={info.expires_at} />).
          </p>
        )}
      </div>
      {!info.valid ? (
        <InvalidInvite status={info.status} slug={info.already_member ? info.project_slug : null} />
      ) : info.already_member ? (
        <div className="space-y-3 text-center">
          <p className="text-sm text-muted">You are already a member{info.my_role ? ` (${ROLE_INFO[info.my_role]?.label.toLowerCase()})` : ""}.</p>
          <ButtonLink to={`/p/${info.project_slug}`} variant="primary" className="w-full justify-center">
            Open the project
          </ButtonLink>
        </div>
      ) : me?.user ? (
        <AcceptBox token={token} name={me.user.name} email={me.user.email} emailHint={info.email_hint} />
      ) : (
        <RegisterBox token={token} next={next} emailHint={info.email_hint} />
      )}
    </Frame>
  );
}

function Frame({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="w-full max-w-sm">
      <div className="mb-6 flex flex-col items-center gap-3 text-center">
        <CairnMark size={40} />
        <h1 className="text-xl font-semibold text-fg">{title}</h1>
      </div>
      <div className="space-y-4 rounded-xl border border-line bg-surface p-6 shadow-sm">{children}</div>
    </div>
  );
}

function InvalidInvite({ status, slug }: { status: string; slug: string | null }) {
  const text = { used: "This invite was already used.", expired: "This invite has expired.", revoked: "This invite was cancelled." }[status] ?? "This invite cannot be used.";
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted">{text} Ask the person who invited you for a new link.</p>
      {slug && (
        <ButtonLink to={`/p/${slug}`} className="w-full justify-center">
          Open the project
        </ButtonLink>
      )}
    </div>
  );
}

function AcceptBox({ token, name, email, emailHint }: { token: string; name: string; email: string; emailHint: string | null }) {
  const navigate = useNavigate();
  const accept = useAcceptInvite(token);
  const join = () => accept.mutate(undefined, { onSuccess: (r) => navigate(`/p/${r.project_slug}`, { replace: true }) });
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted">
        You are logged in as <span className="font-medium text-fg">{name}</span> ({email}).
      </p>
      {emailHint && <p className="text-xs text-muted">This invite is for {emailHint}.</p>}
      <ErrorBox error={accept.error} />
      <Button variant="primary" className="w-full" icon={<CheckCircle2 size={15} />} loading={accept.isPending} onClick={join}>
        Join the project
      </Button>
      <p className="text-center text-xs text-muted">
        Not you?{" "}
        <Link to={`/login?next=${encodeURIComponent(`/invite/${token}`)}`} className="text-accent hover:underline">
          Log in with another account
        </Link>
      </p>
    </div>
  );
}

function RegisterBox({ token, next, emailHint }: { token: string; next: string; emailHint: string | null }) {
  const navigate = useNavigate();
  const register = useRegisterWithInvite();
  const accept = useAcceptInvite(token);
  const [form, setForm] = useState({ name: "", email: "", password: "" });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    register.mutate(
      { token, name: form.name.trim(), email: form.email.trim(), password: form.password },
      {
        // the account joins the project when it is made; read where to go
        onSuccess: () => accept.mutate(undefined, { onSuccess: (r) => navigate(`/p/${r.project_slug}`, { replace: true }), onError: () => navigate("/", { replace: true }) }),
      },
    );
  };
  return (
    <div className="space-y-4">
      <ButtonLink to={`/login?next=${encodeURIComponent(next)}`} className="w-full justify-center" icon={<LogIn size={15} />}>
        I have an account: log in
      </ButtonLink>
      <div className="flex items-center gap-3 text-xs text-muted">
        <span className="h-px flex-1 bg-line" /> or make an account <span className="h-px flex-1 bg-line" />
      </div>
      <form onSubmit={submit} className="space-y-3">
        <Input label="Your name" required maxLength={200} autoComplete="name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        <Input label="Email" type="email" required autoComplete="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} hint={emailHint ? `Use the email this invite is for (${emailHint}).` : undefined} />
        <Input label="Password" type="password" required minLength={8} autoComplete="new-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} hint="At least 8 characters." />
        <ErrorBox error={register.error} />
        <Button type="submit" variant="primary" className="w-full" icon={<UserPlus size={15} />} loading={register.isPending || accept.isPending}>
          Make account and join
        </Button>
      </form>
    </div>
  );
}
