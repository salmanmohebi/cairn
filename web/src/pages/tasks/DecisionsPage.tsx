/** Decisions log: what the team decided and why (module D). */
import { Plus } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { useDecisions } from "@/api/tasks";
import { ActorBadge, Button, ErrorBox, PageHeader, PageSpinner, formatDate } from "@/components";
import { LiteEmpty, LiteList, LiteRow, LiteSearch, QuietStatus, Segmented } from "@/layout/LiteParts";
import { NewDecisionModal } from "./decisionShared";

/** Decisions in Cairn Lite (layout/lite.ts): "In force" (accepted) first by default, a search box
 * and one primary action. */
export default function DecisionsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [params, setParams] = useSearchParams();
  const [creating, setCreating] = useState(false);
  const show = params.get("status") === "accepted" ? "accepted" : params.get("status") === "proposed" ? "proposed" : "all";
  const q = params.get("q") ?? "";
  const setParam = (k: string, v: string) => {
    const next = new URLSearchParams(params);
    if (v) next.set(k, v);
    else next.delete(k);
    setParams(next, { replace: true });
  };
  const { data, isLoading, error } = useDecisions(slug, { status: show === "all" ? undefined : show, q: q || undefined, sort: "-number", limit: 200 });
  const items = data?.items ?? [];
  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="Decisions"
        description="What the team decided and why. Each decision keeps its context and the options we did not take."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={16} />} onClick={() => setCreating(true)}>
              New decision
            </Button>
          )
        }
      />
      <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-center">
        <Segmented
          label="Show"
          value={show}
          onChange={(v) => setParam("status", v === "all" ? "" : v)}
          options={[
            { value: "all", label: "All" },
            { value: "accepted", label: "Accepted" },
            { value: "proposed", label: "Proposed" },
          ]}
        />
        <LiteSearch value={q} onChange={(v) => setParam("q", v)} placeholder="Search decisions" className="sm:ml-auto sm:w-64" />
      </div>
      {isLoading && <PageSpinner label="Loading decisions…" />}
      {error && <ErrorBox error={error} />}
      {data && items.length === 0 && (
        <LiteEmpty>{q || show !== "all" ? "No decisions match." : "No decisions yet. Write down important choices with the reason, so new people know why things are the way they are."}</LiteEmpty>
      )}
      {items.length > 0 && (
        <LiteList>
          {items.map((d) => {
            // wikilinks show their label ("[[file|Weekly sync]]" -> "Weekly sync"), then no Markdown marks
            const summary = (d.decision || d.context)
              .replace(/\[\[[^\]|]*\|([^\]]+)\]\]/g, "$1")
              .replace(/\[\[(?:[a-z_]+:)?([^\]]+)\]\]/g, "$1")
              .replace(/[#*_`>[\]]/g, "")
              .trim();
            return (
              <LiteRow
                key={d.id}
                to={`/p/${slug}/decisions/${d.number}`}
                dim={d.status === "superseded" || d.status === "rejected"}
                title={
                  <>
                    <span className="mr-1.5 font-normal text-muted">D{d.number}</span>
                    {d.title}
                  </>
                }
                sub={summary || undefined}
                meta={
                  <>
                    <ActorBadge actor={d.created_by} size="sm" showAvatar={false} />
                    {d.decided_on && (
                      <>
                        <span aria-hidden>·</span>
                        <span>{formatDate(d.decided_on + "T00:00:00")}</span>
                      </>
                    )}
                    {d.superseded_by && (
                      <>
                        <span aria-hidden>·</span>
                        <span>replaced by D{d.superseded_by.number}</span>
                      </>
                    )}
                  </>
                }
                right={<QuietStatus status={d.status} />}
              />
            );
          })}
        </LiteList>
      )}
      <NewDecisionModal open={creating} onClose={() => setCreating(false)} projectSlug={slug} />
    </div>
  );
}

