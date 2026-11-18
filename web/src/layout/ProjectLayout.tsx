import { Archive } from "lucide-react";
import { Suspense, useEffect, useRef, useState } from "react";
import { Outlet, useLocation, useParams } from "react-router";
import { ApiError } from "@/api/client";
import { useProject } from "@/api/core";
import { useProjectLive } from "@/api/live";
import { ButtonLink } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";
import { ErrorBox } from "@/components/ErrorBox";
import { PageSpinner } from "@/components/Spinner";
import { LogStepHost } from "./LogStepHost";
import { ReportIssueHost } from "./ReportIssueHost";
import { Sidebar } from "./Sidebar";
import { TopBar } from "./TopBar";

/** Layout for /p/:slug/*: top bar, project sidebar (drawer on small screens) and the page. */
export function ProjectLayout() {
  const { slug } = useParams();
  const { data: project, error, isLoading } = useProject(slug);
  const [drawer, setDrawer] = useState(false);
  const location = useLocation();
  // one live connection per open project: new events refresh the pages that show them
  useProjectLive(project ? project.slug : undefined);
  const drawerRef = useRef<HTMLElement>(null);
  useEffect(() => setDrawer(false), [location.pathname]);
  // the drawer is a modal dialog: Escape closes it, focus moves into it while open
  useEffect(() => {
    if (!drawer) return;
    const before = document.activeElement as HTMLElement | null;
    drawerRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setDrawer(false);
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      before?.focus?.();
    };
  }, [drawer]);
  useEffect(() => {
    if (project) document.title = `${project.name} · Cairn`;
  }, [project]);

  return (
    <div className="min-h-screen bg-bg">
      <TopBar onMenu={() => setDrawer(true)} />
      {isLoading && <PageSpinner />}
      {error && (
        <main className="mx-auto max-w-xl px-4 py-16">
          {error instanceof ApiError && error.status === 404 ? (
            <EmptyState title="Project not found" action={<ButtonLink to="/explore">Explore public projects</ButtonLink>}>
              This project does not exist, or it is private and you are not a member. Try logging in.
            </EmptyState>
          ) : (
            <ErrorBox error={error} />
          )}
        </main>
      )}
      {project && (
        <div className="flex">
          <aside className="sticky top-14 hidden h-[calc(100vh-3.5rem)] w-56 shrink-0 border-r border-line bg-surface lg:block">
            <Sidebar project={project} />
          </aside>
          {drawer && (
            <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true" aria-label="Project navigation">
              <div className="absolute inset-0 bg-black/40" onClick={() => setDrawer(false)} aria-hidden />
              <aside ref={drawerRef} tabIndex={-1} className="absolute inset-y-0 left-0 w-64 border-r border-line bg-surface shadow-xl outline-none">
                <Sidebar project={project} onNavigate={() => setDrawer(false)} />
              </aside>
            </div>
          )}
          <main className="min-w-0 flex-1 px-4 py-6 sm:px-6 lg:px-8">
            <div className="mx-auto max-w-6xl">
              {project.archived_at && (
                <div className="mb-4 flex items-center gap-2 rounded-md border border-warn/40 bg-warn-soft px-3 py-2 text-sm text-fg">
                  <Archive size={15} className="shrink-0 text-warn" />
                  <span>This project is archived. It is read-only.</span>
                </div>
              )}
              <Suspense fallback={<PageSpinner />}>
                <Outlet />
              </Suspense>
              <LogStepHost slug={project.slug} />
              <ReportIssueHost slug={project.slug} />
            </div>
          </main>
        </div>
      )}
    </div>
  );
}
