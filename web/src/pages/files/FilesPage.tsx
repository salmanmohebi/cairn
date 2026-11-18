import { EmptyState, PageHeader } from "@/components";

/** Files (module S). Foundation placeholder: module S builds this page. */
export default function FilesPage() {
  return (
    <div>
      <PageHeader title="Files" description="The project folder: every item as a Markdown file, with history." />
      <EmptyState title="Coming soon">This page is being built.</EmptyState>
    </div>
  );
}
