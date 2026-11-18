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
export type NavItem = { label: string; path: string; icon: LucideIcon; end?: boolean };
export type NavGroup = { title?: string; items: NavItem[] };

export const PROJECT_NAV: NavGroup[] = [
  {
    items: [
      { label: "Home", path: "", icon: House, end: true },
      { label: "Overview", path: "overview", icon: LayoutDashboard },
      { label: "Story", path: "story", icon: Route },
    ],
  },
  {
    title: "Think",
    items: [
      { label: "Ideas", path: "ideas", icon: Lightbulb },
      { label: "Brainstorm", path: "boards", icon: StickyNote },
      { label: "Discussions", path: "discussions", icon: MessagesSquare },
      { label: "Literature", path: "literature", icon: BookOpen },
    ],
  },
  {
    title: "Share",
    items: [
      { label: "Results", path: "results", icon: Sparkles },
      { label: "This week", path: "digest", icon: CalendarRange },
    ],
  },
  {
    title: "Work",
    items: [
      { label: "Tasks", path: "tasks", icon: SquareKanban },
      { label: "Meetings", path: "meetings", icon: CalendarDays },
      { label: "Decisions", path: "decisions", icon: Scale },
      { label: "Docs", path: "docs", icon: FileText },
      { label: "Files", path: "files", icon: FolderTree },
      { label: "Repos", path: "repos", icon: FolderGit2 },
      { label: "Submissions", path: "submissions", icon: Send },
    ],
  },
  {
    title: "Trace",
    items: [
      { label: "Data", path: "datasets", icon: Database },
      { label: "Issues", path: "issues", icon: Bug },
      { label: "Runs", path: "runs", icon: Play },
      { label: "Steps", path: "steps", icon: Footprints },
      { label: "Timeline", path: "timeline", icon: Clock },
      { label: "Activity", path: "activity", icon: Activity },
    ],
  },
  {
    items: [
      { label: "Graph", path: "graph", icon: Network },
      { label: "Search", path: "search", icon: Search },
      { label: "Agents", path: "agents", icon: Bot },
      { label: "Settings", path: "settings", icon: Settings },
    ],
  },
];
