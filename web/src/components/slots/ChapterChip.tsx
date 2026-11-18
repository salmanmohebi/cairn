import { Pencil, Plus, Route } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { useCanWrite } from "@/api/core";
import { STORY_ITEM_TYPES, useItemChapters } from "@/api/story";
import { ChapterPickerModal } from "@/pages/story/ChapterForms";
import type { EntitySlotProps } from "./types";

/**
 * Slot (module M): side column of entity pages: the story chapter this entity is part of,
 * with "Add to chapter" / "Change" for editors. Renders nothing for types that cannot be in a
 * chapter (datasets, papers, ...) and when the story cannot be read (e.g. a guest without it).
 */
export function ChapterChip({ projectSlug, targetType, targetId }: EntitySlotProps) {
  const inStory = (STORY_ITEM_TYPES as readonly string[]).includes(targetType);
  const { data, isLoading } = useItemChapters(projectSlug, targetType, targetId, inStory);
  const canWrite = useCanWrite(projectSlug);
  const [picking, setPicking] = useState(false);
  if (!inStory || isLoading || !data?.in_story) return null;
  const current = data.chapters[0] ?? null;
  if (!current && !canWrite) return null;

  return (
    <section aria-labelledby={`chapter-${targetId}`}>
      <h3 id={`chapter-${targetId}`} className="mb-1.5 text-xs font-semibold tracking-wide text-muted uppercase">
        Story
      </h3>
      {data.chapters.length > 0 ? (
        <ul className="space-y-1">
          {data.chapters.map((c) => (
            <li key={c.id} className="flex items-center gap-2">
              <Link
                to={`/p/${projectSlug}/story?${c.stage ? `stage=${c.stage}&` : ""}chapter=${c.number}`}
                className="inline-flex min-w-0 items-center gap-1.5 rounded-full border border-line bg-surface py-0.5 pr-2.5 pl-2 text-sm text-fg hover:border-line-strong hover:text-accent"
                title={`Chapter ${c.number}: ${c.title} (${c.status})`}
              >
                <Route size={13} className="shrink-0 text-accent" aria-hidden />
                <span className="truncate">
                  <span className="text-muted">{c.number}.</span> {c.title}
                </span>
              </Link>
              {canWrite && (
                <button type="button" onClick={() => setPicking(true)} className="shrink-0 rounded p-1 text-muted hover:bg-subtle hover:text-fg" aria-label="Change the chapter" title="Change the chapter">
                  <Pencil size={13} />
                </button>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <button type="button" onClick={() => setPicking(true)} className="inline-flex items-center gap-1 text-sm text-accent hover:underline">
          <Plus size={13} aria-hidden /> Add to a chapter
        </button>
      )}
      {canWrite && (
        <ChapterPickerModal
          projectSlug={projectSlug}
          open={picking}
          onClose={() => setPicking(false)}
          refs={[`${data.type}:${data.id}`]}
          currentChapter={current?.number ?? null}
          allowNone={!!current}
          defaultStage={data.stage}
        />
      )}
    </section>
  );
}
