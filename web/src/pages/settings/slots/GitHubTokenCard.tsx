import { CircleCheck, ExternalLink, FolderGit2, TriangleAlert } from "lucide-react";
import { useState, type FormEvent } from "react";
import { useMe } from "@/api/core";
import { useDeleteGitHubToken, useGitHubToken, useSaveGitHubToken, useTestGitHubToken } from "@/api/github";
import { Badge, Button, Card, ErrorBox, Input, Spinner, TimeAgo } from "@/components";

/**
 * Settings slot (module K): your GitHub token, in Account settings. Paste, test, remove.
 * The token is stored encrypted and never shown again (only its last 4 characters).
 */
export function GitHubTokenCard(_props: Record<string, never>) {
  const { data: me } = useMe();
  const isPerson = !!me?.user && !me.agent;
  const status = useGitHubToken(isPerson);
  const save = useSaveGitHubToken();
  const test = useTestGitHubToken();
  const remove = useDeleteGitHubToken();
  const [value, setValue] = useState("");
  const [replacing, setReplacing] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);

  if (!isPerson) return null;
  const tok = status.data;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate(value.trim(), {
      onSuccess: () => {
        setValue("");
        setReplacing(false);
      },
    });
  };

  const form = (
    <form onSubmit={submit} className="space-y-3">
      <Input
        label={tok?.connected ? "New token" : "Personal access token"}
        type="password"
        autoComplete="off"
        spellCheck={false}
        placeholder="github_pat_… or ghp_…"
        value={value}
        onChange={(e) => setValue(e.target.value)}
        hint={
          <>
            Make a fine-grained token on{" "}
            <a href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-0.5 text-accent hover:underline">
              GitHub <ExternalLink size={11} aria-hidden />
            </a>{" "}
            with read access to your repos, and "Issues: read and write" to create issues from Cairn. Cairn checks it with GitHub. When GitHub cannot be reached, Cairn saves it and says it is not checked yet.
          </>
        }
      />
      <ErrorBox error={save.error} />
      <div className="flex justify-end gap-2">
        {replacing && (
          <Button
            onClick={() => {
              setReplacing(false);
              setValue("");
              save.reset();
            }}
          >
            Cancel
          </Button>
        )}
        <Button type="submit" variant="primary" disabled={value.trim().length < 8} loading={save.isPending}>
          Check and save
        </Button>
      </div>
    </form>
  );

  return (
    <Card
      title={
        <span className="inline-flex items-center gap-1.5">
          <FolderGit2 size={15} aria-hidden /> GitHub
        </span>
      }
    >
      <p className="mb-4 text-sm text-muted">
        Your token lets Cairn read your private repos and create GitHub issues as you. It is stored encrypted. Nobody can see it again, not even you.
      </p>
      {status.isLoading ? (
        <Spinner />
      ) : status.error ? (
        <ErrorBox error={status.error} />
      ) : tok?.connected && !replacing ? (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            {tok.error ? <TriangleAlert size={16} className="text-warn" aria-hidden /> : <CircleCheck size={16} className="text-ok" aria-hidden />}
            <span className="text-fg">{tok.login ? <>Connected as <strong>@{tok.login}</strong></> : "Token saved"}</span>
            {tok.last4 && <span className="font-mono text-xs text-muted">••••{tok.last4}</span>}
            {tok.token_kind && tok.token_kind !== "other" && <Badge>{tok.token_kind}</Badge>}
          </div>
          {tok.scopes.length > 0 && (
            <div className="flex flex-wrap items-center gap-1 text-xs text-muted">
              Scopes:
              {tok.scopes.map((s) => (
                <Badge key={s}>{s}</Badge>
              ))}
            </div>
          )}
          {tok.checked_at && (
            <p className="text-xs text-muted">
              Last checked <TimeAgo date={tok.checked_at} />
            </p>
          )}
          {tok.error && <ErrorBox error={tok.error} />}
          <ErrorBox error={test.error || remove.error} />
          <div className="flex flex-wrap justify-end gap-2">
            {confirmRemove ? (
              <>
                <span className="mr-auto self-center text-sm text-muted">Remove the token? Repos you connected will be read without it.</span>
                <Button onClick={() => setConfirmRemove(false)}>Keep it</Button>
                <Button variant="danger" loading={remove.isPending} onClick={() => remove.mutate(undefined, { onSuccess: () => setConfirmRemove(false) })}>
                  Remove
                </Button>
              </>
            ) : (
              <>
                <Button variant="ghost" onClick={() => setConfirmRemove(true)}>
                  Remove
                </Button>
                <Button onClick={() => setReplacing(true)}>Replace</Button>
                <Button loading={test.isPending} onClick={() => test.mutate()}>
                  Test
                </Button>
              </>
            )}
          </div>
        </div>
      ) : (
        form
      )}
    </Card>
  );
}
