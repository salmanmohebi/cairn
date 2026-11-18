import { BookOpen, Compass, FolderPlus, Plus } from "lucide-react";
import { Link } from "react-router";
import { useMe, useProjects } from "@/api/core";
import { ButtonLink } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";
import { ErrorBox } from "@/components/ErrorBox";
import { PageHeader } from "@/components/PageHeader";
import { PageSpinner } from "@/components/Spinner";
import { ProjectCard } from "./ProjectCard";
import { WelcomePage } from "./WelcomePage";

/** "/": your projects. Anonymous visitors see the welcome page. */
export default function ProjectsPage() {
  const { data: me, isLoading: meLoading } = useMe();
  const { data, isLoading, error } = useProjects("mine");
  const { data: publicProjects } = useProjects("public");
  const mineIds = new Set(data?.items.map((p) => p.id));
  const others = (publicProjects?.items ?? []).filter((p) => !mineIds.has(p.id)).slice(0, 6);
  if (meLoading) return <PageSpinner />;
  if (!me?.user) return <WelcomePage />;
  return (
    <div>
      <PageHeader
        title="Your projects"
        description="Spaces where your team and your agents think, share and work together."
        actions={
          <>
            <ButtonLink to="/guide" variant="ghost" icon={<BookOpen size={15} />}>
              How it works
            </ButtonLink>
            <ButtonLink to="/explore" icon={<Compass size={15} />}>
              Explore
            </ButtonLink>
            <ButtonLink to="/new" variant="primary" icon={<Plus size={15} />}>
              New project
            </ButtonLink>
          </>
        }
      />
      <ErrorBox error={error} />
      {isLoading ? (
        <PageSpinner />
      ) : data && data.items.length > 0 ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {data.items.map((p) => (
            <ProjectCard key={p.id} project={p} />
          ))}
        </div>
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
          Create a project, invite your team, and connect your agents.
        </EmptyState>
      )}
      {others.length > 0 && (
        <section className="mt-10">
          <div className="mb-3 flex items-center justify-between gap-3">
            <div>
              <h2 className="text-base font-semibold text-fg">Public projects</h2>
              <p className="text-sm text-muted">Open projects from other teams. Anyone can read them.</p>
            </div>
            <Link to="/explore" className="shrink-0 text-sm text-accent hover:underline">
              See all
            </Link>
          </div>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {others.map((p) => (
              <ProjectCard key={p.id} project={p} />
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
