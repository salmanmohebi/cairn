/** Form fields for creating or editing a brainstorm board (module I). */
import { BOARD_STATUSES, BOARD_STATUS_LABELS, type BoardDetail, type BoardInput, type BoardStatus } from "@/api/ideas";
import { Input, MentionTextarea, Select } from "@/components";

export type BoardFormValues = { title: string; prompt: string; votes_per_person: number; closes_at: string; status: BoardStatus };

/** "2026-11-18T14:30" (local) <-> ISO */
function toLocalInput(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function boardToForm(b: BoardDetail): BoardFormValues {
  return { title: b.title, prompt: b.prompt, votes_per_person: b.votes_per_person, closes_at: toLocalInput(b.closes_at), status: b.status };
}

export function boardFormToInput(v: BoardFormValues): BoardInput {
  return {
    title: v.title.trim(),
    prompt: v.prompt,
    votes_per_person: Math.max(1, Math.min(50, Math.round(v.votes_per_person) || 3)),
    closes_at: v.closes_at ? new Date(v.closes_at).toISOString() : null,
    status: v.status,
  };
}

export function BoardForm({ slug, values, onChange, onSubmit, showStatus = true }: { slug: string; values: BoardFormValues; onChange: (v: BoardFormValues) => void; onSubmit: () => void; showStatus?: boolean }) {
  const set = <K extends keyof BoardFormValues>(k: K, v: BoardFormValues[K]) => onChange({ ...values, [k]: v });
  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit();
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) onSubmit();
      }}
    >
      <Input label="Title" placeholder="e.g. Ideas for the spring melt problem" value={values.title} onChange={(e) => set("title", e.target.value)} autoFocus maxLength={300} />
      <MentionTextarea projectSlug={slug} label="The question" hint="What should people write notes about? Markdown." rows={3} placeholder="How could we cut the error during snow melt?" value={values.prompt} onChange={(e) => set("prompt", e.target.value)} />
      <div className="grid gap-3 sm:grid-cols-2">
        <Input label="Votes per person" hint="Dots each person can spend when voting." type="number" min={1} max={50} value={values.votes_per_person} onChange={(e) => set("votes_per_person", Number(e.target.value))} />
        <Input label="Closes at (optional)" hint="The board closes by itself then." type="datetime-local" value={values.closes_at} onChange={(e) => set("closes_at", e.target.value)} />
      </div>
      {showStatus && <Select label="Status" options={BOARD_STATUSES.map((s) => ({ value: s, label: BOARD_STATUS_LABELS[s] }))} value={values.status} onChange={(e) => set("status", e.target.value as BoardStatus)} />}
      <button type="submit" hidden />
    </form>
  );
}
