import { Compass, FolderPlus, Plus } from "lucide-react";
import { Navigate } from "react-router";
import { useMe, useProjects } from "@/api/core";
import { ButtonLink } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";
import { ErrorBox } from "@/components/ErrorBox";
import { PageHeader } from "@/components/PageHeader";
import { PageSpinner } from "@/components/Spinner";
import { ProjectCard } from "./ProjectCard";

/** "/": your projects. Anonymous visitors go to Explore. */
export default function ProjectsPage() {
  const { data: me, isLoading: meLoading } = useMe();
  const { data, isLoading, error } = useProjects("mine");
  if (meLoading) return <PageSpinner />;
  if (!me?.user) return <Navigate to="/explore" replace />;
  return (
    <div>
      <PageHeader
        title="Your projects"
        description="Spaces where your team and your agents think, share and work together."
        actions={
          <>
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
    </div>
  );
}
