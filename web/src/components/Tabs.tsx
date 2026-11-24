import clsx from "clsx";
import type { ReactNode } from "react";
import { useSearchParams } from "react-router";

export type TabItem = { id: string; label: ReactNode; count?: number; icon?: ReactNode };

/** Read/write the active tab in the URL (?tab=...), so links like ".../datasets/x?tab=comments" work. */
export function useTabParam(defaultTab: string, param = "tab"): [string, (tab: string) => void] {
  const [params, setParams] = useSearchParams();
  const value = params.get(param) ?? defaultTab;
  const set = (tab: string) => {
    const next = new URLSearchParams(params);
    if (tab === defaultTab) next.delete(param);
    else next.set(param, tab);
    setParams(next, { replace: true });
  };
  return [value, set];
}

/** Controlled tabs: <Tabs tabs={[{id:"card",label:"Card"}]} value={tab} onChange={setTab} /> */
export function Tabs({ tabs, value, onChange, className }: { tabs: TabItem[]; value: string; onChange: (id: string) => void; className?: string }) {
  return (
    <div role="tablist" className={clsx("flex gap-1 overflow-x-auto border-b border-line", className)}>
      {tabs.map((t) => {
        const active = t.id === value;
        return (
          <button
            key={t.id}
            role="tab"
            type="button"
            aria-selected={active}
            onClick={() => onChange(t.id)}
            className={clsx(
              "-mb-px inline-flex items-center gap-1.5 border-b-2 px-2.5 py-2 text-sm whitespace-nowrap transition-colors sm:px-3",
              active ? "border-accent font-medium text-fg" : "border-transparent text-muted hover:text-fg",
            )}
          >
            {t.icon}
            {t.label}
            {t.count !== undefined && <span className="rounded-full bg-subtle px-1.5 text-xs text-muted">{t.count}</span>}
          </button>
        );
      })}
    </div>
  );
}
