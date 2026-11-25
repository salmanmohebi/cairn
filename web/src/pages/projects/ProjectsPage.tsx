import { FolderPlus, Plus, Search, Star } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router";
import { useMe, useProjects } from "@/api/core";
import { useCreateExampleProject } from "@/api/inbox";
import { useProjectList } from "@/api/sharing";
import { ButtonLink } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";
import { ErrorBox } from "@/components/ErrorBox";
import { Input } from "@/components/Input";
import { PageHeader } from "@/components/PageHeader";
import { PageSpinner } from "@/components/Spinner";
import { Tabs } from "@/components/Tabs";
import { ProjectCard } from "./ProjectCard";
import { WelcomePage } from "./WelcomePage";

type Filter = "active" | "archived" | "all";
const FILTER_STORE = "cairn.projects-filter";

function loadFilter(): Filter {
  try {
    const v = localStorage.getItem(FILTER_STORE);
    return v === "archived" || v === "all" ? v : "active";
  } catch {
    return "active";
  }
}

/** "/": your projects (search, pin, archived filter, your role), then the public projects of other
 * teams (only when there are some; the old /explore page). Anonymous visitors see the welcome page. */
export default function ProjectsPage() {
  const { data: me, isLoading: meLoading } = useMe();
  const [q, setQ] = useState("");
  const [filter, setFilterState] = useState<Filter>(loadFilter);
  const setFilter = (f: string) => {
    setFilterState(f as Filter);
    try {
      localStorage.setItem(FILTER_STORE, f);
    } catch {
      /* ignore */
    }
  };
  const query = q.trim() || undefined;
  const { data, isLoading, error, isFetching } = useProjectList({ scope: "mine", q: query, archived: filter });
  const { data: allMine } = useProjectList({ scope: "mine", archived: "all" });
  const { data: publicProjects } = useProjects("public");
  const mineIds = new Set(allMine?.items.map((p) => p.id));
  const [allPublic, setAllPublic] = useState(false);
  const othersAll = (publicProjects?.items ?? []).filter((p) => !mineIds.has(p.id) && (!query || `${p.name} ${p.description}`.toLowerCase().includes(query.toLowerCase())));
  const others = allPublic ? othersAll : othersAll.slice(0, 6);
  if (meLoading) return <PageSpinner />;
  if (!me?.user) return <WelcomePage />;
  const items = data?.items ?? [];
  const pinned = items.filter((p) => p.pinned);
  const rest = items.filter((p) => !p.pinned);
  const archivedCount = (allMine?.items ?? []).filter((p) => p.archived_at).length;
  const hasAny = (allMine?.items.length ?? 0) > 0;
  return (
    <div>
      <PageHeader
        title="Your projects"
        description="Spaces where your team and your agents think, share and work together."
        actions={
          <ButtonLink to="/new" variant="primary" icon={<Plus size={15} />}>
            New project
          </ButtonLink>
        }
      />
      {hasAny && (
        <div className="mb-5 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="relative w-full sm:max-w-xs">
            <Search size={15} className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted" />
            <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search your projects" className="pl-9" aria-label="Search your projects" />
          </div>
          {archivedCount > 0 && (
            <Tabs
              value={filter}
              onChange={setFilter}
              tabs={[
                { id: "active", label: "Active" },
                { id: "archived", label: "Archived", count: archivedCount },
                { id: "all", label: "All" },
              ]}
            />
          )}
        </div>
      )}
      <ErrorBox error={error} />
      {isLoading ? (
        <PageSpinner />
      ) : items.length > 0 ? (
        <div className={isFetching ? "opacity-70 transition-opacity" : undefined}>
          {pinned.length > 0 && (
            <section className="mb-6">
              <h2 className="mb-2 flex items-center gap-1.5 text-sm font-medium text-muted">
                <Star size={14} className="text-warn" fill="currentColor" /> Pinned
              </h2>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                {pinned.map((p) => (
                  <ProjectCard key={p.id} project={p} canPin />
                ))}
              </div>
            </section>
          )}
          {rest.length > 0 && (
            <section>
              {pinned.length > 0 && <h2 className="mb-2 text-sm font-medium text-muted">Other projects</h2>}
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                {rest.map((p) => (
                  <ProjectCard key={p.id} project={p} canPin />
                ))}
              </div>
            </section>
          )}
        </div>
      ) : hasAny ? (
        <EmptyState icon={<Search />} title={query ? "No projects match" : filter === "archived" ? "No archived projects" : "No active projects"}>
          {query ? "Try other words." : "Change the filter to see your other projects."}
        </EmptyState>
      ) : (
        <EmptyState
          icon={<FolderPlus />}
          title="No projects yet"
          action={
            <ButtonLink to="/new" variant="primary" icon={<Plus size={15} />}>
              Create your first project
            </ButtonLink>
          }
        >
          Create a project, invite your team, and connect your agents. Got an invite link? Open it to join.{" "}
          <ExampleLink />
        </EmptyState>
      )}
      {others.length > 0 && (
        <section id="public-projects" className="mt-10 scroll-mt-20">
          <div className="mb-3 flex items-center justify-between gap-3">
            <div>
              <h2 className="text-base font-semibold text-fg">Public projects</h2>
              <p className="text-sm text-muted">Open projects from other teams. Anyone can read them.</p>
            </div>
            {othersAll.length > others.length && (
              <button type="button" onClick={() => setAllPublic(true)} className="shrink-0 text-sm text-accent hover:underline">
                Show all {othersAll.length}
              </button>
            )}
          </div>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {others.map((p) => (
              <ProjectCard key={p.id} project={p} canPin />
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

/** "Look around in the example project first" (P1 day one): a new fictional project, deletable. */
function ExampleLink() {
  const example = useCreateExampleProject();
  const navigate = useNavigate();
  // mutateAsync, not mutate(..., { onSuccess }): the new project refreshes the list, which
  // replaces this empty state (and unmounts this link) before a per-call onSuccess would run.
  const open = () =>
    example
      .mutateAsync()
      .then((p) => navigate(p.url))
      .catch(() => undefined); // shown below while this link is still on screen
  return (
    <>
      <button type="button" onClick={open} disabled={example.isPending} className="text-accent underline hover:no-underline">
        {example.isPending ? "Making the example project…" : "Or look around in a fictional example project first."}
      </button>
      {example.error ? <span className="block text-danger">Could not make the example project.</span> : null}
    </>
  );
}
