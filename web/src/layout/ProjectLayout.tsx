import { Archive } from "lucide-react";
import { Suspense, useEffect, useRef, useState } from "react";
import clsx from "clsx";
import { Link, Navigate, Outlet, useLocation, useParams, useSearchParams } from "react-router";
import { ApiError } from "@/api/client";
import { useProject } from "@/api/core";
import { useProjectLive } from "@/api/live";
import type { ProjectV2 } from "@/api/sharing";
import { EntityLink } from "@/components/EntityLink";
import { ButtonLink } from "@/components/Button";
import { COLLAPSE_KEYS, isTyping, useCollapsed } from "@/components/collapse";
import { EmptyState } from "@/components/EmptyState";
import { ErrorBox } from "@/components/ErrorBox";
import { PageSpinner } from "@/components/Spinner";
import { useLite } from "./lite";
import { LogStepHost } from "./LogStepHost";
import { NewItemHost } from "./NewItemHost";
import { ReportIssueHost } from "./ReportIssueHost";
import { currentTabs, guestBlocked, isLimitedGuest, relPath, scopeRefs, scopeSections, tabHref, visibleLiteNav, visibleNav } from "./nav";
import { Sidebar } from "./Sidebar";
import { MAIN_ID, SkipLink } from "./SkipLink";
import { useFocusTrap } from "@/components/focusTrap";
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
  // the left navigation can collapse to an icon rail (SPEC-V2 U.1): button or the `[` key
  const [navCollapsed, setNavCollapsed] = useCollapsed(COLLAPSE_KEYS.nav);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "[" || e.metaKey || e.ctrlKey || e.altKey || e.defaultPrevented || isTyping(e)) return;
      if (document.querySelector("[role=dialog][aria-modal=true]")) return;
      e.preventDefault();
      setNavCollapsed((c) => !c);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [setNavCollapsed]);
  useEffect(() => setDrawer(false), [location.pathname]);
  // the drawer is a modal dialog: Escape closes it, Tab stays inside it, focus moves into it while
  // open and goes back to the menu button when it closes (DESIGN.md: overlays use useFocusTrap)
  useFocusTrap(drawerRef, drawer, { onEscape: () => setDrawer(false) });
  useEffect(() => {
    if (project) document.title = `${project.name} · Cairn`;
  }, [project]);

  return (
    <div className="min-h-screen bg-bg">
      <SkipLink />
      <TopBar onMenu={() => setDrawer(true)} />
      {isLoading && <PageSpinner />}
      {error && (
        <main id={MAIN_ID} tabIndex={-1} className="mx-auto max-w-xl px-4 py-16 outline-none">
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
          <aside
            id="project-nav"
            aria-label="Project navigation"
            className={clsx(
              "sticky top-14 hidden h-[calc(100vh-3.5rem)] shrink-0 border-r border-line bg-surface transition-[width] duration-150 lg:block",
              navCollapsed ? "w-14" : "w-56",
            )}
          >
            <Sidebar project={project} collapsed={navCollapsed} onToggle={() => setNavCollapsed((c) => !c)} controls="project-nav" />
          </aside>
          {drawer && (
            <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true" aria-label="Project navigation">
              <div className="absolute inset-0 bg-black/40" onClick={() => setDrawer(false)} aria-hidden />
              <aside ref={drawerRef} tabIndex={-1} className="absolute inset-y-0 left-0 w-64 border-r border-line bg-surface shadow-xl outline-none">
                <Sidebar project={project} onNavigate={() => setDrawer(false)} />
              </aside>
            </div>
          )}
          <main id={MAIN_ID} tabIndex={-1} className="min-w-0 flex-1 px-4 py-6 outline-none sm:px-6 lg:px-8">
            <div className="mx-auto max-w-6xl">
              {project.archived_at && (
                <div className="mb-4 flex items-center gap-2 rounded-md border border-warn/40 bg-warn-soft px-3 py-2 text-sm text-fg">
                  <Archive size={15} className="shrink-0 text-warn" />
                  <span>This project is archived. It is read-only.</span>
                </div>
              )}
              <SectionTabs project={project} pathname={location.pathname} />
              <Suspense fallback={<PageSpinner />}>
                <GuestGate project={project} pathname={location.pathname}>
                  <Outlet />
                </GuestGate>
              </Suspense>
              <LogStepHost slug={project.slug} />
              <ReportIssueHost slug={project.slug} />
              <NewItemHost slug={project.slug} />
            </div>
          </main>
        </div>
      )}
    </div>
  );
}

/** Tabs of a sidebar row with several pages (SPEC-V2 U.3: Home = Feed / This week, Story = Path /
 * Map / Numbers, ...). Shown only on those pages, not on the item pages below them. Cairn Lite has
 * no tabs: its pages link to the few other pages they need. */
function SectionTabs({ project, pathname }: { project: ProjectV2; pathname: string }) {
  const [params] = useSearchParams();
  const [lite] = useLite();
  const base = `/p/${project.slug}`;
  const hit = currentTabs(visibleNav(project), relPath(pathname, base), params.get("view"));
  if (!hit || lite) return null;
  return (
    <nav aria-label={hit.item.label} className="mb-5 flex gap-1 overflow-x-auto border-b border-line">
      {hit.item.tabs!.map((t) => {
        const active = t === hit.active;
        return (
          <Link
            key={`${t.path}:${t.view ?? ""}`}
            to={tabHref(base, t)}
            aria-current={active ? "page" : undefined}
            className={clsx(
              "-mb-px inline-flex items-center border-b-2 px-3 py-2 text-sm whitespace-nowrap transition-colors",
              active ? "border-accent font-medium text-fg" : "border-transparent text-muted hover:text-fg",
            )}
          >
            {t.label}
          </Link>
        );
      })}
    </nav>
  );
}

/** Guests of a private project (module L) land on their first shared section instead of Home,
 * because Home answers 404 without the "home" scope. With only single items shared, they get a
 * short list of those items. */
function GuestGate({ project, pathname, children }: { project: ProjectV2; pathname: string; children: React.ReactNode }) {
  const base = `/p/${project.slug}`;
  const [lite] = useLite();
  const atHome = pathname === base || pathname === `${base}/`;
  if (!atHome && guestBlocked(project, relPath(pathname, base))) {
    // one clear state instead of empty cards and failing requests (an empty card would look like "nothing here")
    return (
      <EmptyState title="This part is not shared with you">
        Use the sidebar to open the parts that are shared with you. Ask an owner if you need more.
      </EmptyState>
    );
  }
  if (!atHome || !isLimitedGuest(project) || scopeSections(project.my_scopes).has("home")) return <>{children}</>;
  // in Lite, the first shared row of the Lite sidebar (a guest must land on a page they can see there)
  const first = (lite ? visibleLiteNav(project) : visibleNav(project).flatMap((g) => g.items)).find((it) => it.section);
  if (first) return <Navigate replace to={`${base}/${first.path}`} />;
  const refs = scopeRefs(project.my_scopes);
  return (
    <EmptyState title="Shared with you">
      {refs.length === 0 ? (
        "Nothing in this project is shared with you yet. Ask an owner to share something."
      ) : (
        <ul className="mt-2 space-y-1 text-left">
          {refs.map(([type, id]) => (
            <li key={`${type}:${id}`}>
              <EntityLink projectSlug={project.slug} type={type} id={id} showType />
            </li>
          ))}
        </ul>
      )}
    </EmptyState>
  );
}
