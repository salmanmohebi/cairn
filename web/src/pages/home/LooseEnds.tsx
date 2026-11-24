/**
 * Home "Loose ends" (graph design, Phase 2): gaps in the record that someone could close, from
 * fixed rules (src/cairn/loose_ends.py, no settings): a result without evidence, a result on one
 * run, an idea nobody tested, a run linked to nothing, ... At most 5 rows, then "Show all"
 * (in place). Each row has ONE cheap action and "Ignore" (for the team, with Undo). When there
 * is nothing loose the block is one closed line. Agents get the same list with MCP `gaps`.
 */
import { ChevronDown } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { Button, ButtonLink, ErrorBox } from "@/components";
import { typeLabel } from "@/components/EntityLink";
import { useUndoToast } from "@/components/UndoToast";
import { useIgnoreLooseEnd, useLooseEndAction, useLooseEnds, type LooseEnd } from "./looseEndsApi";

const ON_HOME = 5;

export function LooseEndsSection({ slug, canWrite }: { slug: string; canWrite: boolean }) {
  const { data, error } = useLooseEnds(slug);
  const [all, setAll] = useState(false);
  if (error || !data) return null; // advisory: Home still works without it
  const items = all ? data.items : data.items.slice(0, ON_HOME);
  if (data.total === 0) {
    return (
      <section id="loose-ends" className="mt-10" aria-label="Loose ends">
        <details className="group">
          <summary className="flex cursor-pointer list-none items-center gap-2 text-sm text-muted hover:text-fg [&::-webkit-details-marker]:hidden">
            <span className="font-semibold">Loose ends</span>
            <span>· none right now</span>
            <ChevronDown size={14} className="transition-transform group-open:rotate-180" aria-hidden />
          </summary>
          <p className="mt-2 text-sm text-muted">
            Every result has evidence and every idea is being tested.
            {data.ignored > 0 && ` ${data.ignored} ignored.`}
          </p>
        </details>
      </section>
    );
  }
  return (
    <section id="loose-ends" className="mt-10" aria-labelledby="loose-ends-title">
      <div className="mb-2 flex items-baseline justify-between gap-3">
        <h2 id="loose-ends-title" className="text-section text-fg">
          Loose ends
          <span className="ml-2 text-sm font-normal text-muted">{data.total}</span>
        </h2>
      </div>
      <p className="mb-2 text-meta text-muted">Small gaps in the record. Take one, or ignore it.</p>
      <ul className="divide-y divide-line border-y border-line">
        {items.map((it) => (
          <LooseEndRow key={`${it.rule}:${it.ref}`} slug={slug} item={it} canWrite={canWrite} />
        ))}
      </ul>
      {data.total > ON_HOME && (
        <button type="button" onClick={() => setAll((v) => !v)} className="mt-2 text-sm text-muted hover:text-accent" aria-expanded={all}>
          {all ? "Show fewer" : `Show all ${data.total}`}
        </button>
      )}
    </section>
  );
}

function LooseEndRow({ slug, item, canWrite }: { slug: string; item: LooseEnd; canWrite: boolean }) {
  const navigate = useNavigate();
  const ignore = useIgnoreLooseEnd(slug);
  const act = useLooseEndAction(slug);
  const undoToast = useUndoToast();
  const a = item.action;
  // "Plan a run" writes (editors only); the other actions just open the page that fixes it
  const writes = !!a.api;
  const onIgnore = () =>
    ignore.mutate(
      { rule: item.rule, ref: item.ref },
      {
        onSuccess: () =>
          undoToast({
            message: "Loose end ignored for the team",
            undo: () => ignore.mutateAsync({ rule: item.rule, ref: item.ref, undo: true }),
          }),
      },
    );
  return (
    <li className="flex flex-col gap-2 py-2.5 sm:flex-row sm:items-center sm:gap-3 sm:px-2" data-row>
      <div className="min-w-0 flex-1">
        <p className="flex min-w-0 items-baseline gap-2 text-sm">
          <span className="shrink-0 text-meta font-medium text-muted">{typeLabel(item.type)}</span>
          <Link to={item.url} className="min-w-0 truncate font-medium text-fg hover:text-accent">
            {item.title}
          </Link>
        </p>
        <p className="mt-0.5 text-meta text-muted">{item.why}</p>
        <ErrorBox error={act.error ?? ignore.error} className="mt-1" />
      </div>
      <div className="flex shrink-0 items-center gap-1">
        {writes ? (
          canWrite && (
            <Button size="sm" variant="secondary" loading={act.isPending} onClick={() => act.mutate(a, { onSuccess: (to) => navigate(to) })}>
              {a.label}
            </Button>
          )
        ) : (
          <ButtonLink to={a.url} size="sm" variant="secondary">
            {a.label}
          </ButtonLink>
        )}
        {canWrite && (
          <Button size="sm" variant="ghost" onClick={onIgnore} loading={ignore.isPending} title="Hide this row for everyone in the project (you can undo)">
            Ignore
          </Button>
        )}
      </div>
    </li>
  );
}
