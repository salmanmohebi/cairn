import { EmptyState, PageHeader } from "@/components";

/** Repo (module K). Foundation placeholder: module K builds this page. */
export default function RepoPage() {
  return (
    <div>
      <PageHeader title="Repo" description="Issues, pull requests, commits and README of a connected repository." />
      <EmptyState title="Coming soon">This page is being built.</EmptyState>
    </div>
  );
}
