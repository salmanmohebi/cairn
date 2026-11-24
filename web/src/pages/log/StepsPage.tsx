/**
 * All steps (Experiments › All steps): every logged step as one calm list, newest first. The
 * quick way to see what was tried, and above all what did not work, so nobody repeats it.
 * Steps come from people ("Log a step"), from agents (log_step) and from `cairn run`.
 */
import { Plus } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { useSteps } from "@/api/log";
import { Button, ErrorBox, PageHeader, PageSpinner } from "@/components";
import { LiteEmpty, LiteList, LiteSearch, Segmented } from "@/layout/LiteParts";
import { openLogStep } from "@/layout/logStep";
import { NewItemsBanner } from "@/layout/NewItemsBanner";
import { StepRow } from "../experiments/rows";

const PAGE = 50;

type Show = "all" | "failed";
type Who = "" | "user" | "agent";

export default function StepsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [params, setParams] = useSearchParams();
  const show: Show = params.get("status") === "failed,abandoned" ? "failed" : "all";
  const who = (["user", "agent"].includes(params.get("who") ?? "") ? params.get("who") : "") as Who;
  const q = params.get("q") ?? "";
  const [limit, setLimit] = useState(PAGE);
  const set = (k: string, v: string) => {
    const next = new URLSearchParams(params);
    if (v) next.set(k, v);
    else next.delete(k);
    setParams(next, { replace: true });
    setLimit(PAGE);
  };
  const { data, isLoading, error, isFetching } = useSteps(slug, { status: show === "failed" ? "failed,abandoned" : undefined, actor_kind: who || undefined, q: q || undefined, limit });
  const items = data?.items ?? [];

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="All steps"
        breadcrumbs={[{ label: "Experiments", to: `/p/${slug}/experiments` }, { label: "All steps" }]}
        description="What was done, why and how, newest first. Agents and “cairn run” log steps too."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={15} />} onClick={() => openLogStep()}>
              Log a step
            </Button>
          )
        }
      />
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Segmented<Show>
          label="Show"
          value={show}
          onChange={(v) => set("status", v === "failed" ? "failed,abandoned" : "")}
          options={[
            { value: "all", label: "All" },
            { value: "failed", label: "Did not work" },
          ]}
        />
        <Segmented<Who>
          label="Who"
          value={who}
          onChange={(v) => set("who", v)}
          options={[
            { value: "", label: "Everyone" },
            { value: "user", label: "People" },
            { value: "agent", label: "Agents" },
          ]}
        />
        <LiteSearch value={q} onChange={(v) => set("q", v)} placeholder="Search steps" className="w-full sm:ml-auto sm:w-56" />
      </div>
      <NewItemsBanner slug={slug} list="steps" />
      {error ? (
        <ErrorBox error={error} />
      ) : isLoading ? (
        <PageSpinner />
      ) : items.length === 0 ? (
        <LiteEmpty>{q || who || show !== "all" ? "No steps match." : "No steps yet. Log what you do, or let your agent and “cairn run” log it for you."}</LiteEmpty>
      ) : (
        <>
          <LiteList>
            {items.map((s) => (
              <StepRow key={s.id} slug={slug} step={s} />
            ))}
          </LiteList>
          <div className="mt-3 flex items-center justify-between gap-3 text-xs text-muted">
            <span>
              {data!.total} step{data!.total === 1 ? "" : "s"}
              {data!.total > items.length && `, showing ${items.length}`}
            </span>
            {data!.total > items.length && (
              <Button size="sm" variant="ghost" loading={isFetching} onClick={() => setLimit((l) => l + PAGE)}>
                Show more
              </Button>
            )}
          </div>
        </>
      )}
    </div>
  );
}
