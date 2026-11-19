/**
 * "3 new steps — show" above the Steps or Runs list (PLAN A14). While it is on the page, new
 * rows from agents do not reload the list under the reader; a click loads them.
 *
 * Use: <NewItemsBanner slug={slug} list="steps" /> at the top of the list.
 */
import { ArrowUp } from "lucide-react";
import { useNewLogItems, type NewItemsList } from "@/api/live";

const WORDS: Record<NewItemsList, [string, string]> = { steps: ["new step", "new steps"], runs: ["new run", "new runs"] };

export function NewItemsBanner({ slug, list }: { slug: string; list: NewItemsList }) {
  const { count, show } = useNewLogItems(slug, list);
  return (
    <div aria-live="polite" className="contents">
      {count > 0 && (
        <div className="sticky top-16 z-10 mb-3 flex justify-center">
          <button
            type="button"
            onClick={show}
            className="inline-flex items-center gap-1.5 rounded-full bg-accent px-3 py-1.5 text-xs font-medium text-accent-fg shadow-md hover:bg-accent-hover"
          >
            <ArrowUp size={13} aria-hidden />
            {count} {count === 1 ? WORDS[list][0] : WORDS[list][1]} — show
          </button>
        </div>
      )}
    </div>
  );
}
