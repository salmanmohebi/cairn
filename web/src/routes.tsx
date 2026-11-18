/**
 * All routes (shared registry: every module's pages are already listed; modules do not edit this).
 * Project pages live under /p/:slug. URLs here must match cairn/entities.py on the backend.
 */
import { lazy } from "react";
import { createBrowserRouter, type RouteObject } from "react-router";
import App from "./App";
import { AppLayout, AuthLayout } from "./layout/AppLayout";
import NotFoundPage from "./layout/NotFoundPage";
import { ProjectLayout } from "./layout/ProjectLayout";

const page = (load: () => Promise<{ default: React.ComponentType }>) => {
  const C = lazy(load);
  return <C />;
};

// auth (core)
const login = () => page(() => import("./pages/auth/LoginPage"));
const register = () => page(() => import("./pages/auth/RegisterPage"));

export const projectRoutes: RouteObject[] = [
  // home (J) + overview (G)
  { index: true, element: page(() => import("./pages/home/HomeFeedPage")) },
  { path: "overview", element: page(() => import("./pages/overview/OverviewPage")) },
  // THINK — ideas & brainstorm (I)
  { path: "ideas", element: page(() => import("./pages/ideas/IdeasPage")) },
  { path: "ideas/:number", element: page(() => import("./pages/ideas/IdeaPage")) },
  { path: "boards", element: page(() => import("./pages/ideas/BoardsPage")) },
  { path: "boards/:boardId", element: page(() => import("./pages/ideas/BoardPage")) },
  // THINK — discussions (J)
  { path: "discussions", element: page(() => import("./pages/talk/ThreadsPage")) },
  { path: "discussions/:number", element: page(() => import("./pages/talk/ThreadPage")) },
  // THINK — literature (E)
  { path: "literature", element: page(() => import("./pages/literature/PapersPage")) },
  { path: "literature/suggestions", element: page(() => import("./pages/literature/SuggestionsPage")) },
  { path: "literature/radar", element: page(() => import("./pages/literature/RadarPage")) },
  { path: "literature/:paperId", element: page(() => import("./pages/literature/PaperPage")) },
  // SHARE — results = findings (B)
  { path: "results", element: page(() => import("./pages/log/ResultsPage")) },
  { path: "results/:findingId", element: page(() => import("./pages/log/ResultPage")) },
  // WORK — tasks & decisions (D)
  { path: "tasks", element: page(() => import("./pages/tasks/BoardPage")) },
  { path: "tasks/:number", element: page(() => import("./pages/tasks/TaskPage")) },
  { path: "decisions", element: page(() => import("./pages/tasks/DecisionsPage")) },
  { path: "decisions/:number", element: page(() => import("./pages/tasks/DecisionPage")) },
  // WORK — meetings & docs (C)
  { path: "meetings", element: page(() => import("./pages/docs/MeetingsPage")) },
  { path: "meetings/:meetingId", element: page(() => import("./pages/docs/MeetingPage")) },
  { path: "docs", element: page(() => import("./pages/docs/DocsPage")) },
  { path: "docs/:docId", element: page(() => import("./pages/docs/DocPage")) },
  // TRACE — data (A)
  { path: "datasets", element: page(() => import("./pages/data/DatasetsPage")) },
  { path: "datasets/:datasetId", element: page(() => import("./pages/data/DatasetPage")) },
  { path: "issues", element: page(() => import("./pages/data/IssuesPage")) },
  { path: "issues/:number", element: page(() => import("./pages/data/IssuePage")) },
  { path: "locations", element: page(() => import("./pages/data/LocationsPage")) },
  // TRACE — log (B)
  { path: "runs", element: page(() => import("./pages/log/RunsPage")) },
  { path: "runs/:runId", element: page(() => import("./pages/log/RunPage")) },
  { path: "steps", element: page(() => import("./pages/log/StepsPage")) },
  { path: "steps/:stepId", element: page(() => import("./pages/log/StepPage")) },
  { path: "timeline", element: page(() => import("./pages/log/TimelinePage")) },
  { path: "activity", element: page(() => import("./pages/log/ActivityPage")) },
  // graph, search, settings (G); agents (F)
  { path: "graph", element: page(() => import("./pages/graph/GraphPage")) },
  { path: "search", element: page(() => import("./pages/search/SearchPage")) },
  { path: "agents", element: page(() => import("./pages/agents/AgentsPage")) },
  { path: "agents/connect", element: page(() => import("./pages/agents/ConnectPage")) },
  { path: "settings", element: page(() => import("./pages/settings/ProjectSettingsPage")) },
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
        ],
      },
      {
        element: <AppLayout />,
        children: [
          { index: true, element: page(() => import("./pages/projects/ProjectsPage")) },
          { path: "explore", element: page(() => import("./pages/projects/ExplorePage")) },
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
];

export const router = createBrowserRouter(routes);
