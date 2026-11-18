import { EmptyState, PageHeader } from "@/components";

/** Story (module M). Foundation placeholder: module M builds this page. */
export default function StoryPage() {
  return (
    <div>
      <PageHeader title="Story" description="The path of the project, from data to release, with chapters and every step." />
      <EmptyState title="Coming soon">This page is being built.</EmptyState>
    </div>
  );
}
