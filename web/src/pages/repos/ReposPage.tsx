import { EmptyState, PageHeader } from "@/components";

/** Repos (module K). Foundation placeholder: module K builds this page. */
export default function ReposPage() {
  return (
    <div>
      <PageHeader title="Repos" description="GitHub repositories connected to this project." />
      <EmptyState title="Coming soon">This page is being built.</EmptyState>
    </div>
  );
}
