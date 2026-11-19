import { CircleCheck, ExternalLink, FolderGit2, KeyRound } from "lucide-react";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router";
import { useCanWrite } from "@/api/core";
import { ISSUE_SOURCE_TYPES, useCreateGitHubIssue, useGitHubToken, useIssueDraft, useRepos, type GhItem } from "@/api/github";
import { Button, buttonClass } from "../Button";
import { EmptyState } from "../EmptyState";
import { ErrorBox } from "../ErrorBox";
import { Input } from "../Input";
import { Modal } from "../Modal";
import { Select } from "../Select";
import { Spinner } from "../Spinner";
import { Textarea } from "../Textarea";
import type { MenuItem } from "../Menu";
import type { EntitySlotProps } from "./types";

/**
 * Slot (module K): header action "GitHub issue" on issue, task, idea, decision and result pages
 * (and comments). Opens a form that creates a GitHub issue with your own token; the Cairn page
 * then tracks it (a GitHub chip shows its state).
 */
export function GitHubIssueButton({ projectSlug, targetType, targetId }: EntitySlotProps) {
  const canWrite = useCanWrite(projectSlug);
  const [open, setOpen] = useState(false);
  if (!canWrite || !(ISSUE_SOURCE_TYPES as readonly string[]).includes(targetType)) return null;
  return (
    <>
      <Button variant="ghost" icon={<FolderGit2 size={14} aria-hidden />} onClick={() => setOpen(true)} title="Create a GitHub issue from this page">
        GitHub issue
      </Button>
      {open && <CreateGitHubIssueModal projectSlug={projectSlug} targetType={targetType} targetId={targetId} onClose={() => setOpen(false)} />}
    </>
  );
}

/** The same action as a "…" menu item (PLAN B5). `item` is null when you cannot use it here. */
export function useGitHubIssueAction({ projectSlug, targetType, targetId }: EntitySlotProps): { item: MenuItem | null; modal: ReactNode } {
  const canWrite = useCanWrite(projectSlug);
  const [open, setOpen] = useState(false);
  if (!canWrite || !(ISSUE_SOURCE_TYPES as readonly string[]).includes(targetType)) return { item: null, modal: null };
  return {
    item: { label: "Create a GitHub issue", icon: <FolderGit2 size={14} aria-hidden />, onClick: () => setOpen(true) },
    modal: open ? <CreateGitHubIssueModal projectSlug={projectSlug} targetType={targetType} targetId={targetId} onClose={() => setOpen(false)} /> : null,
  };
}

export function CreateGitHubIssueModal({ projectSlug, targetType, targetId, onClose }: EntitySlotProps & { onClose: () => void }) {
  const token = useGitHubToken();
  const repos = useRepos(projectSlug);
  const draft = useIssueDraft(projectSlug, targetType, targetId, true);
  const create = useCreateGitHubIssue(projectSlug);
  const [repo, setRepo] = useState("");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [created, setCreated] = useState<GhItem | null>(null);

  useEffect(() => {
    if (draft.data) {
      setTitle((t) => t || draft.data.title);
      setBody((b) => b || draft.data.body);
    }
  }, [draft.data]);
  useEffect(() => {
    const list = repos.data ?? [];
    if (!repo && list.length > 0) setRepo(list[0].key);
  }, [repos.data, repo]);

  const loading = token.isLoading || repos.isLoading || draft.isLoading;
  const noRepos = !repos.isLoading && (repos.data ?? []).length === 0;
  const noToken = token.data && !token.data.connected;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate({ repo, title: title.trim(), body, link_to: { type: targetType, id: targetId } }, { onSuccess: (r) => setCreated(r.item) });
  };

  if (created) {
    return (
      <Modal open onClose={onClose} title="GitHub issue created" footer={<Button variant="primary" onClick={onClose}>Done</Button>}>
        <div className="flex items-start gap-3">
          <CircleCheck size={20} className="mt-0.5 shrink-0 text-ok" aria-hidden />
          <div className="min-w-0 space-y-1 text-sm">
            <p className="font-medium text-fg">
              <span className="font-mono">{created.key}</span> {created.title}
            </p>
            <p className="text-muted">This page now tracks the GitHub issue. Its state shows in the side column.</p>
            <a href={created.url} target="_blank" rel="noopener noreferrer nofollow" className="inline-flex items-center gap-1 text-accent hover:underline">
              Open on GitHub <ExternalLink size={13} aria-hidden />
            </a>
          </div>
        </div>
      </Modal>
    );
  }

  const blocked = loading || noRepos || !!noToken;
  return (
    <Modal
      open
      onClose={onClose}
      size="lg"
      title="Create a GitHub issue"
      footer={
        !blocked && (
          <>
            <Button onClick={onClose}>Cancel</Button>
            <Button type="submit" form="gh-issue-form" variant="primary" loading={create.isPending} disabled={!repo || !title.trim()}>
              Create issue
            </Button>
          </>
        )
      }
    >
      {loading ? (
        <div className="flex justify-center py-8">
          <Spinner />
        </div>
      ) : repos.error ? (
        <ErrorBox error={repos.error} />
      ) : noRepos ? (
        <EmptyState
          icon={<FolderGit2 />}
          title="No GitHub repo is connected"
          action={
            <Link to={`/p/${projectSlug}/repos`} className={buttonClass("primary")} onClick={onClose}>
              Connect a repo
            </Link>
          }
        >
          Connect a repo to this project first. Then you can create issues in it from here.
        </EmptyState>
      ) : noToken ? (
        <EmptyState
          icon={<KeyRound />}
          title="Add your GitHub token first"
          action={
            <Link to="/settings" className={buttonClass("primary")} onClick={onClose}>
              Open Account settings
            </Link>
          }
        >
          Cairn creates the issue with your own GitHub account, so it needs your token. It is stored encrypted and never shown again.
        </EmptyState>
      ) : (
        <form id="gh-issue-form" onSubmit={submit} className="space-y-4">
          <Select label="Repository" value={repo} onChange={(e) => setRepo(e.target.value)} options={(repos.data ?? []).map((r) => ({ value: r.key, label: r.key }))} />
          <Input label="Title" required maxLength={256} value={title} onChange={(e) => setTitle(e.target.value)} />
          <Textarea
            label="Text"
            rows={10}
            value={body}
            onChange={(e) => setBody(e.target.value)}
            className="font-mono text-meta"
            hint={token.data?.login ? `Created as @${token.data.login} on GitHub. The text ends with a link back to this page.` : "The text ends with a link back to this page."}
          />
          <ErrorBox error={create.error} />
          {draft.error && <ErrorBox error={draft.error} title="Could not load the text of this page" />}
        </form>
      )}
    </Modal>
  );
}
