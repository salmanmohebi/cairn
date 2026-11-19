/**
 * Composer at the top of the home feed: share a result, new idea, start a discussion, log a step,
 * report an issue.
 * `?compose=result|idea|thread` in the URL opens it on that tab (used by the Cmd-K palette). Module J.
 */
import { useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { Bug, Footprints, Lightbulb, MessagesSquare, Sparkles, type LucideIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { errorMessage } from "@/api/client";
import { useShareResult, useQuickIdea } from "@/api/talk";
import { FileStager, uploadStaged, type StagedFile } from "@/components/AttachmentUploader";
import { Button } from "@/components/Button";
import { ErrorBox } from "@/components/ErrorBox";
import { Input } from "@/components/Input";
import { MentionTextarea } from "@/components/MentionTextarea";
import { Select } from "@/components/Select";
import { openLogStep } from "@/layout/logStep";
import { openReportIssue } from "@/layout/reportIssue";
import { NewThreadForm } from "@/pages/talk/shared";
import { RefPicker, type PickedRef } from "./RefPicker";

type Mode = "result" | "idea" | "thread";

const MODES: { id: Mode; label: string; icon: LucideIcon }[] = [
  { id: "result", label: "Share a result", icon: Sparkles },
  { id: "idea", label: "New idea", icon: Lightbulb },
  { id: "thread", label: "Start a discussion", icon: MessagesSquare },
];

type Done = { text: string; to: string } | null;

export function Composer({ slug, canEdit, canTalk }: { slug: string; canEdit: boolean; canTalk: boolean }) {
  const modes = MODES.filter((m) => (m.id === "thread" ? canTalk : canEdit));
  const [mode, setMode] = useState<Mode>(modes[0]?.id ?? "thread");
  const [expanded, setExpanded] = useState(false);
  const [done, setDone] = useState<Done>(null);
  const [params, setParams] = useSearchParams();
  const compose = params.get("compose");
  useEffect(() => {
    if (!compose) return;
    if (modes.some((m) => m.id === compose)) {
      setMode(compose as Mode);
      setExpanded(true);
      setDone(null);
    }
    const next = new URLSearchParams(params);
    next.delete("compose");
    setParams(next, { replace: true });
    // react to the URL only
  }, [compose]);
  if (modes.length === 0) return null;
  const pick = (id: Mode) => {
    setMode(id);
    setExpanded(true);
    setDone(null);
  };
  // arrow keys move between the tabs (WAI-ARIA tabs pattern)
  const onTabKey = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const i = modes.findIndex((m) => m.id === mode);
    let j = -1;
    if (e.key === "ArrowRight") j = (i + 1) % modes.length;
    else if (e.key === "ArrowLeft") j = (i - 1 + modes.length) % modes.length;
    else if (e.key === "Home") j = 0;
    else if (e.key === "End") j = modes.length - 1;
    if (j < 0) return;
    e.preventDefault();
    pick(modes[j].id);
    document.getElementById(`composer-tab-${modes[j].id}`)?.focus();
  };
  const finish = (d: Done) => {
    setDone(d);
    setExpanded(false);
  };
  return (
    <section className="rounded-lg border border-line bg-surface shadow-xs" aria-label="Share with the team">
      <div className="flex items-end gap-1 overflow-x-auto border-b border-line px-2 pt-1.5">
        {/* only the three modes are tabs; "Log a step" and "Report an issue" open dialogs */}
        <div role="tablist" aria-label="What to share" className="flex gap-1" onKeyDown={onTabKey}>
          {modes.map((m) => (
            <button
              key={m.id}
              id={`composer-tab-${m.id}`}
              role="tab"
              type="button"
              aria-selected={mode === m.id}
              aria-controls="composer-panel"
              tabIndex={mode === m.id ? 0 : -1}
              onClick={() => pick(m.id)}
              className={clsx(
                "-mb-px inline-flex items-center gap-1.5 border-b-2 px-2.5 py-2 text-sm whitespace-nowrap",
                mode === m.id ? "border-accent font-medium text-fg" : "border-transparent text-muted hover:text-fg",
              )}
            >
              <m.icon size={15} aria-hidden /> {m.label}
            </button>
          ))}
        </div>
        {canEdit && (
          <button
            type="button"
            onClick={() => openLogStep()}
            title="Log what you did, why and how. It goes to the Log and the Steps list."
            className="-mb-px ml-auto inline-flex items-center gap-1.5 border-b-2 border-transparent px-2.5 py-2 text-sm whitespace-nowrap text-muted hover:text-fg"
          >
            <Footprints size={15} aria-hidden /> Log a step
          </button>
        )}
        {canEdit && (
          <button
            type="button"
            onClick={() => openReportIssue()}
            title="Found something wrong in the data or code? Report it once, so everyone sees what it affects."
            className="-mb-px inline-flex items-center gap-1.5 border-b-2 border-transparent px-2.5 py-2 text-sm whitespace-nowrap text-muted hover:text-fg"
          >
            <Bug size={15} aria-hidden /> Report an issue
          </button>
        )}
      </div>
      <div className="p-3 sm:p-4" id="composer-panel" role="tabpanel" aria-labelledby={`composer-tab-${mode}`}>
        {done && !expanded && (
          <p className="mb-3 rounded-md bg-ok-soft px-3 py-2 text-sm text-ok">
            {done.text}{" "}
            <Link to={done.to} className="font-medium underline">
              Open
            </Link>
          </p>
        )}
        {!expanded ? (
          <button
            type="button"
            onClick={() => {
              setExpanded(true);
              setDone(null);
            }}
            className="w-full rounded-md border border-line bg-bg px-3 py-2.5 text-left text-sm text-muted hover:border-line-strong"
          >
            {mode === "result" ? "What did you find? Share a result with figures…" : mode === "idea" ? "Have an idea? Write it down…" : "Ask the team a question…"}
          </button>
        ) : mode === "result" ? (
          <ResultForm slug={slug} onCancel={() => setExpanded(false)} onDone={finish} />
        ) : mode === "idea" ? (
          <IdeaForm slug={slug} onCancel={() => setExpanded(false)} onDone={finish} />
        ) : (
          <NewThreadForm
            slug={slug}
            autoFocus
            onCancel={() => setExpanded(false)}
            onDone={(t) => finish({ text: "Discussion started.", to: `/p/${slug}/discussions/${t.number}` })}
          />
        )}
      </div>
    </section>
  );
}

function ResultForm({ slug, onCancel, onDone }: { slug: string; onCancel: () => void; onDone: (d: Done) => void }) {
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [status, setStatus] = useState("draft");
  const [files, setFiles] = useState<StagedFile[]>([]);
  const [refs, setRefs] = useState<PickedRef[]>([]);
  const [uploading, setUploading] = useState(false);
  const [partial, setPartial] = useState<{ error: string; to: string } | null>(null);
  const share = useShareResult(slug);
  const qc = useQueryClient();
  const busy = share.isPending || uploading;

  const submit = async () => {
    if (!title.trim() || busy) return;
    setPartial(null);
    let created: { id: string } | null = null;
    try {
      created = await share.mutateAsync({ title: title.trim(), body, status, evidence: refs.map((r) => `${r.type}:${r.id}`) });
    } catch {
      return; // shown by share.error
    }
    const to = `/p/${slug}/results/${created.id}`;
    if (files.length) {
      setUploading(true);
      try {
        await uploadStaged(slug, "finding", created.id, files);
      } catch (err) {
        setPartial({ error: errorMessage(err), to });
        return;
      } finally {
        setUploading(false);
        // the feed was refreshed when the result was created; show the figures too
        void qc.invalidateQueries({ queryKey: ["project", slug, "feed"] });
      }
    }
    files.forEach((f) => f.preview && URL.revokeObjectURL(f.preview));
    onDone({ text: "Result shared with the team.", to });
  };

  return (
    <form
      className="space-y-3"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <Input label="Result" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="The claim, in one sentence. E.g. “Model B beats the baseline by 12% MAE”" maxLength={500} required autoFocus disabled={busy} />
      <MentionTextarea
        projectSlug={slug}
        label="Details"
        hint="Markdown. How you got it, numbers, caveats. @ mentions people."
        value={body}
        onChange={(e) => setBody(e.target.value)}
        rows={4}
        disabled={busy}
      />
      <div>
        <p className="mb-1.5 text-sm font-medium text-fg">Figures</p>
        <FileStager files={files} onChange={setFiles} disabled={busy} />
      </div>
      <RefPicker slug={slug} value={refs} onChange={setRefs} disabled={busy} label="Evidence: link runs, datasets, ideas…" />
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <Select
          label="Status"
          value={status}
          onChange={(e) => setStatus(e.target.value)}
          options={[
            { value: "draft", label: "Draft: first look" },
            { value: "checked", label: "Checked: someone verified it" },
            { value: "published", label: "Published" },
          ]}
          wrapperClassName="sm:w-64"
          disabled={busy}
        />
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" icon={<Sparkles size={15} />} loading={busy} disabled={!title.trim()}>
            {uploading ? "Uploading figures…" : "Share result"}
          </Button>
        </div>
      </div>
      <ErrorBox error={share.error} />
      {partial && (
        <div role="alert" className="rounded-md border border-danger/30 bg-danger-soft px-3 py-2.5 text-sm text-danger">
          <p className="font-medium">The result was saved, but a figure failed to upload.</p>
          <p>
            {partial.error}{" "}
            <Link to={partial.to} className="font-medium underline">
              Open the result
            </Link>{" "}
            to try again.
          </p>
        </div>
      )}
    </form>
  );
}

function IdeaForm({ slug, onCancel, onDone }: { slug: string; onCancel: () => void; onDone: (d: Done) => void }) {
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const create = useQuickIdea(slug);
  return (
    <form
      className="space-y-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (!title.trim()) return;
        create.mutate(
          { title: title.trim(), body },
          { onSuccess: (idea) => onDone({ text: "Idea added. The team can vote and discuss it now.", to: `/p/${slug}/ideas/${idea.number ?? idea.id}` }) },
        );
      }}
    >
      <Input label="Idea" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="E.g. “Add snow depth as an input”" maxLength={500} required autoFocus />
      <MentionTextarea
        projectSlug={slug}
        label="Why and how (optional)"
        hint="Markdown. You can add motivation, hypothesis and effort later on the idea page."
        value={body}
        onChange={(e) => setBody(e.target.value)}
        rows={3}
      />
      <ErrorBox error={create.error} />
      <div className="flex justify-end gap-2">
        <Button variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" icon={<Lightbulb size={15} />} loading={create.isPending} disabled={!title.trim()}>
          Add idea
        </Button>
      </div>
    </form>
  );
}
