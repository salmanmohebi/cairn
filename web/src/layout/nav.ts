import {
  BookOpen,
  Bot,
  Bug,
  CalendarDays,
  ClipboardList,
  Database,
  FileText,
  FlaskConical,
  FolderGit2,
  House,
  Lightbulb,
  MessagesSquare,
  Play,
  Route,
  Scale,
  ScrollText,
  Send,
  Settings,
  Sparkles,
  SquareKanban,
  type LucideIcon,
} from "lucide-react";

/**
 * Project sidebar navigation (shared registry, SPEC-V2 U.3). Paths are relative to /p/:slug.
 *
 * 17 rows. Some rows have tabs: each tab is a page with its own URL (the v1 URLs stay, so old
 * links keep working and open the right tab). `section`: the project section a page shows
 * (backend enums.SECTIONS). Guests of private projects see only the pages whose section is in
 * their scopes; pages without a section are project-wide views (filtered for guests) or
 * member-only pages (`members: true`).
 */
export type NavTab = {
  label: string;
  path: string;
  /** the tab is this page with ?view=<view> (e.g. Log › Stages = timeline?view=lifecycle) */
  view?: string;
  section?: string;
  members?: boolean;
  /** extra words for the command palette (old names, e.g. "graph") */
  keywords?: string[];
};
export type NavItem = {
  label: string;
  /** where the row links to (the first tab you may see) */
  path: string;
  icon: LucideIcon;
  /** only the exact path is this row (Home) */
  end?: boolean;
  section?: string;
  members?: boolean;
  tabs?: NavTab[];
  /** other URL prefixes that belong to this row (e.g. Data: "locations") */
  also?: string[];
  keywords?: string[];
};
export type NavGroup = { title?: string; items: NavItem[] };

export const PROJECT_NAV: NavGroup[] = [
  {
    items: [
      {
        label: "Home",
        path: "",
        icon: House,
        end: true,
        section: "home",
        tabs: [
          { label: "Feed", path: "", section: "home", keywords: ["home", "news"] },
          { label: "This week", path: "digest", section: "home", keywords: ["digest", "weekly"] },
        ],
      },
      { label: "Status", path: "status", icon: ClipboardList, members: true, keywords: ["now", "current", "summary"] },
      {
        label: "Story",
        path: "story",
        icon: Route,
        section: "story",
        tabs: [
          { label: "Path", path: "story", section: "story", keywords: ["story", "chapters"] },
          { label: "Map", path: "graph", keywords: ["graph", "lineage", "links"] },
          { label: "Numbers", path: "overview", section: "home", keywords: ["overview", "dashboard", "progress"] },
        ],
      },
      { label: "Results", path: "results", icon: Sparkles, section: "results", keywords: ["findings"] },
    ],
  },
  {
    title: "Think",
    items: [
      {
        label: "Ideas",
        path: "ideas",
        icon: Lightbulb,
        section: "ideas",
        tabs: [
          { label: "Ideas", path: "ideas", section: "ideas" },
          { label: "Boards", path: "boards", section: "boards", keywords: ["brainstorm", "sticky notes"] },
        ],
      },
      { label: "Discussions", path: "discussions", icon: MessagesSquare, section: "discussions", keywords: ["threads", "questions"] },
      { label: "Literature", path: "literature", icon: BookOpen, section: "literature", keywords: ["papers"] },
    ],
  },
  {
    title: "Work",
    items: [
      { label: "Tasks", path: "tasks", icon: SquareKanban, section: "tasks", keywords: ["kanban", "todo"] },
      { label: "Meetings", path: "meetings", icon: CalendarDays, section: "meetings", keywords: ["minutes"] },
      { label: "Decisions", path: "decisions", icon: Scale, section: "decisions" },
      {
        label: "Docs",
        path: "docs",
        icon: FileText,
        section: "docs",
        tabs: [
          { label: "Docs", path: "docs", section: "docs" },
          { label: "All files", path: "files", section: "files", keywords: ["files", "folder", "markdown", "obsidian", "vault"] },
          { label: "Presentations", path: "presentations", section: "files", keywords: ["slides", "deck", "talk", "marp", "present"] },
        ],
      },
      { label: "Submissions", path: "submissions", icon: Send, section: "submissions", keywords: ["papers out", "rebuttal", "reviews"] },
    ],
  },
  {
    title: "Trace",
    items: [
      { label: "Data", path: "datasets", icon: Database, section: "data", also: ["locations"], keywords: ["datasets", "pointers"] },
      { label: "Issues", path: "issues", icon: Bug, section: "issues", keywords: ["bugs", "errata"] },
      {
        label: "Runs",
        path: "runs",
        icon: Play,
        section: "runs",
        tabs: [
          { label: "Runs", path: "runs", section: "runs", keywords: ["experiments"] },
          { label: "Steps", path: "steps", section: "steps", keywords: ["what why how"] },
        ],
      },
      {
        label: "Log",
        path: "timeline",
        icon: ScrollText,
        section: "steps",
        tabs: [
          { label: "By day", path: "timeline", section: "steps", keywords: ["timeline", "history"] },
          { label: "Live", path: "activity", section: "steps", keywords: ["activity", "now"] },
          { label: "Stages", path: "timeline", view: "lifecycle", section: "steps", keywords: ["lifecycle", "swimlanes"] },
        ],
      },
      { label: "Code", path: "repos", icon: FolderGit2, section: "repos", keywords: ["repos", "github", "git"] },
    ],
  },
];

/**
 * Cairn Lite navigation (layout/lite.ts): 8 flat rows, no group titles, no tabs. The other pages
 * (Story, Map, Numbers, Boards, Discussions, Literature, Submissions, Presentations, Code, Log,
 * Live, Stages, This week, Status) stay reachable by URL and in Full mode. `also`: the pages a row
 * holds in Lite (Ideas shows the open discussions, Data the open issues, Experiments the results
 * and runs, Docs the files), so the row stays active on them. `sections`: a guest sees the row
 * when any of these sections is shared.
 */
export type LiteNavItem = NavItem & { sections?: string[] };

export const LITE_NAV: LiteNavItem[] = [
  { label: "Home", path: "", icon: House, end: true, section: "home", also: ["digest", "status"], keywords: ["home", "news", "status", "where we stand"] },
  { label: "Ideas", path: "ideas", icon: Lightbulb, section: "ideas", sections: ["ideas", "discussions"], also: ["discussions", "boards"], keywords: ["questions", "discussions", "brainstorm"] },
  { label: "Tasks", path: "tasks", icon: SquareKanban, section: "tasks", keywords: ["kanban", "todo"] },
  { label: "Meetings", path: "meetings", icon: CalendarDays, section: "meetings", keywords: ["minutes", "notes"] },
  { label: "Decisions", path: "decisions", icon: Scale, section: "decisions" },
  { label: "Data", path: "datasets", icon: Database, section: "data", sections: ["data", "issues"], also: ["locations", "issues"], keywords: ["datasets", "pointers", "issues", "bugs"] },
  { label: "Experiments", path: "experiments", icon: FlaskConical, section: "results", sections: ["results", "runs", "steps"], also: ["results", "runs", "steps"], keywords: ["results", "findings", "runs", "steps"] },
  { label: "Docs", path: "docs", icon: FileText, section: "docs", sections: ["docs", "files"], also: ["files", "presentations"], keywords: ["files", "folder", "markdown", "notes"] },
];

/** The Lite rows a person sees (guests of private projects: only rows with a shared section). */
export function visibleLiteNav(project: ProjectLike): LiteNavItem[] {
  if (!isLimitedGuest(project)) return LITE_NAV;
  const sections = scopeSections(project.my_scopes);
  return LITE_NAV.filter((it) => (it.sections ?? (it.section ? [it.section] : [])).some((s) => sections.has(s)));
}

/** Pages of the Lite navigation, flat (for the command palette in Lite). */
export function liteNavPages(): { id: string; label: string; path: string; view?: string; icon: LucideIcon; group?: string; keywords: string[] }[] {
  return [...LITE_NAV, ...FOOTER_NAV].map((it) => ({ id: `nav:${it.path}:`, label: it.label, path: it.path, icon: it.icon, keywords: [it.path, ...(it.keywords ?? [])] }));
}

/** Icons at the bottom of the sidebar. */
export const FOOTER_NAV: NavItem[] = [
  { label: "Settings", path: "settings", icon: Settings, members: true, keywords: ["members", "sharing", "project settings"] },
  { label: "Agents", path: "agents", icon: Bot, members: true, keywords: ["tokens", "mcp", "connect"] },
];

/** Link (relative to the project) of a tab. */
export function tabHref(base: string, tab: { path: string; view?: string }): string {
  return `${base}${tab.path ? `/${tab.path}` : ""}${tab.view ? `?view=${tab.view}` : ""}`;
}

/** Is the project limited for me (a guest of a private project)? Then only my scopes show. */
export function isLimitedGuest(project: { my_role: string | null; visibility: string }): boolean {
  return project.my_role === "guest" && project.visibility !== "public";
}

/** Sections in a guest's scopes ("ideas", ...); refs like "doc:<id>" and the flag "comment" are left out. */
export function scopeSections(scopes: string[] | undefined): Set<string> {
  return new Set((scopes ?? []).filter((s) => !s.includes(":") && s !== "comment"));
}

/** Sections that hold single items a guest was given ("doc:<id>" -> "docs"). */
const REF_SECTION: Record<string, string> = {
  idea: "ideas", board: "boards", thread: "discussions", paper: "literature", finding: "results", result: "results",
  task: "tasks", meeting: "meetings", decision: "decisions", doc: "docs", file: "files", dataset: "data",
  issue: "issues", run: "runs", step: "steps", chapter: "story", repo: "repos", submission: "submissions",
};

type ProjectLike = { my_role: string | null; visibility: string; my_scopes?: string[] };

/** The navigation a person sees: guests of private projects see only their shared sections
 * (and only the tabs of those sections; a row links to its first visible tab). */
export function visibleNav(project: ProjectLike): NavGroup[] {
  if (!isLimitedGuest(project)) return PROJECT_NAV;
  const sections = scopeSections(project.my_scopes);
  const ok = (p: { section?: string; members?: boolean }) => (p.section ? sections.has(p.section) : !p.members);
  return PROJECT_NAV.map((g) => ({
    ...g,
    items: g.items.flatMap((it): NavItem[] => {
      if (!it.tabs) return ok(it) ? [it] : [];
      const tabs = it.tabs.filter(ok);
      if (tabs.length === 0) return [];
      const first = tabs[0];
      return [{ ...it, tabs, path: first.path, end: first.path === "" ? it.end : false, section: tabs.find((t) => t.section)?.section }];
    }),
  })).filter((g) => g.items.length > 0);
}

/** For a limited guest: is this page (relative path, e.g. "status" or "ideas") a list page of a
 * part that is not shared with them? Single item pages ("ideas/3") are not checked here: an item
 * can be shared alone. */
export function guestBlocked(project: ProjectLike, rel: string): boolean {
  if (!isLimitedGuest(project)) return false;
  const sections = scopeSections(project.my_scopes);
  const pages = [...PROJECT_NAV.flatMap((g) => g.items.flatMap((it) => [it, ...(it.tabs ?? [])])), ...FOOTER_NAV];
  const hits = pages.filter((p) => p.path === rel);
  if (hits.length === 0) return false;
  return !hits.some((p) => (p.section ? sections.has(p.section) : !p.members));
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

/** Is this sidebar row the current one? (its own pages, its tabs, and the item pages below them) */
export function navItemActive(item: NavItem, rel: string): boolean {
  if (item.end && rel === "") return true;
  const paths = [item.path, ...(item.tabs ?? []).map((t) => t.path), ...(item.also ?? [])];
  return paths.some((p) => under(rel, p));
}

/** The tabs to show above a page: only on a tab's own page (not on item pages under it). */
export function currentTabs(nav: NavGroup[], rel: string, view: string | null): { item: NavItem; active: NavTab } | null {
  for (const g of nav)
    for (const item of g.items) {
      if (!item.tabs || item.tabs.length < 2) continue;
      const here = item.tabs.filter((t) => t.path === rel);
      if (here.length === 0) continue;
      const active = here.find((t) => (t.view ?? "") === (view ?? "")) ?? here.find((t) => !t.view) ?? here[0];
      return { item, active };
    }
  return null;
}

/** Every page of the navigation, flat (for the command palette). */
export function navPages(): { id: string; label: string; path: string; view?: string; icon: LucideIcon; group?: string; keywords: string[] }[] {
  const out: { id: string; label: string; path: string; view?: string; icon: LucideIcon; group?: string; keywords: string[] }[] = [];
  for (const g of [...PROJECT_NAV, { title: undefined, items: FOOTER_NAV }])
    for (const item of g.items) {
      if (!item.tabs) {
        out.push({ id: `nav:${item.path}`, label: item.label, path: item.path, icon: item.icon, group: g.title, keywords: [g.title ?? "", item.path, ...(item.keywords ?? [])] });
        continue;
      }
      for (const t of item.tabs) {
        const label = t.label === item.label ? item.label : `${item.label} › ${t.label}`;
        out.push({ id: `nav:${t.path}:${t.view ?? ""}`, label, path: t.path, view: t.view, icon: item.icon, group: g.title, keywords: [g.title ?? "", t.path, item.label, ...(t.keywords ?? [])] });
      }
    }
  return out;
}

/** Single items in a guest's scopes, as [type, id]. */
export function scopeRefs(scopes: string[] | undefined): [string, string][] {
  return (scopes ?? [])
    .filter((s) => s.includes(":"))
    .map((s) => [s.slice(0, s.indexOf(":")), s.slice(s.indexOf(":") + 1)] as [string, string])
    .filter(([t]) => t in REF_SECTION || t === "file");
}
