/**
 * Sub-pages of the sidebar row "Data" (SPEC-V2 U.3: Data = Datasets / Locations), as underline tabs.
 * It replaces the "Locations" button in the page header (U.2: one way to each place). When the
 * project layout already shows tabs for the Data row (`tabs` in layout/nav.ts), this renders
 * nothing, so the tabs never show twice. Cairn Lite has no tabs (the Data page links to Locations).
 */
import clsx from "clsx";
import { Link } from "react-router";
import { useLite } from "@/layout/lite";
import { PROJECT_NAV } from "@/layout/nav";

const layoutHasDataTabs = PROJECT_NAV.some((g) => g.items.some((it) => it.path === "datasets" && (it.tabs?.length ?? 0) > 0));

export function DataTabs({ slug, active }: { slug: string; active: "datasets" | "locations" }) {
  const [lite] = useLite();
  if (layoutHasDataTabs || lite) return null;
  const tabs = [
    { id: "datasets", label: "Datasets" },
    { id: "locations", label: "Locations" },
  ] as const;
  return (
    <nav aria-label="Data" className="mb-5 flex gap-1 overflow-x-auto border-b border-line">
      {tabs.map((t) => (
        <Link
          key={t.id}
          to={`/p/${slug}/${t.id}`}
          aria-current={t.id === active ? "page" : undefined}
          className={clsx(
            "-mb-px inline-flex items-center border-b-2 px-3 py-2 text-sm whitespace-nowrap transition-colors",
            t.id === active ? "border-accent font-medium text-fg" : "border-transparent text-muted hover:text-fg",
          )}
        >
          {t.label}
        </Link>
      ))}
    </nav>
  );
}
