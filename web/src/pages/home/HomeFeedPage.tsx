import { useProject, useProjectSlug } from "@/api/core";
import { Card } from "@/components/Card";
import { Markdown } from "@/components/Markdown";
import { ModulePlaceholder } from "@/components/ModulePlaceholder";

/** Home: the project landing page (the feed). TODO(module J): build the feed. */
export default function HomeFeedPage() {
  const slug = useProjectSlug();
  const { data: project } = useProject(slug);
  return (
    <ModulePlaceholder title={project?.name ?? "Home"} description={project?.description || "What is new in this project: ideas, results, discussions and more."}>
      {project?.start_here && (
        <Card title="Start here" className="mt-6">
          <Markdown projectSlug={slug}>{project.start_here}</Markdown>
        </Card>
      )}
    </ModulePlaceholder>
  );
}
