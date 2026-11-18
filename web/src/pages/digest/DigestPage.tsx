import { EmptyState, PageHeader } from "@/components";

/** This week (module O). Foundation placeholder: module O builds this page. */
export default function DigestPage() {
  return (
    <div>
      <PageHeader title="This week" description="What happened in the project: results, decisions, issues, ideas and steps." />
      <EmptyState title="Coming soon">This page is being built.</EmptyState>
    </div>
  );
}
