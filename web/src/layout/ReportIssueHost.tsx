/** Shows the "Report an issue" form when some page calls openReportIssue() (see layout/reportIssue.ts). */
import { Suspense, lazy, useEffect, useState } from "react";
import { useCanWrite } from "@/api/core";
import { REPORT_ISSUE_EVENT, type ReportIssueDefaults } from "./reportIssue";

const IssueFormModal = lazy(() => import("@/pages/data/IssueForm").then((m) => ({ default: m.IssueFormModal })));

export function ReportIssueHost({ slug }: { slug: string }) {
  const canWrite = useCanWrite(slug);
  const [defaults, setDefaults] = useState<ReportIssueDefaults | null>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const onOpen = (e: Event) => {
      setDefaults((e as CustomEvent<ReportIssueDefaults>).detail ?? {});
      setOpen(true);
    };
    window.addEventListener(REPORT_ISSUE_EVENT, onOpen);
    return () => window.removeEventListener(REPORT_ISSUE_EVENT, onOpen);
  }, []);
  if (!canWrite || defaults === null) return null;
  return (
    <Suspense fallback={null}>
      <IssueFormModal projectSlug={slug} open={open} onClose={() => setOpen(false)} affects={defaults.affects ?? []} />
    </Suspense>
  );
}
