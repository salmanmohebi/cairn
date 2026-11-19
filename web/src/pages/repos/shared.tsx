import { RefreshCw, TriangleAlert } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { errorMessage } from "@/api/client";
import { useGitHubToken, useConnectRepo, useSyncRepo, type Repo } from "@/api/github";
import { Button, ErrorBox, Input, Modal, Textarea, TimeAgo } from "@/components";

/** "Last synced 3 min ago" or "Not synced yet". */
export function SyncedAt({ repo, className }: { repo: Repo; className?: string }) {
  return (
    <span className={className ?? "text-xs text-muted"}>
      {repo.last_synced_at ? (
        <>
          Synced <TimeAgo date={repo.last_synced_at} />
        </>
      ) : (
        "Not synced yet"
      )}
    </span>
  );
}

/** The last sync error of a repo (rate limit, bad token, ...), with a hint what to do. */
export function SyncError({ repo, className }: { repo: Repo; className?: string }) {
  if (!repo.last_error) return null;
  const tokenHint = /token/i.test(repo.last_error) || /rate limit/i.test(repo.last_error);
  return (
    <div role="alert" className={`flex gap-2.5 rounded-md border border-warn/30 bg-warn-soft px-3 py-2.5 text-sm text-warn ${className ?? ""}`}>
      <TriangleAlert size={16} className="mt-0.5 shrink-0" aria-hidden />
      <div>
        <p className="font-medium">The last sync had a problem</p>
        <p>{repo.last_error}</p>
        {tokenHint && (
          <p className="mt-1">
            GitHub tokens are set in{" "}
            <Link to="/settings" className="underline">
              Account settings
            </Link>
            .
          </p>
        )}
      </div>
    </div>
  );
}

/** "Sync now" button. Shows the result for a few seconds. */
export function SyncButton({ slug, repo, size = "md" }: { slug: string; repo: Repo; size?: "sm" | "md" }) {
  const sync = useSyncRepo(slug);
  const [note, setNote] = useState("");
  useEffect(() => {
    if (!note) return;
    const t = setTimeout(() => setNote(""), 4000);
    return () => clearTimeout(t);
  }, [note]);
  return (
    <span className="inline-flex items-center gap-2">
      {note && <span className="text-xs text-muted">{note}</span>}
      <Button
        size={size}
        icon={<RefreshCw size={size === "sm" ? 12 : 14} className={sync.isPending ? "animate-spin" : ""} aria-hidden />}
        disabled={sync.isPending}
        onClick={() =>
          sync.mutate(repo.key, {
            onSuccess: (r) => setNote(r.ok ? (r.new_items ? `${r.new_items} new` : "Up to date") : "Sync had a problem"),
            onError: (e) => setNote(errorMessage(e)),
          })
        }
        title="Fetch issues, pull requests, commits and README from GitHub now"
      >
        {sync.isPending ? "Syncing…" : "Sync now"}
      </Button>
    </span>
  );
}

/** Form to connect a GitHub repo to the project. Opens the repo page when done. */
export function ConnectRepoModal({ slug, open, onClose }: { slug: string; open: boolean; onClose: () => void }) {
  const connect = useConnectRepo(slug);
  const token = useGitHubToken(open);
  const navigate = useNavigate();
  const [repo, setRepo] = useState("");
  const [why, setWhy] = useState("");
  const [autoImport, setAutoImport] = useState(false);
  const [label, setLabel] = useState("cairn");
  // a private repo without a token cannot be checked on GitHub: save it now, sync later
  const [check, setCheck] = useState(true);

  const close = () => {
    connect.reset();
    onClose();
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    connect.mutate(
      { repo: repo.trim(), why, auto_import_label: autoImport ? label.trim() : null, sync: check },
      {
        onSuccess: (r) => {
          setRepo("");
          setWhy("");
          close();
          navigate(`/p/${slug}/repos/${r.repo.key}`);
        },
      },
    );
  };
  return (
    <Modal
      open={open}
      onClose={close}
      title="Connect a GitHub repo"
      size="lg"
      footer={
        <>
          <Button onClick={close}>Cancel</Button>
          <Button type="submit" form="connect-repo-form" variant="primary" loading={connect.isPending} disabled={!repo.trim()}>
            {connect.isPending ? "Connecting…" : check ? "Connect" : "Save without checking"}
          </Button>
        </>
      }
    >
      <form id="connect-repo-form" onSubmit={submit} className="space-y-4">
        <Input
          label="Repository"
          required
          autoFocus
          placeholder="owner/name or https://github.com/owner/name"
          value={repo}
          onChange={(e) => setRepo(e.target.value)}
          hint={
            token.data?.connected
              ? `Cairn reads it with your token (@${token.data.login || "you"}).`
              : "Public repos work without a token. For a private repo, add your GitHub token in Account settings first."
          }
        />
        <Textarea label="Why it matters" rows={4} placeholder="What is in this repo, and how does the project use it? (Markdown)" value={why} onChange={(e) => setWhy(e.target.value)} />
        <div className="space-y-2 rounded-md border border-line p-3">
          <label className="flex items-start gap-2 text-sm text-fg">
            <input type="checkbox" className="mt-0.5 accent-[var(--color-accent)]" checked={autoImport} onChange={(e) => setAutoImport(e.target.checked)} />
            <span>
              Import GitHub issues with a label as Cairn issues
              <span className="block text-xs text-muted">On every sync, open issues with this label become Cairn issues (once).</span>
            </span>
          </label>
          {autoImport && <Input aria-label="Label" value={label} maxLength={50} onChange={(e) => setLabel(e.target.value)} className="max-w-48" />}
        </div>
        <label className="flex items-start gap-2 text-sm text-fg">
          <input type="checkbox" className="mt-0.5 accent-[var(--color-accent)]" checked={!check} onChange={(e) => setCheck(!e.target.checked)} />
          <span>
            Save without checking on GitHub
            <span className="block text-xs text-muted">For a private repo when you have no token yet. Cairn saves the repo now; use Sync now after you add a token.</span>
          </span>
        </label>
        <ErrorBox error={connect.error} />
      </form>
    </Modal>
  );
}
