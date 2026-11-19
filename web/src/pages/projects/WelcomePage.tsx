import { BookOpen, Bot, ClipboardList, Compass, Eye, FolderTree, LogIn } from "lucide-react";
import { useProjects } from "@/api/core";
import { ButtonLink } from "@/components/Button";
import { Card } from "@/components/Card";
import { PARTS } from "../guide/parts";
import { ProjectCard } from "./ProjectCard";

const HIGHLIGHTS = [
  {
    icon: FolderTree,
    title: "Plain files you own",
    text: "Every idea, result and doc is a Markdown file in a git folder. Edit it in Obsidian or VS Code; Cairn keeps up.",
  },
  {
    icon: ClipboardList,
    title: "Status and slides from your data",
    text: "One page with where the project stands now, and a draft deck for the group meeting made from it.",
  },
  {
    icon: Bot,
    title: "Your agents, with limits",
    text: "Claude Code or Codex log their work through MCP, with a token that can only add work, or only read.",
  },
];

/** "/" for visitors who are not logged in: what Cairn is, and how to get in. */
export function WelcomePage() {
  const { data } = useProjects("public");
  const projects = (data?.items ?? []).slice(0, 6);
  return (
    <div className="space-y-10">
      <section className="pt-4 sm:pt-10">
        <h1 className="max-w-2xl text-2xl font-semibold tracking-tight text-fg sm:text-3xl">
          A shared research space for your team and your agents.
        </h1>
        <p className="mt-3 max-w-2xl text-base text-muted">
          Discuss ideas, share results, plan the work, and keep the full trail from data to paper. New people see what was done
          and why, and nobody hits the same data bug twice.
        </p>
        <div className="mt-6 flex flex-wrap gap-2">
          <ButtonLink to="/login" variant="primary" icon={<LogIn size={15} />}>
            Log in
          </ButtonLink>
          {projects[0] && (
            <ButtonLink to={`/p/${projects[0].slug}`} icon={<Eye size={15} />}>
              See an example project
            </ButtonLink>
          )}
          <ButtonLink to="/guide" icon={<BookOpen size={15} />}>
            How it works
          </ButtonLink>
          <ButtonLink to="/explore" variant="ghost" icon={<Compass size={15} />}>
            Public projects
          </ButtonLink>
        </div>
        <p className="mt-3 text-sm text-muted">
          Public projects can be read without an account. Private projects are visible only after you log in.
        </p>
      </section>

      <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {PARTS.map((p) => (
          <Card key={p.title}>
            <div className="flex items-center gap-2">
              <p.icon size={18} className="text-accent" />
              <h2 className="font-semibold text-fg">{p.title}</h2>
            </div>
            <p className="mt-1 text-sm text-muted">{p.summary}</p>
          </Card>
        ))}
      </section>

      <section className="grid gap-4 md:grid-cols-3">
        {HIGHLIGHTS.map((h) => (
          <div key={h.title} className="rounded-lg border border-line bg-surface p-4">
            <div className="flex items-center gap-2 font-semibold text-fg">
              <h.icon size={16} className="shrink-0 text-accent" aria-hidden /> {h.title}
            </div>
            <p className="mt-1.5 text-sm text-muted">{h.text}</p>
          </div>
        ))}
      </section>

      {projects.length > 0 && (
        <section>
          <h2 className="mb-3 text-base font-semibold text-fg">Public projects</h2>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {projects.map((p) => (
              <ProjectCard key={p.id} project={p} />
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
