import { Database, Lightbulb, ListChecks, NotebookPen, type LucideIcon } from "lucide-react";

/** Four short cards about what a team does in a project (the welcome page and the guide).
 * `pages` names the sidebar rows that hold it. */
export type Part = { title: string; icon: LucideIcon; summary: string; pages: string; example: string };

export const PARTS: Part[] = [
  {
    title: "Share ideas and questions",
    icon: Lightbulb,
    summary: "Ideas with votes, and open questions the team discusses.",
    pages: "Ideas",
    example: "Someone proposes “try a diffusion model”. Others vote, comment, and link the papers behind it.",
  },
  {
    title: "Plan the work",
    icon: ListChecks,
    summary: "Tasks on one board, meeting notes, and the decisions with their reason.",
    pages: "Tasks · Meetings · Decisions",
    example: "Action items in meeting notes become tasks. A decision records what you chose and why.",
  },
  {
    title: "Track data and experiments",
    icon: Database,
    summary: "Datasets and their issues, runs, results and the steps behind them.",
    pages: "Data · Experiments",
    example: "A data bug is reported once. Cairn shows every run and result it affects, so nobody hits it again.",
  },
  {
    title: "Write it down",
    icon: NotebookPen,
    summary: "Docs and every project file, as plain Markdown.",
    pages: "Docs (with All files)",
    example: "Write the experiment report in Docs. Teammates add comments in the margin, next to the text.",
  },
];
