/**
 * All routes. Project pages live under /p/:slug. URLs here must match cairn/entities.py on the backend.
 *
 * One design for every page. The sidebar (layout/nav.ts NAV) has 8 rows, plus 4 rows in Full
 * Cairn (Literature, Submissions, Log, Code); those 4 pages open by URL in Lite too. Old URLs of
 * removed or merged pages redirect to the page that holds them now (Story, Map, Numbers, Status,
 * This week -> Home; Boards and Discussions -> Ideas; Presentations -> All files; Live -> Log).
 */
import { lazy } from "react";
import { createBrowserRouter, Navigate, useParams, useSearchParams, type RouteObject } from "react-router";
import App from "./App";
import { AppLayout, AuthLayout } from "./layout/AppLayout";
import NotFoundPage from "./layout/NotFoundPage";
import { ProjectLayout } from "./layout/ProjectLayout";
import { SharedLayout } from "./layout/SharedLayout";

const page = (load: () => Promise<{ default: React.ComponentType }>) => {
  const C = lazy(load);
  return <C />;
};

// auth (core)
const login = () => page(() => import("./pages/auth/LoginPage"));
const register = () => page(() => import("./pages/auth/RegisterPage"));
// password reset by e-mail (PLAN C6; the pages say "ask an admin" when the server has no e-mail)
const forgot = () => page(() => import("./pages/auth/ForgotPage"));
const reset = () => page(() => import("./pages/auth/ResetPage"));

/** An old URL: go to its new place. `to` gets the route params (e.g. the project slug). */
function Redirect({ to }: { to: (params: Readonly<Record<string, string | undefined>>) => string }) {
  const params = useParams();
  return <Navigate replace to={to(params)} />;
}
const go = (to: (p: Readonly<Record<string, string | undefined>>) => string) => <Redirect to={to} />;
/** /p/:slug/agents/connect?agent=… -> /agents/connect?project=:slug&agent=… */
function ConnectRedirect() {
  const { slug } = useParams();
  const [search] = useSearchParams();
  const next = new URLSearchParams(search);
  next.set("project", slug ?? "");
  return <Navigate replace to={`/agents/connect?${next.toString()}`} />;
}
const inProject = (rel: string) => go((p) => `/p/${p.slug}${rel ? `/${rel}` : ""}`);

export const projectRoutes: RouteObject[] = [
  // Home: get started, for you, where we stand, what changed
  { index: true, element: page(() => import("./pages/home/HomePage")) },
  // Ideas (with the open questions = discussion threads)
  { path: "ideas", element: page(() => import("./pages/ideas/IdeasPage")) },
  { path: "ideas/:number", element: page(() => import("./pages/ideas/IdeaPage")) },
  { path: "discussions/:number", element: page(() => import("./pages/talk/ThreadPage")) },
  // Tasks, Meetings, Decisions, Docs
  { path: "tasks", element: page(() => import("./pages/tasks/BoardPage")) },
  { path: "tasks/:number", element: page(() => import("./pages/tasks/TaskPage")) },
  { path: "meetings", element: page(() => import("./pages/docs/MeetingsPage")) },
  { path: "meetings/:meetingId", element: page(() => import("./pages/docs/MeetingPage")) },
  { path: "decisions", element: page(() => import("./pages/tasks/DecisionsPage")) },
  { path: "decisions/:number", element: page(() => import("./pages/tasks/DecisionPage")) },
  { path: "docs", element: page(() => import("./pages/docs/DocsPage")) },
  { path: "docs/:docId", element: page(() => import("./pages/docs/DocPage")) },
  { path: "files", element: page(() => import("./pages/files/FilesPage")) },
  { path: "files/*", element: page(() => import("./pages/files/FilesPage")) },
  // Data: datasets, open issues, data locations
  { path: "datasets", element: page(() => import("./pages/data/DatasetsPage")) },
  { path: "datasets/:datasetId", element: page(() => import("./pages/data/DatasetPage")) },
  { path: "issues", element: page(() => import("./pages/data/IssuesPage")) },
  { path: "issues/:number", element: page(() => import("./pages/data/IssuePage")) },
  { path: "locations", element: page(() => import("./pages/data/LocationsPage")) },
  // Experiments: results, runs, recent steps (+ the "All ..." lists)
  { path: "experiments", element: page(() => import("./pages/experiments/ExperimentsPage")) },
  { path: "experiments/compare", element: page(() => import("./pages/experiments/ComparePage")) },
  { path: "results", element: page(() => import("./pages/log/ResultsPage")) },
  { path: "results/:findingId", element: page(() => import("./pages/log/ResultPage")) },
  { path: "runs", element: page(() => import("./pages/log/RunsPage")) },
  { path: "runs/:runId", element: page(() => import("./pages/log/RunPage")) },
  { path: "steps", element: page(() => import("./pages/log/StepsPage")) },
  { path: "steps/:stepId", element: page(() => import("./pages/log/StepPage")) },
  // Full Cairn rows (they open by URL in Lite too): Literature, Submissions, Log, Code
  { path: "literature", element: page(() => import("./pages/literature/PapersPage")) },
  { path: "literature/:paperId", element: page(() => import("./pages/literature/PaperPage")) },
  { path: "submissions", element: page(() => import("./pages/submissions/SubmissionsPage")) },
  { path: "submissions/:submissionId", element: page(() => import("./pages/submissions/SubmissionPage")) },
  { path: "timeline", element: page(() => import("./pages/log/TimelinePage")) },
  { path: "repos", element: page(() => import("./pages/repos/ReposPage")) },
  { path: "repos/:owner/:name", element: page(() => import("./pages/repos/RepoPage")) },
  // search, settings, agents
  { path: "search", element: page(() => import("./pages/search/SearchPage")) },
  { path: "agents", element: page(() => import("./pages/agents/AgentsPage")) },
  { path: "settings", element: page(() => import("./pages/settings/ProjectSettingsPage")) },
  { path: "settings/sharing", element: page(() => import("./pages/sharing/MembersSharingPage")) },
  // old URLs of removed or merged pages: they go to the page that holds them now
  ...["digest", "status", "story", "graph", "overview"].map((path) => ({ path, element: inProject("") })),
  { path: "boards", element: inProject("ideas") },
  { path: "boards/:boardId", element: inProject("ideas") },
  { path: "discussions", element: inProject("ideas?show=questions") },
  { path: "literature/suggestions", element: inProject("literature?show=suggested") },
  { path: "literature/radar", element: inProject("literature") },
  { path: "activity", element: inProject("timeline") },
  { path: "presentations", element: inProject("files/presentations") },
  { path: "presentations/:name", element: go((p) => `/p/${p.slug}/files/presentations/${p.name}.md`) },
  { path: "presentations/:name/present", element: go((p) => `/p/${p.slug}/files/presentations/${p.name}.md`) },
  { path: "agents/connect", element: <ConnectRedirect /> },
  { path: "*", element: <NotFoundPage /> },
];

export const routes: RouteObject[] = [
  {
    element: <App />,
    children: [
      {
        element: <AuthLayout />,
        children: [
          { path: "login", element: login() },
          { path: "register", element: register() },
          { path: "forgot", element: forgot() },
          { path: "reset", element: reset() },
          { path: "reset/:token", element: reset() },
          // privacy and terms (PLAN C6): readable without an account
          { path: "privacy", element: page(() => import("./pages/legal/PrivacyPage")) },
          { path: "terms", element: page(() => import("./pages/legal/TermsPage")) },
          // v2: open an invite link: log in or register, then join (L)
          { path: "invite/:token", element: page(() => import("./pages/sharing/InvitePage")) },
        ],
      },
      {
        element: <AppLayout />,
        children: [
          { index: true, element: page(() => import("./pages/projects/ProjectsPage")) },
          { path: "explore", element: <Navigate replace to="/" /> },
          { path: "guide", element: page(() => import("./pages/guide/GuidePage")) },
          { path: "new", element: page(() => import("./pages/projects/NewProjectPage")) },
          { path: "inbox", element: page(() => import("./pages/talk/InboxPage")) },
          { path: "search", element: page(() => import("./pages/search/SearchPage")) },
          { path: "agents", element: page(() => import("./pages/agents/AgentsPage")) },
          { path: "agents/connect", element: page(() => import("./pages/agents/ConnectPage")) },
          { path: "settings", element: page(() => import("./pages/settings/UserSettingsPage")) },
          { path: "*", element: <NotFoundPage /> },
        ],
      },
      { path: "p/:slug", element: <ProjectLayout />, children: projectRoutes },
    ],
  },
  // v2: share links (L). Outside App: no command palette, no login redirect, minimal layout.
  {
    path: "s/:token",
    element: <SharedLayout />,
    children: [
      { index: true, element: page(() => import("./pages/sharing/SharedViewPage")) },
      { path: "*", element: page(() => import("./pages/sharing/SharedViewPage")) },
    ],
  },
];

export const router = createBrowserRouter(routes);
