/**
 * Record health (P3): one quiet line under an item's title, "Missing: license, location".
 * Each word links to its fix (the item page with ?fix=<key> opens Details, where the field is;
 * an open data issue links to the issue). The rules are built in (src/cairn/record_health.py);
 * agents get the same list with MCP `whats_missing`. Nothing shows when nothing is missing.
 */
import clsx from "clsx";
import { Fragment } from "react";
import { Link } from "react-router";
import { useItemHealth, type Gap } from "@/api/inbox";

/** `skip`: gap keys the page already shows in its own words (an empty section that says
 * "No alternatives written", an issue banner), so the same thing is not said twice. */
export function MissingLine({ projectSlug, targetType, targetId, className, skip }: { projectSlug: string; targetType: string; targetId: string; className?: string; skip?: string[] }) {
  const { data } = useItemHealth(projectSlug, targetType, targetId);
  const gaps = (data?.gaps ?? []).filter((g) => !skip?.includes(g.key));
  if (gaps.length === 0) return null;
  const missing = gaps.filter((g) => g.kind !== "warn");
  const warn = gaps.filter((g) => g.kind === "warn");
  return (
    <p className={clsx("text-sm text-muted", className)} data-testid="missing-line">
      {missing.length > 0 && (
        <>
          Missing: <Words gaps={missing} />
        </>
      )}
      {missing.length > 0 && warn.length > 0 && <span aria-hidden> · </span>}
      {warn.length > 0 && <Words gaps={warn} />}
    </p>
  );
}

function Words({ gaps }: { gaps: Gap[] }) {
  return (
    <>
      {gaps.map((g, i) => (
        <Fragment key={g.key}>
          {i > 0 && ", "}
          <Link to={g.fix} title={g.hint} className="text-muted underline decoration-line-strong underline-offset-2 hover:text-accent">
            {g.label}
          </Link>
        </Fragment>
      ))}
    </>
  );
}
