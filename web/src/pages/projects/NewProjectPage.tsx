import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Navigate, useNavigate } from "react-router";
import { api } from "@/api/client";
import { useMe, type Project } from "@/api/core";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { ErrorBox } from "@/components/ErrorBox";
import { Input } from "@/components/Input";
import { PageHeader } from "@/components/PageHeader";
import { Select } from "@/components/Select";
import { PageSpinner } from "@/components/Spinner";
import { Textarea } from "@/components/Textarea";

export default function NewProjectPage() {
  const { data: me, isLoading } = useMe();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [form, setForm] = useState({ name: "", slug: "", description: "", visibility: "private" });
  const create = useMutation({
    mutationFn: () => api.post<Project>("/projects", { ...form, slug: form.slug.trim() || undefined }),
    onSuccess: (p) => {
      qc.invalidateQueries({ queryKey: ["projects"] });
      navigate(`/p/${p.slug}`);
    },
  });
  if (isLoading) return <PageSpinner />;
  if (!me?.user) return <Navigate to="/login?next=/new" replace />;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate();
  };
  return (
    <div className="max-w-xl">
      <PageHeader title="New project" description="A project holds your team's ideas, discussions, results, tasks and the trail of what was done." />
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
          <ErrorBox error={create.error} />
          <div className="flex justify-end">
            <Button type="submit" variant="primary" loading={create.isPending}>
              Create project
            </Button>
          </div>
        </form>
      </Card>
    </div>
  );
}
