/**
 * Ideas: the ideas (with votes) and the open questions (discussion threads) on one page, with a
 * simple "All / Ideas / Questions" filter. Old links to /discussions and /boards land here.
 */
import { Lightbulb, MessagesSquare, Plus } from "lucide-react";
import { useSearchParams } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { useIdeas } from "@/api/ideas";
import { useThreads } from "@/api/talk";
import { ActorBadge, Button, ErrorBox, PageHeader, PageSpinner, TimeAgo } from "@/components";
import { LiteEmpty, LiteList, LiteRow, LiteSearch, LiteSection, Segmented, QuietStatus, notShared, plainText } from "@/layout/LiteParts";
import { openNewItem } from "@/layout/newItem";
import { useTalkPerms } from "@/pages/talk/shared";
import { ForAgainstLine } from "../home/ForAgainstLine";
import { useForAgainst } from "../home/looseEndsApi";

type Show = "all" | "ideas" | "questions";

export default function IdeasPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const { canTalk } = useTalkPerms(slug);
  const [params, setParams] = useSearchParams();
  const show = (["ideas", "questions"].includes(params.get("show") ?? "") ? params.get("show") : "all") as Show;
  const q = params.get("q") ?? "";
  // closed and resolved questions are shown on request (the thread pages stay at /discussions/:n)
  const closed = params.get("closed") === "1";
  const set = (k: string, v: string) => {
    const next = new URLSearchParams(params);
    if (v) next.set(k, v);
    else next.delete(k);
    setParams(next, { replace: true });
  };

  const choices = [
    ...(canWrite ? [{ label: "Idea", icon: <Lightbulb size={15} className="text-muted" aria-hidden />, onClick: () => openNewItem("idea") }] : []),
    ...(canTalk ? [{ label: "Question", icon: <MessagesSquare size={15} className="text-muted" aria-hidden />, onClick: () => openNewItem("question") }] : []),
  ];
  // one main action ("New idea"); a question is a quiet secondary link
  const action =
    choices.length > 1 ? (
      <span className="flex items-center gap-3">
        <button type="button" onClick={choices[1].onClick} className="text-sm text-muted hover:text-accent">
          Ask a question
        </button>
        <Button variant="primary" icon={<Plus size={16} />} onClick={choices[0].onClick}>
          New idea
        </Button>
      </span>
    ) : choices.length === 1 ? (
      <Button variant="primary" icon={<Plus size={16} />} onClick={choices[0].onClick}>
        New {choices[0].label.toLowerCase()}
      </Button>
    ) : undefined;

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader title="Ideas" description="Ideas to try, and questions the team wants to answer." actions={action} />
      <div className="mb-6 flex flex-col gap-2 sm:flex-row sm:items-center">
        <Segmented<Show>
          label="Show"
          value={show}
          onChange={(v) => set("show", v === "all" ? "" : v)}
          options={[
            { value: "all", label: "All" },
            { value: "ideas", label: "Ideas" },
            { value: "questions", label: "Questions" },
          ]}
        />
        <LiteSearch value={q} onChange={(v) => set("q", v)} placeholder="Search ideas and questions" className="sm:ml-auto sm:w-64" />
      </div>
      <div>
        {show !== "questions" && <IdeaList slug={slug} q={q} />}
        {show !== "ideas" && <QuestionList slug={slug} q={q} closed={closed} onClosed={(v) => set("closed", v ? "1" : "")} />}
      </div>
    </div>
  );
}

function IdeaList({ slug, q }: { slug: string; q: string }) {
  const { data, isLoading, error } = useIdeas(slug, { sort: "score", q: q || undefined, status: "", tag: "", owner: "", parent: undefined });
  const items = data?.items ?? [];
  // "2 support (1 checked) · 1 contradicts": results linked as evidence (one request)
  const fa = useForAgainst(slug, items.map((i) => `idea:${i.id}`));
  if (notShared(error)) return null;
  return (
    <LiteSection id="ideas" title="Ideas" count={data?.total}>
      {isLoading ? (
        <PageSpinner />
      ) : error ? (
        <ErrorBox error={error} />
      ) : items.length === 0 ? (
        <LiteEmpty>{q ? "No ideas match." : "No ideas yet. Write one down early: it is cheap to add and easy to drop."}</LiteEmpty>
      ) : (
        <LiteList>
          {items.map((i) => (
            <LiteRow
              key={i.id}
              to={`/p/${slug}/ideas/${i.number}`}
              dim={i.status === "rejected" || i.status === "parked"}
              title={i.title}
              sub={i.body ? plainText(i.body) : undefined}
              meta={
                <>
                  <ActorBadge actor={i.created_by} size="sm" showAvatar={false} />
                  <span aria-hidden>·</span>
                  <TimeAgo date={i.created_at} />
                  {i.score !== 0 && (
                    <>
                      <span aria-hidden>·</span>
                      <span>
                        {i.score > 0 ? `+${i.score}` : i.score} {Math.abs(i.score) === 1 ? "vote" : "votes"}
                      </span>
                    </>
                  )}
                  {i.comment_count > 0 && (
                    <>
                      <span aria-hidden>·</span>
                      <span>
                        {i.comment_count} {i.comment_count === 1 ? "comment" : "comments"}
                      </span>
                    </>
                  )}
                  {fa[`idea:${i.id}`]?.line && (
                    <>
                      <span aria-hidden>·</span>
                      <ForAgainstLine fa={fa[`idea:${i.id}`]} className="text-fg" />
                    </>
                  )}
                </>
              }
              right={<QuietStatus status={i.status} />}
            />
          ))}
        </LiteList>
      )}
    </LiteSection>
  );
}

function QuestionList({ slug, q, closed, onClosed }: { slug: string; q: string; closed: boolean; onClosed: (v: boolean) => void }) {
  const { data, isLoading, error } = useThreads(slug, { status: closed ? undefined : "open,answered", q: q || undefined, limit: 50 });
  const items = data?.items ?? [];
  if (notShared(error)) return null;
  return (
    <LiteSection
      id="questions"
      title={closed ? "All questions" : "Open questions"}
      count={data?.total}
      action={
        <button type="button" onClick={() => onClosed(!closed)} className="text-sm text-muted hover:text-accent">
          {closed ? "Hide closed" : "Show closed"}
        </button>
      }
    >
      {isLoading ? (
        <PageSpinner />
      ) : error ? (
        <ErrorBox error={error} />
      ) : items.length === 0 ? (
        <LiteEmpty>{q ? "No questions match." : closed ? "No questions yet." : "No open questions. Ask one when you need the team to think with you."}</LiteEmpty>
      ) : (
        <LiteList>
          {items.map((t) => (
            <LiteRow
              key={t.id}
              to={`/p/${slug}/discussions/${t.number}`}
              title={t.title}
              sub={t.excerpt ? plainText(t.excerpt) : undefined}
              meta={
                <>
                  <ActorBadge actor={t.created_by} size="sm" showAvatar={false} />
                  <span aria-hidden>·</span>
                  <span>
                    {t.reply_count} {t.reply_count === 1 ? "reply" : "replies"}
                  </span>
                  <span aria-hidden>·</span>
                  <TimeAgo date={t.last_activity_at} />
                </>
              }
              right={<QuietStatus status={t.status} />}
            />
          ))}
        </LiteList>
      )}
    </LiteSection>
  );
}
