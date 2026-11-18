import { EmptyState, PageHeader } from "@/components";

/** Shared with you (module L). Foundation placeholder: module L builds this page. */
export default function SharedViewPage() {
  return (
    <div>
      <PageHeader title="Shared with you" description="Items from a Cairn project that someone shared with you." />
      <EmptyState title="Coming soon">This page is being built.</EmptyState>
    </div>
  );
}
