/**
 * Settings slot (module O): W&B API key card in Account settings (paste, test, delete; never shows the key).
 */
import { KeyRound } from "lucide-react";
import { useState, type FormEvent } from "react";
import { useMe } from "@/api/core";
import { useDeleteWandbKey, useSaveWandbKey, useTestWandbKey, useWandbKey } from "@/api/extras";
import { Badge, Button, Card, ErrorBox, Input, Spinner, TimeAgo } from "@/components";

export function WandbKeyCard(_props: Record<string, never>) {
  const { data: me } = useMe();
  const isPerson = !!me?.user && !me.agent;
  const { data, isLoading, error } = useWandbKey(isPerson);
  const save = useSaveWandbKey();
  const test = useTestWandbKey();
  const del = useDeleteWandbKey();
  const [key, setKey] = useState("");
  const [replacing, setReplacing] = useState(false);
  if (!isPerson) return null;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate(key.trim(), {
      onSuccess: () => {
        setKey("");
        setReplacing(false);
      },
    });
  };

  return (
    <Card
      title={
        <span className="inline-flex items-center gap-1.5">
          <KeyRound size={15} className="text-muted" /> Weights &amp; Biases
        </span>
      }
    >
      {error ? (
        <ErrorBox error={error} />
      ) : isLoading || !data ? (
        <Spinner label="Loading" />
      ) : (
        <div className="space-y-3">
          <p className="text-sm text-muted">
            Your W&amp;B API key lets Cairn read your runs: "Fetch from W&amp;B" on a run, and <code className="rounded bg-subtle px-1 text-xs">cairn import wandb</code>. Cairn stores it encrypted, only reads from W&amp;B, and never
            shows the key again.
          </p>
          {data.connected && !replacing ? (
            <>
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <Badge tone={data.error ? "warn" : "ok"}>{data.error ? "Problem" : "Connected"}</Badge>
                {data.login && (
                  <span>
                    as <span className="font-medium text-fg">{data.login}</span>
                    {data.entity && data.entity !== data.login && <span className="text-muted"> ({data.entity})</span>}
                  </span>
                )}
                {data.last4 && <span className="font-mono text-xs text-muted">…{data.last4}</span>}
                {data.checked_at && (
                  <span className="text-xs text-muted">
                    checked <TimeAgo date={data.checked_at} />
                  </span>
                )}
              </div>
              {data.error && <ErrorBox error={data.error} />}
              <div className="flex flex-wrap justify-end gap-2">
                <Button size="sm" loading={test.isPending} onClick={() => test.mutate()}>
                  Test
                </Button>
                <Button size="sm" onClick={() => setReplacing(true)}>
                  Replace key
                </Button>
                <Button size="sm" variant="ghost" className="text-danger" loading={del.isPending} onClick={() => del.mutate()}>
                  Remove
                </Button>
              </div>
              <ErrorBox error={test.error || del.error} />
            </>
          ) : (
            <form onSubmit={submit} className="space-y-3">
              {!replacing && data.error && <ErrorBox error={data.error} />}
              <Input
                label="API key"
                type="password"
                autoComplete="off"
                value={key}
                onChange={(e) => setKey(e.target.value)}
                hint={
                  <>
                    Find it on{" "}
                    <a href="https://wandb.ai/authorize" target="_blank" rel="noreferrer noopener" className="text-accent hover:underline">
                      wandb.ai/authorize
                    </a>
                    . Cairn checks it with W&amp;B before saving. When W&amp;B cannot be reached, nothing is saved: try again later.
                  </>
                }
              />
              <ErrorBox error={save.error} />
              <div className="flex justify-end gap-2">
                {replacing && (
                  <Button onClick={() => setReplacing(false)}>Cancel</Button>
                )}
                <Button type="submit" variant="primary" disabled={key.trim().length < 8} loading={save.isPending}>
                  Save key
                </Button>
              </div>
            </form>
          )}
        </div>
      )}
    </Card>
  );
}
