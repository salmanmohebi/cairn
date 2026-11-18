import { Lightbulb, ListChecks, Route, Sparkles, type LucideIcon } from "lucide-react";

/** The four parts of a project, used by the welcome page and the guide. */
export type Part = { title: string; icon: LucideIcon; summary: string; pages: string; example: string };

export const PARTS: Part[] = [
  {
    title: "Think",
    icon: Lightbulb,
    summary: "Ideas, brainstorm boards, discussions and papers.",
    pages: "Ideas · Brainstorm · Discussions · Literature",
    example: "Someone proposes “try a diffusion model”. Others vote, add pros and cons, and link the papers behind it.",
  },
  {
    title: "Share",
    icon: Sparkles,
    summary: "Results with figures, on one project feed.",
    pages: "Home · Results",
    example: "You post a figure from last night’s evaluation. The team reacts, asks questions and links it to the runs.",
  },
  {
    title: "Work",
    icon: ListChecks,
    summary: "Tasks, meetings, decisions and docs.",
    pages: "Tasks · Meetings · Decisions · Docs",
    example: "Action items in meeting notes become tasks on the board. A decision records what you chose and why.",
  },
  {
    title: "Trace",
    icon: Route,
    summary: "Data, data issues, runs and steps: what was done, how and why.",
    pages: "Data · Issues · Runs · Steps · Timeline · Activity",
    example: "A data bug is reported once. Cairn shows every run and result it affects, so nobody hits it again.",
  },
];
