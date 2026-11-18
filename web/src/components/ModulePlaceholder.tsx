import { Hammer } from "lucide-react";
import type { ReactNode } from "react";
import { EmptyState } from "./EmptyState";
import { PageHeader } from "./PageHeader";

/** Temporary page body used until a module builds its page. */
export function ModulePlaceholder({ title, description, children }: { title: ReactNode; description?: ReactNode; children?: ReactNode }) {
  return (
    <div>
      <PageHeader title={title} description={description} />
      <EmptyState icon={<Hammer />} title="Coming soon">
        This part of Cairn is being built.
      </EmptyState>
      {children}
    </div>
  );
}
