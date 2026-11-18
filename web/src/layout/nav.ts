import {
  Activity,
  CalendarRange,
  FolderGit2,
  FolderTree,
  Route,
  Send,
  BookOpen,
  Bot,
  Bug,
  CalendarDays,
  Clock,
  Database,
  FileText,
  Footprints,
  House,
  LayoutDashboard,
  Lightbulb,
  MessagesSquare,
  Network,
  Play,
  Scale,
  Search,
  Settings,
  Sparkles,
  SquareKanban,
  StickyNote,
  type LucideIcon,
} from "lucide-react";

/** Project sidebar navigation (shared registry: all modules are already listed). Paths are relative to /p/:slug. */
/** `section`: the project section the page shows (backend enums.SECTIONS). Guests of private
 * projects see only the items whose section is in their scopes; items without a section are
 * project-wide views (filtered for guests) or member-only pages (`members: true`). */
export type NavItem = { label: string; path: string; icon: LucideIcon; end?: boolean; section?: string; members?: boolean };
export type NavGroup = { title?: string; items: NavItem[] };

export const PROJECT_NAV: NavGroup[] = [
  {
    items: [
      { label: "Home", path: "", icon: House, end: true, section: "home" },
      { label: "Overview", path: "overview", icon: LayoutDashboard, section: "home" },
      { label: "Story", path: "story", icon: Route, section: "story" },
    ],
  },
  {
    title: "Think",
    items: [
      { label: "Ideas", path: "ideas", icon: Lightbulb, section: "ideas" },
      { label: "Brainstorm", path: "boards", icon: StickyNote, section: "boards" },
      { label: "Discussions", path: "discussions", icon: MessagesSquare, section: "discussions" },
      { label: "Literature", path: "literature", icon: BookOpen, section: "literature" },
    ],
  },
  {
    title: "Share",
    items: [
      { label: "Results", path: "results", icon: Sparkles, section: "results" },
      { label: "This week", path: "digest", icon: CalendarRange, section: "home" },
    ],
  },
  {
    title: "Work",
    items: [
      { label: "Tasks", path: "tasks", icon: SquareKanban, section: "tasks" },
      { label: "Meetings", path: "meetings", icon: CalendarDays, section: "meetings" },
      { label: "Decisions", path: "decisions", icon: Scale, section: "decisions" },
      { label: "Docs", path: "docs", icon: FileText, section: "docs" },
      { label: "Files", path: "files", icon: FolderTree, section: "files" },
      { label: "Repos", path: "repos", icon: FolderGit2, section: "repos" },
      { label: "Submissions", path: "submissions", icon: Send, section: "submissions" },
    ],
  },
  {
    title: "Trace",
    items: [
      { label: "Data", path: "datasets", icon: Database, section: "data" },
      { label: "Issues", path: "issues", icon: Bug, section: "issues" },
      { label: "Runs", path: "runs", icon: Play, section: "runs" },
      { label: "Steps", path: "steps", icon: Footprints, section: "steps" },
      { label: "Timeline", path: "timeline", icon: Clock, section: "steps" },
      { label: "Activity", path: "activity", icon: Activity, section: "steps" },
    ],
  },
  {
    items: [
      { label: "Graph", path: "graph", icon: Network },
      { label: "Search", path: "search", icon: Search },
      { label: "Agents", path: "agents", icon: Bot, members: true },
      { label: "Settings", path: "settings", icon: Settings, members: true },
    ],
  },
];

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

/** The navigation a person sees: guests of private projects see only their shared sections. */
export function visibleNav(project: { my_role: string | null; visibility: string; my_scopes?: string[] }): NavGroup[] {
  if (!isLimitedGuest(project)) return PROJECT_NAV;
  const sections = scopeSections(project.my_scopes);
  return PROJECT_NAV.map((g) => ({
    ...g,
    items: g.items.filter((it) => (it.section ? sections.has(it.section) : !it.members)),
  })).filter((g) => g.items.length > 0);
}

/** Single items in a guest's scopes, as [type, id]. */
export function scopeRefs(scopes: string[] | undefined): [string, string][] {
  return (scopes ?? [])
    .filter((s) => s.includes(":"))
    .map((s) => [s.slice(0, s.indexOf(":")), s.slice(s.indexOf(":") + 1)] as [string, string])
    .filter(([t]) => t in REF_SECTION || t === "file");
}
