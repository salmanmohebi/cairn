/**
 * Slot (module O): doc templates on the Docs page ("New doc from template").
 * `onPick` gets the chosen template (title + Markdown body); the Docs page creates the doc.
 * Foundation stub: renders nothing.
 */
export type DocTemplatePick = { title: string; body: string; kind?: string };

export function TemplatePicker(_props: { projectSlug: string; onPick: (template: DocTemplatePick) => void }) {
  return null;
}
