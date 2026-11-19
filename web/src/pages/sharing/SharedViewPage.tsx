import clsx from "clsx";
import { ChevronLeft, FileText, KeyRound, Link2Off, MessageSquare, Play, Send } from "lucide-react";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";
import { ApiError } from "@/api/client";
import { typeLabel as sharedTypeLabel } from "@/components/EntityLink";
import {
  SECTION_LABELS,
  getShareKey,
  setShareKey,
  unlockShare,
  useAddShareComment,
  useShareComments,
  useShareItem,
  useShareView,
  type ShareItemRef,
  type ShareView,
} from "@/api/sharing";
import { Badge, Button, DocumentView, EmptyState, ErrorBox, Input, PageSpinner, Textarea, TimeAgo } from "@/components";
import { formatDate } from "@/components/TimeAgo";
import { CairnMark } from "@/layout/Logo";
import { DECK_CSS, PresentMode, SlideFrame, deckSlides } from "../status/deck";
import { SharedStory } from "./SharedStory";

/**
 * /s/:token and /s/:token/i/<type>/<id>: what someone shared from a Cairn project. No account
 * needed. Minimal layout: project name, the shared items, the document view, and comments when
 * the link allows them. Links to things that are not shared show as "private item".
 */
export default function SharedViewPage() {
  const params = useParams();
  const token = params.token ?? "";
  const rest = params["*"] ?? "";
  const [key, setKey] = useState(() => getShareKey(token));
  const { data: view, isLoading, error } = useShareView(token, key);

  useEffect(() => {
    document.title = view?.title ? `${view.title} · Cairn` : "Shared with you · Cairn";
  }, [view?.title]);

  if (isLoading) return <PageSpinner />;
  if (!view) return <Broken error={error} />;
  if (view.locked) {
    return (
      <PasswordGate
        token={token}
        onUnlocked={(k) => {
          setShareKey(token, k);
          setKey(k);
        }}
      />
    );
  }
  // the item in the URL: /s/:token/i/<type>/<id...>
  const m = rest.match(/^i\/([^/]+)\/(.+)$/);
  // a link to the Story part shows the path with zoom (stages, chapters, items)
  const story = view.kind === "section" && view.section === "story";
  const single = view.items.length === 1 && !story ? view.items[0] : null;
  const current = m ? { type: m[1], id: decodeURIComponent(m[2]) } : single ? { type: single.type, id: single.id } : null;
  return (
    <div>
      <Header view={view} />
      {story && !current ? (
        <SharedStory token={token} shareKey={key} />
      ) : story && current ? (
        <div>
          <Link to={`/s/${token}`} className="mb-3 inline-flex items-center gap-1 text-sm text-accent hover:underline">
            <ChevronLeft size={15} /> Back to the story
          </Link>
          <SharedItem token={token} shareKey={key} type={current.type} id={current.id} allowComments={view.allow_comments} />
        </div>
      ) : view.items.length === 0 ? (
        <EmptyState icon={<FileText />} title="Nothing here yet">
          This link shows {view.section ? `the ${SECTION_LABELS[view.section]?.toLowerCase() ?? view.section} of the project` : "some items"}, but there is nothing to show yet.
        </EmptyState>
      ) : current ? (
        <div className={clsx(view.items.length > 1 && "lg:grid lg:grid-cols-[16rem_1fr] lg:gap-6")}>
          {view.items.length > 1 && (
            <>
              <Link to={`/s/${token}`} className="mb-3 inline-flex items-center gap-1 text-sm text-accent hover:underline lg:hidden">
                <ChevronLeft size={15} /> All shared items
              </Link>
              <aside className="hidden lg:block">
                <ItemList token={token} items={view.items} current={current} />
              </aside>
            </>
          )}
          <SharedItem token={token} shareKey={key} type={current.type} id={current.id} allowComments={view.allow_comments} />
        </div>
      ) : (
        <ItemList token={token} items={view.items} current={null} large />
      )}
      <footer className="mt-12 border-t border-line pt-4 text-center text-xs text-muted">
        Shared from a Cairn project. You see only what was shared with you.
        {view.expires_at && (
          <>
            {" "}
            This link works until {formatDate(view.expires_at)} (<TimeAgo date={view.expires_at} />).
          </>
        )}
      </footer>
    </div>
  );
}

function Header({ view }: { view: ShareView }) {
  return (
    <header className="mb-6 flex items-start gap-3 border-b border-line pb-4">
      <CairnMark size={28} />
      <div className="min-w-0">
        <p className="text-xs font-medium tracking-wide text-muted uppercase">{view.project_name}</p>
        <h1 className="text-xl font-semibold text-fg sm:text-2xl">{view.title}</h1>
        <div className="mt-1 flex flex-wrap gap-1.5">
          {view.kind === "section" && view.section && <Badge>{SECTION_LABELS[view.section] ?? view.section}</Badge>}
          {view.allow_comments ? (
            <Badge tone="info" icon={<MessageSquare size={11} />}>
              you can read and comment
            </Badge>
          ) : (
            <Badge>read only</Badge>
          )}
        </div>
      </div>
    </header>
  );
}

function typeLabel(type: string): string {
  if (type === "project") return "Start here";
  return sharedTypeLabel(type);
}

function ItemList({ token, items, current, large }: { token: string; items: ShareItemRef[]; current: { type: string; id: string } | null; large?: boolean }) {
  return (
    <nav aria-label="Shared items">
      <ul className={clsx(large ? "divide-y divide-line rounded-lg border border-line bg-surface" : "space-y-0.5")}>
        {items.map((it) => {
          const active = current && current.type === it.type && current.id === it.id;
          return (
            <li key={`${it.type}:${it.id}`}>
              <Link
                to={`/s/${token}/i/${it.type}/${it.id.split("/").map(encodeURIComponent).join("/")}`}
                className={clsx(
                  "flex items-center gap-2 text-sm",
                  large ? "px-4 py-3 hover:bg-subtle" : "rounded-md px-2.5 py-1.5",
                  active ? "bg-accent-soft font-medium text-accent" : "text-fg hover:bg-subtle",
                )}
              >
                <span className="min-w-0 flex-1 truncate">{it.type === "project" ? "Start here" : it.title}</span>
                <span className="shrink-0 text-xs text-muted">{typeLabel(it.type)}</span>
                {large && it.status && <Badge>{it.status}</Badge>}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

function SharedItem({ token, shareKey, type, id, allowComments }: { token: string; shareKey: string; type: string; id: string; allowComments: boolean }) {
  const { data: item, isLoading, error } = useShareItem(token, shareKey, type, id);
  if (isLoading) return <PageSpinner />;
  if (!item) {
    const notPart = error instanceof ApiError && error.status === 404;
    return notPart ? (
      <EmptyState icon={<Link2Off />} title="Private item">
        This item is not part of the link.
      </EmptyState>
    ) : (
      <ErrorBox error={error} />
    );
  }
  // a deck (presentations/<name>.md) opens in present mode (SPEC-V2 P.2)
  if (item.type === "file" && /^presentations\/[^/]+\.md$/.test(item.id)) return <SharedDeck token={token} title={item.title} markdown={item.markdown} />;
  // comments in the margin of the document view (module N); the plain list only when there is no text
  const withComments = allowComments && item.comments_allowed;
  return (
    <article className="min-w-0">
      <div className="mb-4">
        <p className="text-xs text-muted">{typeLabel(item.type)}</p>
        <h2 className="text-lg font-semibold text-fg sm:text-xl">{item.title}</h2>
        {(item.fields.length > 0 || item.updated_at) && (
          <div className="mt-2 flex flex-wrap items-center gap-1.5 text-xs text-muted">
            {item.fields.map((f) => (
              <Badge key={f.label}>
                {f.label}: {f.value}
              </Badge>
            ))}
            {item.updated_at && (
              <span>
                updated <TimeAgo date={item.updated_at} />
              </span>
            )}
          </div>
        )}
      </div>
      <div className="rounded-lg border border-line bg-surface p-4 shadow-xs sm:p-8">
        {item.markdown.trim() ? (
          <DocumentView projectSlug="" markdown={item.markdown} target={{ type: item.type, id: item.id }} comments={withComments} shareToken={token} />
        ) : (
          <p className="text-sm text-muted italic">No text yet.</p>
        )}
      </div>
      {withComments && !item.markdown.trim() && <SharedComments token={token} shareKey={shareKey} type={item.type} id={item.id} />}
    </article>
  );
}

/** A shared deck: starts in present mode; Stop shows all slides, click one to present from there. */
function SharedDeck({ token, title, markdown }: { token: string; title: string; markdown: string }) {
  const slides = useMemo(() => deckSlides(withDeckDefaults(markdown)), [markdown]);
  const [presenting, setPresenting] = useState<number | null>(slides.length > 0 ? 0 : null);
  const stop = useCallback(() => setPresenting(null), []);
  return (
    <article className="min-w-0">
      <style>{DECK_CSS}</style>
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-xs text-muted">Presentation</p>
          <h2 className="text-lg font-semibold text-fg sm:text-xl">{title}</h2>
          <p className="text-xs text-muted">{slides.length === 1 ? "1 slide" : `${slides.length} slides`}</p>
        </div>
        <Button variant="primary" icon={<Play size={15} />} disabled={slides.length === 0} onClick={() => setPresenting(0)}>
          Present
        </Button>
      </div>
      {slides.length === 0 ? (
        <p className="text-sm text-muted italic">No slides yet.</p>
      ) : (
        <ol className="deck-print-area grid gap-6 lg:grid-cols-2">
          {slides.map((s, i) => (
            <li key={i} className="deck-print-slide">
              <button type="button" onClick={() => setPresenting(i)} className="group block w-full text-left" aria-label={`Present from slide ${i + 1}`}>
                <SlideFrame slide={s} slug="" shareToken={token} />
              </button>
              <p className="deck-no-print mt-1 text-xs text-muted tabular-nums">{i + 1}</p>
            </li>
          ))}
        </ol>
      )}
      {presenting !== null && <PresentMode slides={slides} slug="" shareToken={token} start={presenting} onClose={stop} />}
    </article>
  );
}

/**
 * The share API may send a deck without its front matter. Then Marp would use its plain default
 * theme. Use the Cairn theme and slide numbers, like a new deck in the app (SPEC-V2 P.2).
 */
function withDeckDefaults(markdown: string): string {
  if (/^\uFEFF?---\r?\n/.test(markdown)) return markdown;
  return `---\nmarp: true\ntheme: cairn\npaginate: true\n---\n\n${markdown}`;
}

const NAME_STORE = "cairn.share-name";

function SharedComments({ token, shareKey, type, id }: { token: string; shareKey: string; type: string; id: string }) {
  const { data: comments, isLoading, error } = useShareComments(token, shareKey, type, id, true);
  const add = useAddShareComment(token, shareKey, type, id);
  const [name, setName] = useState(() => {
    try {
      return localStorage.getItem(NAME_STORE) ?? "";
    } catch {
      return "";
    }
  });
  const [body, setBody] = useState("");
  const [replyTo, setReplyTo] = useState<string | null>(null);
  const roots = (comments ?? []).filter((c) => !c.parent_id);
  const replies = (pid: string) => (comments ?? []).filter((c) => c.parent_id === pid);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    try {
      localStorage.setItem(NAME_STORE, name.trim());
    } catch {
      /* ignore */
    }
    add.mutate({ body: body.trim(), guest_name: name.trim(), parent_id: replyTo }, { onSuccess: () => (setBody(""), setReplyTo(null)) });
  };
  return (
    <section className="mt-8" aria-label="Comments">
      <h3 className="mb-3 flex items-center gap-2 text-base font-semibold text-fg">
        <MessageSquare size={16} /> Comments{comments && comments.length > 0 ? ` · ${comments.length}` : ""}
      </h3>
      <ErrorBox error={error} />
      {isLoading ? (
        <PageSpinner />
      ) : roots.length === 0 ? (
        <p className="mb-4 text-sm text-muted">No comments yet. Be the first.</p>
      ) : (
        <ul className="mb-6 space-y-4">
          {roots.map((c) => (
            <li key={c.id} className="rounded-lg border border-line bg-surface p-3">
              <CommentBody c={c} />
              {replies(c.id).map((r) => (
                <div key={r.id} className="mt-3 border-l-2 border-line pl-3">
                  <CommentBody c={r} />
                </div>
              ))}
              <button type="button" className="mt-2 text-xs text-accent hover:underline" onClick={() => setReplyTo(c.id)}>
                Reply
              </button>
            </li>
          ))}
        </ul>
      )}
      <form onSubmit={submit} className="space-y-3 rounded-lg border border-line bg-surface p-4">
        {replyTo && (
          <p className="flex items-center justify-between text-xs text-muted">
            Replying to a comment
            <button type="button" className="text-accent hover:underline" onClick={() => setReplyTo(null)}>
              Cancel reply
            </button>
          </p>
        )}
        <Input label="Your name" required maxLength={80} value={name} onChange={(e) => setName(e.target.value)} hint="Shown next to your comment. The project team sees it as an external comment." />
        <Textarea label="Comment" required rows={3} maxLength={2000} value={body} onChange={(e) => setBody(e.target.value)} />
        <ErrorBox error={add.error} />
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs text-muted">{body.length}/2000</span>
          <Button type="submit" variant="primary" icon={<Send size={14} />} loading={add.isPending} disabled={!name.trim() || !body.trim()}>
            Post comment
          </Button>
        </div>
      </form>
    </section>
  );
}

function CommentBody({ c }: { c: { author: { name: string; kind: string }; created_at: string; body: string; anchor: { quote: string } | null } }) {
  return (
    <div>
      <p className="flex flex-wrap items-center gap-1.5 text-xs text-muted">
        <span className="font-medium text-fg">{c.author.name}</span>
        {c.author.kind === "external" && <Badge>external</Badge>}
        {c.author.kind === "agent" && <Badge tone="violet">agent</Badge>}
        <TimeAgo date={c.created_at} />
      </p>
      {c.anchor?.quote && <blockquote className="mt-1 border-l-2 border-accent/50 pl-2 text-xs text-muted italic">{c.anchor.quote}</blockquote>}
      <p className="mt-1 text-sm whitespace-pre-wrap text-fg">{c.body}</p>
    </div>
  );
}

function PasswordGate({ token, onUnlocked }: { token: string; onUnlocked: (key: string) => void }) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await unlockShare(token, password);
      onUnlocked(r.key);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="mx-auto mt-10 w-full max-w-sm">
      <div className="mb-6 flex flex-col items-center gap-3 text-center">
        <CairnMark size={40} />
        <h1 className="text-xl font-semibold text-fg">This link needs a password</h1>
        <p className="text-sm text-muted">Ask the person who shared it with you.</p>
      </div>
      <form onSubmit={submit} className="space-y-4 rounded-xl border border-line bg-surface p-6 shadow-sm">
        <Input label="Password" type="password" autoFocus required value={password} onChange={(e) => setPassword(e.target.value)} />
        <ErrorBox error={error} />
        <Button type="submit" variant="primary" className="w-full" icon={<KeyRound size={15} />} loading={busy}>
          Open
        </Button>
      </form>
    </div>
  );
}

function Broken({ error }: { error: unknown }) {
  const status = error instanceof ApiError ? error.status : 0;
  const title = status === 410 ? "This link has expired" : status === 404 ? "This link does not work" : "Something went wrong";
  return (
    <div className="mx-auto mt-16 max-w-md text-center">
      <div className="mb-4 flex justify-center">
        <CairnMark size={40} />
      </div>
      <h1 className="text-xl font-semibold text-fg">{title}</h1>
      <p className="mt-2 text-sm text-muted">{status === 410 || status === 404 ? "Ask the person who shared it with you for a new link." : error instanceof ApiError ? error.detail : "Please try again later."}</p>
    </div>
  );
}
