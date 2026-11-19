/** Discussions: list of threads with category tabs, status filter and search (module J). */
import { MessagesSquare, Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router";
import { useProjectSlug } from "@/api/core";
import { CATEGORY_LABELS, THREAD_CATEGORIES, useThreads } from "@/api/talk";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { EmptyState } from "@/components/EmptyState";
import { ErrorBox } from "@/components/ErrorBox";
import { PageHeader } from "@/components/PageHeader";
import { FilterBar } from "@/components/FilterBar";
import { PageSpinner, Spinner } from "@/components/Spinner";
import { FormattingHelp } from "@/pages/docs/FormattingHelp";
import { NewThreadModal, ThreadRow, useTalkPerms } from "./shared";

const STATUS_FILTERS = [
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
  const debounced = (params.get("q") ?? "").trim();
  const [limit, setLimit] = useState(PAGE);
  const [creating, setCreating] = useState(params.get("new") === "1");

  useEffect(() => setLimit(PAGE), [category, status, debounced]);

  const setParam = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  };

  const { data, isLoading, error, isFetching } = useThreads(slug, { category: category || undefined, status: status || undefined, q: debounced || undefined, limit });
  const filtered = !!(category || status || debounced);

  return (
    <div>
      <PageHeader
        title="Discussions"
        description={
          <>
            Questions, proposals and talks of the team. <FormattingHelp />
          </>
        }
        actions={
          perms.canTalk && (
            <Button variant="primary" icon={<Plus size={16} />} onClick={() => setCreating(true)}>
              Start a discussion
            </Button>
          )
        }
      />
      <FilterBar
        search={{ value: debounced, onChange: (v) => setParam("q", v.trim()), placeholder: "Search discussions" }}
        filters={[
          { id: "category", label: "Kind", value: category, onChange: (v) => setParam("category", v), anyLabel: "All", options: THREAD_CATEGORIES.map((c) => ({ value: c, label: CATEGORY_LABELS[c], count: data?.categories[c] ?? 0 })) },
          { id: "status", label: "Status", value: status, onChange: (v) => setParam("status", v), options: STATUS_FILTERS },
        ]}
        onClear={() => setParams(new URLSearchParams(), { replace: true })}
        extra={isFetching && !isLoading ? <Spinner size={14} /> : undefined}
      />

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
              <Button onClick={() => setParams(new URLSearchParams(), { replace: true })}>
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
