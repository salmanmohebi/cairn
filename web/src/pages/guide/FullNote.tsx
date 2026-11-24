import { useLite } from "@/layout/lite";

/**
 * One quiet line on the pages of the 4 Full Cairn rows (Literature, Submissions, Log, Code).
 * These pages open by URL in Cairn Lite too; the line says why they are not in the menu.
 */
export function FullNote() {
  const [lite] = useLite();
  if (!lite) return null;
  return <p className="-mt-3 mb-6 text-sm text-muted">Part of Full Cairn. Turn off Cairn Lite in the sidebar to see it in the menu.</p>;
}
