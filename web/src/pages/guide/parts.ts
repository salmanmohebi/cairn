import { Lightbulb, ListChecks, Route, Sparkles, type LucideIcon } from "lucide-react";

/** The four parts of a project, used by the welcome page and the guide. `pages` follows the
 * sidebar (SPEC-V2 U.3): Share = the first rows, then the groups Think, Work and Trace. */
export type Part = { title: string; icon: LucideIcon; summary: string; pages: string; example: string };

export const PARTS: Part[] = [
  {
    title: "Think",
    icon: Lightbulb,
    summary: "Ideas, brainstorm boards, discussions and papers.",
    pages: "Ideas (with brainstorm Boards) · Discussions · Literature",
    example: "Someone proposes “try a diffusion model”. Others vote, add pros and cons, and link the papers behind it.",
  },
  {
    title: "Share",
    icon: Sparkles,
    summary: "Results with figures on one feed, the status now, and the story so far.",
    pages: "Home (Feed, This week) · Status · Story · Results",
    example: "You post a figure from last night’s evaluation. The team reacts, asks questions and links it to the runs.",
  },
  {
    title: "Work",
    icon: ListChecks,
    summary: "Tasks, meetings, decisions, docs and paper submissions.",
    pages: "Tasks · Meetings · Decisions · Docs (with All files and Presentations) · Submissions",
    example: "Action items in meeting notes become tasks on the board. A decision records what you chose and why.",
  },
  {
    title: "Trace",
    icon: Route,
    summary: "Data, data issues, runs, steps and code: what was done, how and why.",
    pages: "Data · Issues · Runs (with Steps) · Log · Code",
    example: "A data bug is reported once. Cairn shows every run and result it affects, so nobody hits it again.",
  },
];
