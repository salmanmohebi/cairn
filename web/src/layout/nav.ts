import {
  BookOpen,
  Bot,
  CalendarDays,
  Database,
  FileText,
  FlaskConical,
  FolderGit2,
  House,
  Lightbulb,
  Scale,
  ScrollText,
  Send,
  Settings,
  SquareKanban,
  type LucideIcon,
} from "lucide-react";

/**
 * Project sidebar navigation: ONE list of rows (NAV). Paths are relative to /p/:slug.
 *
 * Cairn Lite (layout/lite.ts, on by default) shows the 8 main rows. Full Cairn shows the same 8
 * rows and 4 more (`full: true`): Literature, Submissions, Log and Code. Every page has the same
 * design in both modes. In Lite the 4 Full pages still open by URL; the row in `liteRow` is
 * active there.
 *
 * `section`/`sections`: the project sections a row shows (backend enums.SECTIONS). Guests of
 * private projects see only the rows with a section in their scopes. `also`: other pages that
 * belong to the row (Data: "issues", "locations"), so the row stays active on them.
 */
export type NavItem = {
  label: string;
  path: string;
  icon: LucideIcon;
  /** only the exact path is this row (Home) */
  end?: boolean;
  section?: string;
  /** a guest sees the row when any of these sections is shared (default: [section]) */
  sections?: string[];
  /** a member-only page (Settings, Agents) */
  members?: boolean;
  also?: string[];
  keywords?: string[];
  /** a Full Cairn row (hidden in Lite) */
  full?: boolean;
  /** Lite: the label of the row that is active on this page */
  liteRow?: string;
  /** keyboard: "G" then this key opens the row (components/Shortcuts.tsx) */
  key?: string;
};

export const NAV: NavItem[] = [
  { label: "Home", key: "h", path: "", icon: House, end: true, section: "home", keywords: ["home", "news", "status", "where we stand", "what changed"] },
  { label: "Ideas", key: "i", path: "ideas", icon: Lightbulb, section: "ideas", sections: ["ideas", "discussions"], also: ["discussions"], keywords: ["questions", "discussions", "brainstorm", "votes"] },
  { label: "Tasks", key: "t", path: "tasks", icon: SquareKanban, section: "tasks", keywords: ["kanban", "todo", "board"] },
  { label: "Meetings", key: "m", path: "meetings", icon: CalendarDays, section: "meetings", keywords: ["minutes", "notes"] },
  { label: "Decisions", key: "d", path: "decisions", icon: Scale, section: "decisions", keywords: ["choices"] },
  { label: "Data", key: "a", path: "datasets", icon: Database, section: "data", sections: ["data", "issues"], also: ["locations", "issues"], keywords: ["datasets", "issues", "bugs", "data locations"] },
  { label: "Experiments", key: "e", path: "experiments", icon: FlaskConical, section: "results", sections: ["results", "runs", "steps"], also: ["results", "runs", "steps"], keywords: ["results", "findings", "runs", "steps"] },
  { label: "Docs", key: "o", path: "docs", icon: FileText, section: "docs", sections: ["docs", "files"], also: ["files"], keywords: ["files", "folder", "markdown", "notes", "all files"] },
  { label: "Literature", path: "literature", icon: BookOpen, section: "literature", full: true, liteRow: "Docs", keywords: ["papers", "suggested"] },
  { label: "Submissions", path: "submissions", icon: Send, section: "submissions", full: true, liteRow: "Docs", keywords: ["rebuttal", "reviews"] },
  { label: "Log", path: "timeline", icon: ScrollText, section: "steps", full: true, liteRow: "Home", keywords: ["activity", "timeline", "history", "all activity"] },
  { label: "Code", path: "repos", icon: FolderGit2, section: "repos", full: true, liteRow: "Settings", keywords: ["repos", "github", "git"] },
];

/** The links at the bottom of the sidebar, with their names (icons only in the collapsed rail). */
export const FOOTER_NAV: NavItem[] = [
  { label: "Settings", path: "settings", icon: Settings, members: true, keywords: ["members", "sharing", "project settings", "github"] },
  { label: "Agents & tokens", path: "agents", icon: Bot, members: true, keywords: ["agents", "tokens", "personal token", "api token", "cli", "mcp", "connect", "rules for agents", "sessions"] },
];

/** Pages that are not a row but are found in the command palette ("All runs"). */
const MORE_PAGES: { label: string; path: string; row: string; keywords: string[] }[] = [
  { label: "All results", path: "results", row: "Experiments", keywords: ["findings"] },
  { label: "All runs", path: "runs", row: "Experiments", keywords: ["experiments"] },
  { label: "All steps", path: "steps", row: "Experiments", keywords: ["what why how"] },
  { label: "All data issues", path: "issues", row: "Data", keywords: ["issues", "bugs", "errata"] },
  { label: "Data locations", path: "locations", row: "Data", keywords: ["where the data lives", "pointers", "clusters"] },
  { label: "All files", path: "files", row: "Docs", keywords: ["folder", "markdown", "vault", "obsidian"] },
  { label: "Members and sharing", path: "settings/sharing", row: "Settings", keywords: ["invite", "roles", "share link"] },
];

/** The section(s) of each list page (for guests): the rows, and the pages a row holds. */
const PAGE_SECTIONS: Record<string, string[]> = {
  discussions: ["discussions"],
  results: ["results"],
  runs: ["runs"],
  steps: ["steps"],
  issues: ["issues"],
  locations: ["data"],
  files: ["files"],
};

type ProjectLike = { my_role: string | null; visibility: string; my_scopes?: string[] };

/** Is the project limited for me (a guest of a private project)? Then only my scopes show. */
export function isLimitedGuest(project: { my_role: string | null; visibility: string }): boolean {
  return project.my_role === "guest" && project.visibility !== "public";
}

/** Sections in a guest's scopes ("ideas", ...); refs like "doc:<id>" and the flag "comment" are left out. */
export function scopeSections(scopes: string[] | undefined): Set<string> {
  return new Set((scopes ?? []).filter((s) => !s.includes(":") && s !== "comment"));
}

const rowSections = (it: NavItem) => it.sections ?? (it.section ? [it.section] : []);

/** The rows a person sees: Lite = the 8 main rows, Full = all 12. Guests of private projects
 * see only the rows with a shared section. */
export function visibleNav(project: ProjectLike, lite: boolean): NavItem[] {
  const rows = lite ? NAV.filter((it) => !it.full) : NAV;
  if (!isLimitedGuest(project)) return rows;
  const sections = scopeSections(project.my_scopes);
  return rows.filter((it) => rowSections(it).some((s) => sections.has(s)));
}

export function visibleFooter(project: ProjectLike): NavItem[] {
  return isLimitedGuest(project) ? [] : FOOTER_NAV;
}

/** The part of the URL after /p/<slug>/, without a trailing slash ("" for Home). */
export function relPath(pathname: string, base: string): string {
  if (!pathname.startsWith(base)) return "";
  return pathname.slice(base.length).replace(/^\/+|\/+$/g, "");
}

const under = (rel: string, p: string) => (p === "" ? rel === "" : rel === p || rel.startsWith(`${p}/`));

/** The Full row whose pages this is (Literature, Submissions, Log, Code), if any. */
export function fullRowOf(rel: string): NavItem | undefined {
  return NAV.find((it) => it.full && under(rel, it.path));
}

/** Is this sidebar row the current one? Its own page, its `also` pages and the item pages below
 * them. In Lite, a row is also active on the Full pages it holds (`liteRow`). */
export function navItemActive(item: NavItem, rel: string, lite = false): boolean {
  if (item.end && rel === "") return true;
  const paths = [item.path, ...(item.also ?? [])].filter((p) => p !== "" || item.end);
  if (paths.some((p) => under(rel, p))) return true;
  return lite && fullRowOf(rel)?.liteRow === item.label;
}

/** For a limited guest: is this list page (relative path, e.g. "ideas") of a part that is not
 * shared with them? Single item pages ("ideas/3") are not checked: an item can be shared alone. */
export function guestBlocked(project: ProjectLike, rel: string): boolean {
  if (!isLimitedGuest(project)) return false;
  const sections = scopeSections(project.my_scopes);
  const row = [...NAV, ...FOOTER_NAV].find((it) => it.path === rel);
  if (row) return row.members ? true : !rowSections(row).some((s) => sections.has(s));
  const own = PAGE_SECTIONS[rel];
  return own ? !own.some((s) => sections.has(s)) : false;
}

export type NavPage = { id: string; label: string; path: string; icon: LucideIcon; keywords: string[]; key?: string };

/** The pages of the command palette: all 12 rows (in Lite too: the Full pages open by URL), the
 * footer and a few "All …" pages. */
export function navPages(): NavPage[] {
  const rows = [...NAV, ...FOOTER_NAV];
  const icon = (label: string) => [...NAV, ...FOOTER_NAV].find((it) => it.label === label)?.icon ?? FileText;
  return [
    ...rows.map((it) => ({ id: `nav:${it.path}`, label: it.label, path: it.path, icon: it.icon, keywords: [it.path, ...(it.keywords ?? [])], key: it.key })),
    ...MORE_PAGES.map((p) => ({ id: `nav:${p.path}`, label: p.label, path: p.path, icon: icon(p.row), keywords: [p.path, p.row, ...p.keywords] })),
  ];
}

/** Single items in a guest's scopes, as [type, id]. */
const REF_TYPES = new Set([
  "idea", "board", "thread", "paper", "finding", "result", "task", "meeting", "decision", "doc", "file",
  "dataset", "issue", "run", "step", "chapter", "repo", "submission",
]);
export function scopeRefs(scopes: string[] | undefined): [string, string][] {
  return (scopes ?? [])
    .filter((s) => s.includes(":"))
    .map((s) => [s.slice(0, s.indexOf(":")), s.slice(s.indexOf(":") + 1)] as [string, string])
    .filter(([t]) => REF_TYPES.has(t));
}
