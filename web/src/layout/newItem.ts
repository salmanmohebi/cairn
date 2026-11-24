/**
 * Open a "new item" form from anywhere in a project: the "+ New" menu of the top bar, the command
 * palette and the list pages. The project layout listens for this event and shows the form
 * (layout/NewItemHost.tsx), so you stay on the page you are on until the item is made.
 */
import { Bug, CalendarDays, Database, FileText, Lightbulb, MessagesSquare, Scale, Sparkles, SquareKanban, type LucideIcon } from "lucide-react";

export const NEW_ITEM_EVENT = "cairn:new-item";

export type NewItemKind = "idea" | "question" | "task" | "meeting" | "decision" | "dataset" | "issue" | "result" | "doc";

/** The "+ New" menu, in this order (Question is offered on the Ideas page and in the palette). */
export const NEW_ITEMS: { kind: NewItemKind; label: string; icon: LucideIcon; keywords: string[] }[] = [
  { kind: "idea", label: "Idea", icon: Lightbulb, keywords: ["brainstorm", "propose"] },
  { kind: "task", label: "Task", icon: SquareKanban, keywords: ["todo", "work"] },
  { kind: "meeting", label: "Meeting notes", icon: CalendarDays, keywords: ["minutes", "meeting"] },
  { kind: "decision", label: "Decision", icon: Scale, keywords: ["record", "choice"] },
  { kind: "dataset", label: "Dataset", icon: Database, keywords: ["data"] },
  { kind: "issue", label: "Issue", icon: Bug, keywords: ["bug", "problem", "error", "report", "erratum"] },
  { kind: "result", label: "Result", icon: Sparkles, keywords: ["finding", "share", "experiment"] },
  { kind: "doc", label: "Doc", icon: FileText, keywords: ["note", "report", "write"] },
];

export const QUESTION_ITEM = { kind: "question" as NewItemKind, label: "Question", icon: MessagesSquare, keywords: ["discussion", "ask", "thread"] };

export function openNewItem(kind: NewItemKind): void {
  window.dispatchEvent(new CustomEvent<NewItemKind>(NEW_ITEM_EVENT, { detail: kind }));
}
