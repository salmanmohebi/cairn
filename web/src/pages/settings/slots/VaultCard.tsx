import { Check, CircleCheck, Copy, Download, FolderGit2, RefreshCw, TriangleAlert, Upload } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router";
import { ApiError, errorMessage } from "@/api/client";
import { exportZipUrl, fileUrl, useMigrateFormat, usePullVault, usePushVault, useRebuildVault, useSetRemote, useVaultStatus, type VaultStatus } from "@/api/files";
import { Badge, Button, buttonClass, Card, ErrorBox, Input, Modal, Spinner, TimeAgo } from "@/components";

/**
 * Settings slot (module S): the project folder card in Project settings: path, git status,
 * remote + Push now, Rebuild index, Download .zip, and the files Cairn could not read.
 */
export function VaultCard({ projectSlug }: { projectSlug: string }) {
  const status = useVaultStatus(projectSlug);
  return (
    <Card
      title={
        <span className="inline-flex items-center gap-2">
          <FolderGit2 size={16} aria-hidden /> Project folder
        </span>
      }
      actions={
        <a href={exportZipUrl(projectSlug)} download className={buttonClass("secondary", "sm")}>
          <Download size={14} aria-hidden />
          Download .zip
        </a>
      }
    >
      {status.isLoading ? <Spinner label="Loading…" /> : status.error ? <ErrorBox error={status.error} /> : status.data ? <VaultBody slug={projectSlug} s={status.data} /> : null}
    </Card>
  );
}

function VaultBody({ slug, s }: { slug: string; s: VaultStatus }) {
  return (
    <div className="space-y-5 text-sm">
      <p className="text-muted">Every item of this project is saved as a Markdown file in this folder. The files are the truth: the database is only an index, and git keeps every version.</p>
      <dl className="grid gap-x-6 gap-y-2 sm:grid-cols-[9rem_minmax(0,1fr)]">
        {s.can_manage && s.folder && (
          <Row label="Folder">
            <CopyText text={s.folder} />
          </Row>
        )}
        <Row label="Files">{s.exists ? `${s.files} files` : "Not written yet"}</Row>
        <Row label="Git">
          <GitLine s={s} />
        </Row>
        {s.last_commit && (
          <Row label="Last version">
            <span className="break-words">
              {s.last_commit.message} · {s.last_commit.author} · <TimeAgo date={s.last_commit.date} />
            </span>
          </Row>
        )}
        <Row label="Event log">
          {s.events.ok ? (
            <span className="inline-flex items-center gap-1 text-ok">
              <CircleCheck size={14} aria-hidden /> Intact ({s.events.count ?? 0} events)
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 text-danger">
              <TriangleAlert size={14} aria-hidden /> Broken at event {String(s.events.broken_at)}
            </span>
          )}
        </Row>
        <Row label="Full copy">
          <a href={`${exportZipUrl(slug)}?history=1`} download className="text-accent hover:underline">
            Download with history
          </a>
          <span className="text-muted"> · the folder with every version, runs and results as CSV, papers as BibTeX, and how to restore it</span>
        </Row>
      </dl>
      {s.can_manage && <RemoteForm slug={slug} s={s} />}
      {!s.can_manage && s.can_pull && <PullRow slug={slug} s={s} />}
      <Health slug={slug} s={s} />
      {s.can_manage && <Rebuild slug={slug} />}
    </div>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <>
      <dt className="text-muted">{label}</dt>
      <dd className="min-w-0 text-fg">{children}</dd>
    </>
  );
}

function GitLine({ s }: { s: VaultStatus }) {
  const g = s.git;
  if (!g.available) return <span className="text-muted">Git is not installed on this server. Files are still saved, without history.</span>;
  if (!g.enabled) return <span className="text-muted">Off (CAIRN_VAULT_GIT=false). Files are saved without history.</span>;
  if (!g.repo) return <span className="text-muted">Starts with the next change.</span>;
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5">
      <Badge tone="ok">On</Badge>
      {g.branch && <span className="font-mono text-xs">{g.branch}</span>}
      <span className="text-muted">· {g.commits} versions</span>
      {g.dirty.length > 0 && (
        <span className="text-muted" title={g.dirty.join("\n")}>
          · {g.dirty.length} changes waiting
        </span>
      )}
    </span>
  );
}

function CopyText({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <span className="flex items-start gap-1.5">
      <code className="min-w-0 flex-1 font-mono text-xs break-all">{text}</code>
      <button
        type="button"
        aria-label="Copy"
        className="shrink-0 rounded p-0.5 text-muted hover:bg-subtle hover:text-fg"
        onClick={() =>
          void navigator.clipboard?.writeText(text).then(() => {
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
          })
        }
      >
        {copied ? <Check size={14} /> : <Copy size={14} />}
      </button>
    </span>
  );
}

/** How often the server gets changes that people pushed to the remote (null: only "Pull now"). */
function pullEveryText(s: VaultStatus): string | null {
  const n = s.pull_every_minutes;
  if (!s.remote || !n || n <= 0) return null;
  const m = Math.round(n * 10) / 10;
  return `The server gets pushed changes every ${m === 1 ? "minute" : `${m} minutes`}.`;
}

/** "Pull now" for editors: they cannot change the remote, but may get pushed changes now. */
function PullRow({ slug, s }: { slug: string; s: VaultStatus }) {
  const pull = usePullVault(slug);
  const every = pullEveryText(s);
  return (
    <div className="space-y-2 rounded-md border border-line p-3">
      <p className="font-medium text-fg">Changes from the git remote</p>
      <p className="text-xs text-muted">
        People can edit these files in their own clone and push them to <span className="break-all font-mono">{s.remote}</span>. {every ?? "Press Pull now to get their changes."}
      </p>
      <Button icon={<Download size={14} />} disabled={!s.git.enabled} loading={pull.isPending} onClick={() => pull.mutate()}>
        Pull now
      </Button>
      {pull.error && <p className="text-sm text-danger">{errorMessage(pull.error)}</p>}
      {pull.data && <p className={pull.data.conflicts.length ? "text-sm text-warn" : "text-sm text-ok"}>{pull.data.message}</p>}
    </div>
  );
}

function RemoteForm({ slug, s }: { slug: string; s: VaultStatus }) {
  const [remote, setRemote] = useState(s.remote ?? "");
  const setR = useSetRemote(slug);
  const push = usePushVault(slug);
  const pull = usePullVault(slug);
  const [askPublic, setAskPublic] = useState(false);
  useEffect(() => setRemote(s.remote ?? ""), [s.remote]);
  const pushNow = (confirm_public = false) =>
    push.mutate(
      { confirm_public },
      {
        onSuccess: () => setAskPublic(false),
        onError: (e) => {
          if (e instanceof ApiError && e.status === 409 && /public/i.test(e.message)) setAskPublic(true);
        },
      },
    );
  const changed = remote.trim() !== (s.remote ?? "");
  return (
    <div className="space-y-2 rounded-md border border-line p-3">
      <p className="font-medium text-fg">Back up to a git remote</p>
      <p className="text-xs text-muted">For example a private GitHub repository. Cairn does not push by itself: use Push now, which first checks that the repository is private. For https links Cairn uses your GitHub token. Do not put a password in the link.</p>
      <form
        className="flex flex-col gap-2 sm:flex-row"
        onSubmit={(e) => {
          e.preventDefault();
          setR.mutate(remote.trim() || null);
        }}
      >
        <Input value={remote} onChange={(e) => setRemote(e.target.value)} placeholder="https://github.com/team/project-notes.git" aria-label="Git remote" className="sm:flex-1" />
        <div className="flex gap-2">
          <Button type="submit" disabled={!changed} loading={setR.isPending}>
            {s.remote && !remote.trim() ? "Remove" : "Save"}
          </Button>
          <Button icon={<Download size={14} />} disabled={!s.remote || changed || !s.git.enabled} loading={pull.isPending} onClick={() => pull.mutate()}>
            Pull now
          </Button>
          <Button icon={<Upload size={14} />} disabled={!s.remote || changed || !s.git.enabled} loading={push.isPending} onClick={() => pushNow()}>
            Push now
          </Button>
        </div>
      </form>
      {setR.error && <p className="text-sm text-danger">{errorMessage(setR.error)}</p>}
      {push.error && !askPublic && <p className="text-sm text-danger">{errorMessage(push.error)}</p>}
      {push.data && <p className="text-sm text-ok">{push.data.message}</p>}
      {pullEveryText(s) && <p className="text-xs text-muted">{pullEveryText(s)}</p>}
      {pull.error && <p className="text-sm text-danger">{errorMessage(pull.error)}</p>}
      {pull.data && <p className={pull.data.conflicts.length ? "text-sm text-warn" : "text-sm text-ok"}>{pull.data.message}</p>}
      <Modal
        open={askPublic}
        onClose={() => setAskPublic(false)}
        title="This GitHub repo is public"
        footer={
          <>
            <Button variant="ghost" onClick={() => setAskPublic(false)}>
              Cancel
            </Button>
            <Button variant="danger" loading={push.isPending} onClick={() => pushNow(true)}>
              Push to the public repo
            </Button>
          </>
        }
      >
        <p className="text-sm text-fg">
          Everyone can read a public repo. The push sends every file of this project folder: questions, comments and notes too. Push only if this project is meant to be public.
        </p>
      </Modal>
    </div>
  );
}

function Health({ slug, s }: { slug: string; s: VaultStatus }) {
  if (!s.problems.length)
    return (
      <p className="inline-flex items-center gap-1.5 text-ok">
        <CircleCheck size={14} aria-hidden /> All files can be read.
      </p>
    );
  return (
    <div className="space-y-2">
      <p className="inline-flex items-center gap-1.5 font-medium text-warn">
        <TriangleAlert size={14} aria-hidden /> {s.problems.length === 1 ? "1 file has a problem" : `${s.problems.length} files have a problem`}
      </p>
      <ul className="divide-y divide-line rounded-md border border-line">
        {s.problems.map((p) => (
          <li key={p.path} className="px-3 py-2">
            <Link to={fileUrl(slug, p.path)} className="font-mono text-xs text-accent hover:underline">
              {p.path}
            </Link>
            <p className="mt-0.5 text-xs break-words text-muted">{p.error}</p>
          </li>
        ))}
      </ul>
      <p className="text-xs text-muted">Cairn keeps the last good version of these items. Fix the file (in Files → Edit source, or in any editor) and Cairn reads it again.</p>
    </div>
  );
}

function MigrateFormat({ slug }: { slug: string }) {
  const migrate = useMigrateFormat(slug);
  return (
    <div className="flex flex-wrap items-center gap-3">
      <Button icon={<RefreshCw size={14} />} loading={migrate.isPending} onClick={() => migrate.mutate()}>
        Update the file format
      </Button>
      <span className="text-xs text-muted">Write an older folder again in the current file format (one git commit). Safe to run twice.</span>
      {migrate.data && <span className="text-xs text-ok">{migrate.data.message}</span>}
      {migrate.error && <span className="text-xs text-danger">{errorMessage(migrate.error)}</span>}
    </div>
  );
}

function Rebuild({ slug }: { slug: string }) {
  const [open, setOpen] = useState(false);
  const rebuild = useRebuildVault(slug);
  return (
    <div className="space-y-3 border-t border-line pt-4">
      <MigrateFormat slug={slug} />
      <div className="flex flex-wrap items-center gap-3">
        <Button icon={<RefreshCw size={14} />} onClick={() => setOpen(true)}>
          Rebuild index
        </Button>
        <span className="text-xs text-muted">Read every file again and make the database match the folder.</span>
        {rebuild.data && (
          <span className="text-xs text-ok">
            Done: {rebuild.data.entities} items from {rebuild.data.files} files
            {rebuild.data.problems.length ? `, ${rebuild.data.problems.length} with problems` : ""}.
          </span>
        )}
        <Modal
          open={open}
          onClose={() => setOpen(false)}
          title="Rebuild the index?"
          footer={
            <>
              <Button variant="ghost" onClick={() => setOpen(false)}>
                Cancel
              </Button>
              <Button variant="primary" loading={rebuild.isPending} onClick={() => rebuild.mutate(undefined, { onSuccess: () => setOpen(false) })}>
                Rebuild
              </Button>
            </>
          }
        >
          <p className="text-sm text-fg">
            Cairn reads every file of the folder and updates the database to match it. Items whose file was removed are removed. This can take a moment for big projects.
          </p>
          {rebuild.error && <p className="mt-2 text-sm text-danger">{errorMessage(rebuild.error)}</p>}
        </Modal>
      </div>
    </div>
  );
}
