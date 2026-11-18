/** Discussions: list of threads with category tabs, status filter and search (module J). */
import { MessagesSquare, Plus, Search } from "lucide-react";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router";
import { useProjectSlug } from "@/api/core";
import { CATEGORY_LABELS, THREAD_CATEGORIES, useThreads } from "@/api/talk";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { EmptyState } from "@/components/EmptyState";
import { ErrorBox } from "@/components/ErrorBox";
import { Input } from "@/components/Input";
import { PageHeader } from "@/components/PageHeader";
import { Select } from "@/components/Select";
import { PageSpinner, Spinner } from "@/components/Spinner";
import { Tabs } from "@/components/Tabs";
import { NewThreadModal, ThreadRow, useTalkPerms } from "./shared";

const STATUS_FILTERS = [
  { value: "", label: "Any status" },
  { value: "open,answered", label: "Active" },
  { value: "open", label: "Open" },
  { value: "answered", label: "Answered" },
  { value: "resolved", label: "Resolved" },
  { value: "closed", label: "Closed" },
];
const PAGE = 30;

export default function ThreadsPage() {
  const slug = useProjectSlug();
  const perms = useTalkPerms(slug);
  const [params, setParams] = useSearchParams();
  const category = params.get("category") ?? "";
  const status = params.get("status") ?? "";
  const [q, setQ] = useState(params.get("q") ?? "");
  const [debounced, setDebounced] = useState(q);
  const [limit, setLimit] = useState(PAGE);
  const [creating, setCreating] = useState(params.get("new") === "1");

  useEffect(() => {
    const t = setTimeout(() => setDebounced(q.trim()), 250);
    return () => clearTimeout(t);
  }, [q]);
  useEffect(() => setLimit(PAGE), [category, status, debounced]);

  const setParam = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  };

  const { data, isLoading, error, isFetching } = useThreads(slug, { category: category || undefined, status: status || undefined, q: debounced || undefined, limit });
  const allCount = Object.values(data?.categories ?? {}).reduce((a, b) => a + b, 0);
  const tabs = [
    { id: "", label: "All", count: data ? allCount : undefined },
    ...THREAD_CATEGORIES.map((c) => ({ id: c, label: CATEGORY_LABELS[c], count: data?.categories[c] ?? 0 })),
  ];
  const filtered = !!(category || status || debounced);

  return (
    <div>
      <PageHeader
        title="Discussions"
        description="Questions, proposals and talks of the team. Mention people with @, link anything with [[type:id]]."
        actions={
          perms.canTalk && (
            <Button variant="primary" icon={<Plus size={16} />} onClick={() => setCreating(true)}>
              Start a discussion
            </Button>
          )
        }
      />
      <Tabs tabs={tabs} value={category} onChange={(id) => setParam("category", id)} className="mb-4" />
      <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-center">
        <div className="relative flex-1">
          <Search size={15} className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted" aria-hidden />
          <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search discussions" className="pl-9" aria-label="Search discussions" />
        </div>
        <Select value={status} onChange={(e) => setParam("status", e.target.value)} options={STATUS_FILTERS} aria-label="Status" className="sm:w-44" />
        {isFetching && !isLoading && <Spinner size={14} />}
      </div>

      {isLoading ? (
        <PageSpinner />
      ) : error ? (
        <ErrorBox error={error} />
      ) : !data || data.items.length === 0 ? (
        <EmptyState
          icon={<MessagesSquare />}
          title={filtered ? "No discussions match" : "No discussions yet"}
          action={
            filtered ? (
              <Button
                onClick={() => {
                  setQ("");
                  setParams(new URLSearchParams(), { replace: true });
                }}
              >
                Clear filters
              </Button>
            ) : (
              perms.canTalk && (
                <Button variant="primary" icon={<Plus size={16} />} onClick={() => setCreating(true)}>
                  Start a discussion
                </Button>
              )
            )
          }
        >
          {filtered ? "Try another search or filter." : "Ask a question, propose a plan, or share news with the team."}
        </EmptyState>
      ) : (
        <Card flush>
          <ul className="divide-y divide-line">
            {data.items.map((t) => (
              <ThreadRow key={t.id} slug={slug} t={t} />
            ))}
          </ul>
          {data.total > data.items.length && (
            <div className="border-t border-line p-3 text-center">
              <Button size="sm" onClick={() => setLimit((l) => l + PAGE)} loading={isFetching}>
                Show more ({data.total - data.items.length} left)
              </Button>
            </div>
          )}
        </Card>
      )}
      <NewThreadModal slug={slug} open={creating} onClose={() => setCreating(false)} />
    </div>
  );
}
