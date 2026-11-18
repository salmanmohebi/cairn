import clsx from "clsx";
import { ArrowRight, Bug, CircleCheck, CircleDot, LifeBuoy, MoreHorizontal, Network, Pencil, Plus, RotateCcw, ShieldCheck, Trash, Wrench, X } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { ApiError } from "@/api/client";
import { ENTITY_LABELS, useCanWrite, useProject, useProjectSlug, type EntityType, type ImpactItem } from "@/api/core";
import { ISSUE_KIND_LABELS, ISSUE_STATUS_LABELS, useAddAffects, useDeleteIssue, useImpact, useIssue, useRemoveAffects, useUpdateIssue, type Issue, type IssueStatus } from "@/api/data";
import {
  ActorBadge,
  Badge,
  Button,
  ButtonLink,
  Card,
  EmptyState,
  EntityPageShell,
  ErrorBox,
  Markdown,
  Menu,
  Modal,
  PageSpinner,
  SideProp,
  StageBadge,
  StatusBadge,
  Tabs,
  TimeAgo,
  useTabParam,
} from "@/components";
import { EntityPicker } from "./EntityPicker";
import { IssueFormModal } from "./IssueForm";
import { SeverityBadge } from "./IssuesPage";

const VIA_LABEL: Record<string, string> = {
  affects: "directly affected",
  derived_from: "made from it",
  produced_by: "produced from it",
  evidence: "uses it as evidence",
  mentions: "mentions it",
};

type Transition = { to: IssueStatus; label: string; icon: ReactNode; variant?: "primary" | "secondary" };

function transitions(status: IssueStatus): Transition[] {
  switch (status) {
    case "open":
      return [
        { to: "confirmed", label: "Confirm", icon: <ShieldCheck size={14} /> },
        { to: "fixed", label: "Mark fixed", icon: <CircleCheck size={14} />, variant: "primary" },
      ];
    case "confirmed":
      return [{ to: "fixed", label: "Mark fixed", icon: <CircleCheck size={14} />, variant: "primary" }];
    default:
      return [{ to: "open", label: "Reopen", icon: <RotateCcw size={14} /> }];
  }
}

function AffectsSection({ slug, issue, canWrite }: { slug: string; issue: Issue; canWrite: boolean }) {
  const add = useAddAffects(slug, issue.number);
  const remove = useRemoveAffects(slug, issue.number);
  const [picking, setPicking] = useState(false);
  return (
    <Card
      title={`Affects (${issue.affects.length})`}
      actions={
        canWrite && (
          <Button size="sm" icon={<Plus size={14} />} onClick={() => setPicking(true)}>
            Add
          </Button>
        )
      }
      flush
    >
      {issue.affects.length === 0 ? (
        <p className="px-4 py-3 text-sm text-muted">Nothing yet. Add the datasets, pointers, runs or results this issue affects, to see its impact.</p>
      ) : (
        <ul className="divide-y divide-line">
          {issue.affects.map((a) => (
            <li key={a.link_id} className="group flex items-center gap-2 px-4 py-2.5 text-sm">
              <span className="shrink-0 rounded bg-subtle px-1.5 text-[10px] uppercase text-muted">{ENTITY_LABELS[a.target.type] ?? a.target.type}</span>
              <Link to={a.target.url} className="min-w-0 flex-1 truncate font-medium hover:text-accent hover:underline">
                {a.target.title}
              </Link>
              {a.note && <span className="hidden truncate text-xs text-muted sm:inline">{a.note}</span>}
              {a.target.status && <StatusBadge status={a.target.status} />}
              {canWrite && (
                <button
                  type="button"
                  aria-label={`Remove ${a.target.title}`}
                  onClick={() => remove.mutate(a.link_id)}
                  className="shrink-0 rounded p-1 text-muted hover:bg-subtle hover:text-danger sm:invisible sm:group-hover:visible"
                >
                  <X size={14} />
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {(add.error || remove.error) && <ErrorBox error={add.error ?? remove.error} className="m-3" />}
      <Modal open={picking} onClose={() => setPicking(false)} title="What does this issue affect?" size="lg">
        <div className="space-y-3">
          <EntityPicker
            projectSlug={slug}
            exclude={issue.affects.map((a) => `${a.target.type}:${a.target.id}`)}
            onPick={(p) => add.mutate({ type: p.type, id: p.id }, { onSuccess: () => setPicking(false) })}
          />
          {add.isPending && <p className="text-sm text-muted">Adding…</p>}
          {add.error && <ErrorBox error={add.error} />}
        </div>
      </Modal>
    </Card>
  );
}

function PathChain({ path, titles }: { path: ImpactItem["path"]; titles: Map<string, string> }) {
  return (
    <span className="flex flex-wrap items-center gap-1 text-xs text-muted">
      {path.map((p, i) => (
        <span key={`${p.type}:${p.id}:${i}`} className="inline-flex items-center gap-1">
          {i > 0 && <ArrowRight size={11} aria-hidden />}
          <span className="max-w-40 truncate rounded bg-subtle px-1.5 py-0.5" title={titles.get(`${p.type}:${p.id}`)}>
            <span className="uppercase">{ENTITY_LABELS[p.type as EntityType] ?? p.type}</span> {titles.get(`${p.type}:${p.id}`) ?? ""}
          </span>
        </span>
      ))}
    </span>
  );
}

/** Everything downstream of the issue, grouped by distance (core links.impact). */
function ImpactTab({ slug, issue }: { slug: string; issue: Issue }) {
  const { data, isLoading, error } = useImpact(slug, "issue", issue.id);
  const items = data?.items ?? [];
  const titles = useMemo(() => {
    const m = new Map<string, string>([[`issue:${issue.id}`, `#${issue.number}`]]);
    for (const i of items) m.set(`${i.type}:${i.id}`, i.title);
    return m;
  }, [items, issue.id, issue.number]);
  const byDepth = useMemo(() => {
    const g = new Map<number, ImpactItem[]>();
    for (const i of items) g.set(i.depth, [...(g.get(i.depth) ?? []), i]);
    return [...g.entries()].sort((a, b) => a[0] - b[0]);
  }, [items]);
  const counts = useMemo(() => {
    const c = new Map<string, number>();
    for (const i of items) c.set(i.type, (c.get(i.type) ?? 0) + 1);
    return [...c.entries()];
  }, [items]);

  if (error) return <ErrorBox error={error} />;
  if (isLoading) return <PageSpinner />;
  if (items.length === 0)
    return (
      <EmptyState icon={<Network />} title="No known impact yet">
        Add what this issue affects. Cairn then follows the links: what was made from it (datasets, steps, runs), the results that use those as evidence, and the docs and decisions that mention them.
      </EmptyState>
    );
  return (
    <div className="space-y-4">
      <div className="rounded-lg border border-warn/40 bg-warn-soft p-3 text-sm">
        <p className="font-medium text-warn">
          This issue may affect {items.length} item{items.length === 1 ? "" : "s"}
        </p>
        <p className="mt-1 flex flex-wrap gap-1.5">
          {counts.map(([t, n]) => (
            <Badge key={t}>
              {n} {ENTITY_LABELS[t as EntityType] ?? t}
              {n === 1 ? "" : "s"}
            </Badge>
          ))}
        </p>
      </div>
      {byDepth.map(([depth, group]) => (
        <section key={depth}>
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted">{depth === 1 ? "Directly affected" : `${depth} steps away`}</h3>
          <ul className="space-y-2">
            {group.map((i) => (
              <li key={`${i.type}:${i.id}`} className="rounded-lg border border-line bg-surface p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="shrink-0 rounded bg-subtle px-1.5 text-[10px] uppercase text-muted">{ENTITY_LABELS[i.type] ?? i.type}</span>
                  <Link to={i.url} className="min-w-0 flex-1 truncate font-medium hover:text-accent hover:underline">
                    {i.title}
                  </Link>
                  <span className="text-xs text-muted">{VIA_LABEL[i.via] ?? i.via}</span>
                </div>
                {i.path.length > 2 && (
                  <div className="mt-2">
                    <PathChain path={i.path} titles={titles} />
                  </div>
                )}
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

export default function IssuePage() {
  const slug = useProjectSlug();
  const { number } = useParams();
  const navigate = useNavigate();
  const canWrite = useCanWrite(slug);
  const { data: project } = useProject(slug);
  const { data: issue, isLoading, error } = useIssue(slug, number);
  const update = useUpdateIssue(slug, number ?? "");
  const del = useDeleteIssue(slug);
  const impact = useImpact(slug, "issue", issue?.id);
  const [tab, setTab] = useTabParam("details");
  const [editing, setEditing] = useState(false);

  if (isLoading) return <PageSpinner />;
  if (error || !issue)
    return (
      <div className="space-y-4">
        <ErrorBox error={error ?? "Issue not found"} title={error instanceof ApiError && error.status === 404 ? `Issue #${number} does not exist` : undefined} />
        <ButtonLink to={`/p/${slug}/issues`}>Back to issues</ButtonLink>
      </div>
    );

  const isOwner = project?.my_role === "owner" && canWrite;
  const closed = !["open", "confirmed"].includes(issue.status);
  const moreItems = [
    ...(issue.status !== "wontfix" ? [{ label: "Won't fix", icon: <CircleDot size={14} />, onClick: () => update.mutate({ status: "wontfix" }) }] : []),
    ...(issue.status !== "closed" ? [{ label: "Close", icon: <CircleDot size={14} />, onClick: () => update.mutate({ status: "closed" }) }] : []),
    ...(isOwner
      ? [
          { divider: true as const },
          {
            label: "Delete issue",
            icon: <Trash size={14} />,
            danger: true,
            onClick: () => window.confirm(`Delete issue #${issue.number}? Closing it is usually better. The log keeps a record.`) && del.mutate(issue.number, { onSuccess: () => navigate(`/p/${slug}/issues`) }),
          },
        ]
      : []),
  ];

  return (
    <EntityPageShell
      projectSlug={slug}
      targetType="issue"
      targetId={issue.id}
      title={
        <span className={clsx(closed && "text-muted")}>
          <span className="font-mono font-normal text-muted">#{issue.number}</span> {issue.title}
        </span>
      }
      breadcrumbs={[
        { label: "Issues", to: `/p/${slug}/issues` },
        { label: `#${issue.number}` },
      ]}
      badges={
        <>
          <StatusBadge status={issue.status} />
          <SeverityBadge severity={issue.severity} />
          <Badge icon={<Bug size={11} />}>{ISSUE_KIND_LABELS[issue.kind]}</Badge>
          {issue.stage && <StageBadge stage={issue.stage} />}
        </>
      }
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-1">
          Reported by <ActorBadge actor={issue.created_by} size="sm" /> <TimeAgo date={issue.created_at} />
        </span>
      }
      actions={
        canWrite && (
          <>
            {transitions(issue.status).map((t) => (
              <Button key={t.to} variant={t.variant ?? "secondary"} icon={t.icon} loading={update.isPending && update.variables?.status === t.to} onClick={() => update.mutate({ status: t.to })}>
                {t.label}
              </Button>
            ))}
            <Button icon={<Pencil size={14} />} onClick={() => setEditing(true)}>
              Edit
            </Button>
            <Menu
              label="More actions"
              trigger={
                <span className="inline-flex h-9 w-9 items-center justify-center rounded-md border border-line bg-surface text-muted hover:bg-subtle">
                  <MoreHorizontal size={16} />
                </span>
              }
              items={moreItems}
            />
          </>
        )
      }
      side={
        <section>
          <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">Details</h3>
          <SideProp label="Status">{ISSUE_STATUS_LABELS[issue.status]}</SideProp>
          <SideProp label="Severity">
            <SeverityBadge severity={issue.severity} />
          </SideProp>
          <SideProp label="Kind">{ISSUE_KIND_LABELS[issue.kind]}</SideProp>
          <SideProp label="Stage">{issue.stage ? <StageBadge stage={issue.stage} /> : <span className="text-muted">—</span>}</SideProp>
          <SideProp label="Assignee">{issue.assignee ? issue.assignee.name : <span className="text-muted">nobody</span>}</SideProp>
          <SideProp label="Updated">
            <TimeAgo date={issue.updated_at} />
          </SideProp>
          {(update.error || del.error) && <ErrorBox error={update.error ?? del.error} className="mt-2" />}
        </section>
      }
    >
      <Tabs
        tabs={[
          { id: "details", label: "Details", icon: <Bug size={14} /> },
          { id: "impact", label: "Impact", icon: <Network size={14} />, count: impact.data?.total },
        ]}
        value={tab}
        onChange={setTab}
      />
      {tab === "impact" ? (
        <ImpactTab slug={slug} issue={issue} />
      ) : (
        <div className="space-y-5">
          {issue.body ? (
            <Markdown projectSlug={slug}>{issue.body}</Markdown>
          ) : (
            <p className="text-sm text-muted italic">No description.</p>
          )}
          {issue.workaround ? (
            <div className="rounded-lg border border-ok/40 bg-ok-soft p-4">
              <p className="mb-1 flex items-center gap-1.5 text-sm font-semibold text-ok">
                <LifeBuoy size={15} aria-hidden /> Workaround
              </p>
              <div className="text-fg">
                <Markdown projectSlug={slug} compact>
                  {issue.workaround}
                </Markdown>
              </div>
            </div>
          ) : (
            !closed &&
            canWrite && (
              <button type="button" onClick={() => setEditing(true)} className="text-sm text-accent hover:underline">
                + Add a workaround
              </button>
            )
          )}
          <AffectsSection slug={slug} issue={issue} canWrite={canWrite} />
          {issue.fixed_by.length > 0 && (
            <Card title="Fixed by" flush>
              <ul className="divide-y divide-line">
                {issue.fixed_by.map((f) => (
                  <li key={`${f.type}:${f.id}`} className="flex items-center gap-2 px-4 py-2.5 text-sm">
                    <Wrench size={14} className="shrink-0 text-ok" aria-hidden />
                    <span className="shrink-0 rounded bg-subtle px-1.5 text-[10px] uppercase text-muted">{ENTITY_LABELS[f.type] ?? f.type}</span>
                    <Link to={f.url} className="min-w-0 flex-1 truncate font-medium hover:text-accent hover:underline">
                      {f.title}
                    </Link>
                  </li>
                ))}
              </ul>
            </Card>
          )}
        </div>
      )}
      <IssueFormModal open={editing} onClose={() => setEditing(false)} projectSlug={slug} issue={issue} goToCreated={false} />
    </EntityPageShell>
  );
}
