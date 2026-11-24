import { useMutation, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { Check, FlaskConical, Square } from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";
import { Navigate, useNavigate } from "react-router";
import { api } from "@/api/client";
import { useMe, type Project } from "@/api/core";
import { applyProjectTemplate, useProjectTemplates, type ProjectTemplate } from "@/api/extras";
import { useCreateExampleProject } from "@/api/inbox";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { ErrorBox } from "@/components/ErrorBox";
import { Input } from "@/components/Input";
import { PageHeader } from "@/components/PageHeader";
import { Select } from "@/components/Select";
import { PageSpinner, Spinner } from "@/components/Spinner";
import { Textarea } from "@/components/Textarea";

const TEMPLATE_ICONS: Record<string, ReactNode> = {
  empty: <Square size={18} />,
  "ml-research": <FlaskConical size={18} />,
};

export default function NewProjectPage() {
  const { data: me, isLoading } = useMe();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const templates = useProjectTemplates();
  const [form, setForm] = useState({ name: "", slug: "", description: "", visibility: "private" });
  const [template, setTemplate] = useState("empty");
  const create = useMutation({
    mutationFn: async () => {
      const p = await api.post<Project>("/projects", { ...form, slug: form.slug.trim() || undefined });
      if (template !== "empty") {
        try {
          await applyProjectTemplate(template, p.slug);
        } catch {
          // The project exists; the template can be applied again later. Open the project anyway.
        }
      }
      return p;
    },
    onSuccess: (p) => {
      qc.invalidateQueries({ queryKey: ["projects"] });
      navigate(`/p/${p.slug}`);
    },
  });
  const example = useCreateExampleProject();
  if (isLoading) return <PageSpinner />;
  if (!me?.user) return <Navigate to="/login?next=/new" replace />;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate();
  };
  return (
    <div className="max-w-2xl">
      <PageHeader title="New project" description="A project holds your team's ideas, questions, results, tasks and the trail of what was done." />
      <Card>
        <form onSubmit={submit} className="space-y-4">
          <Input label="Name" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="e.g. Glacier melt forecasting" />
          <Input
            label="Short name (optional)"
            hint="Used in links: /p/short-name. Lowercase letters, numbers and dashes. Made from the name if empty."
            value={form.slug}
            pattern="[a-z0-9][a-z0-9\-]*[a-z0-9]"
            onChange={(e) => setForm({ ...form, slug: e.target.value })}
          />
          <Textarea label="Description" rows={3} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
          <Select
            label="Visibility"
            value={form.visibility}
            onChange={(e) => setForm({ ...form, visibility: e.target.value })}
            options={[
              { value: "private", label: "Private: only members can see it" },
              { value: "public", label: "Public: anyone can read it" },
            ]}
          />
          <fieldset>
            <legend className="mb-1.5 text-sm font-medium text-fg">Start from</legend>
            {templates.isLoading ? (
              <Spinner label="Loading templates" />
            ) : templates.error ? (
              <p className="text-sm text-muted">Templates are not available right now. The project starts empty.</p>
            ) : (
              <div className="grid gap-2 sm:grid-cols-2" role="radiogroup">
                {(templates.data ?? []).map((t) => (
                  <TemplateOption key={t.id} t={t} selected={template === t.id} onSelect={() => setTemplate(t.id)} />
                ))}
              </div>
            )}
          </fieldset>
          <ErrorBox error={create.error} />
          <div className="flex justify-end">
            <Button type="submit" variant="primary" loading={create.isPending}>
              Create project
            </Button>
          </div>
        </form>
      </Card>
      <section aria-labelledby="example-title" className="mt-6 flex flex-col gap-3 border-t border-line pt-5 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0">
          <h2 id="example-title" className="text-sm font-semibold text-fg">
            Want to look around first?
          </h2>
          <p className="mt-0.5 text-sm text-muted">
            Start from the example project: a small, fictional study with data, runs, results and a data issue. It is clearly labelled and you can delete it any time.
          </p>
        </div>
        <Button className="shrink-0" onClick={() => example.mutate(undefined, { onSuccess: (p) => navigate(p.url) })} loading={example.isPending}>
          Start from the example project
        </Button>
      </section>
      <ErrorBox error={example.error} className="mt-2" />
    </div>
  );
}

function TemplateOption({ t, selected, onSelect }: { t: ProjectTemplate; selected: boolean; onSelect: () => void }) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={selected}
      onClick={onSelect}
      className={clsx(
        "relative flex h-full w-full flex-col gap-1.5 rounded-lg border p-3 text-left transition",
        selected ? "border-accent bg-accent-soft/40 ring-1 ring-accent" : "border-line bg-surface hover:border-line-strong",
      )}
    >
      <span className="flex items-center gap-2 font-medium text-fg">
        <span className="text-accent">{TEMPLATE_ICONS[t.id]}</span>
        {t.title}
        {selected && <Check size={15} className="ml-auto text-accent" aria-hidden />}
      </span>
      <span className="text-sm text-muted">{t.description}</span>
      {t.docs.length > 0 && <span className="text-meta text-muted">{`${t.docs.length} docs: ${t.docs.map((d) => d.title).join(", ")}`}</span>}
    </button>
  );
}
