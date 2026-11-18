import { Compass, Search } from "lucide-react";
import { useState } from "react";
import { useMe } from "@/api/core";
import { useProjectList } from "@/api/sharing";
import { EmptyState } from "@/components/EmptyState";
import { ErrorBox } from "@/components/ErrorBox";
import { Input } from "@/components/Input";
import { PageHeader } from "@/components/PageHeader";
import { PageSpinner } from "@/components/Spinner";
import { ProjectCard } from "./ProjectCard";

/** Public projects anyone can read (logged-in people can pin them). */
export default function ExplorePage() {
  const [q, setQ] = useState("");
  const { data: me } = useMe();
  const { data, isLoading, error } = useProjectList({ scope: "public", q: q.trim() || undefined, archived: "all" });
  return (
    <div>
      <PageHeader title="Explore" description="Open research projects. Anyone can read them and follow the trail." />
      <div className="relative mb-6 max-w-md">
        <Search size={15} className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted" />
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search public projects" className="pl-9" aria-label="Search public projects" />
      </div>
      <ErrorBox error={error} />
      {isLoading ? (
        <PageSpinner />
      ) : data && data.items.length > 0 ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {data.items.map((p) => (
            <ProjectCard key={p.id} project={p} canPin={!!me?.user} />
          ))}
        </div>
      ) : (
        <EmptyState icon={<Compass />} title={q ? "No public projects match" : "No public projects yet"}>
          {q ? "Try other words." : "When a team makes its project public, it shows up here."}
        </EmptyState>
      )}
    </div>
  );
}
