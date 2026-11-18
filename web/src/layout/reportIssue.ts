/**
 * Open the "Report an issue" form from anywhere in a project (the project layout listens for this
 * event and shows the form). Pass `affects` to pre-fill what the issue affects, e.g. the run whose
 * page you are on.
 */
import type { EntityType } from "@/api/core";

export const REPORT_ISSUE_EVENT = "cairn:report-issue";

export type ReportIssueTarget = { type: EntityType; id: string; title: string };
export type ReportIssueDefaults = { affects?: ReportIssueTarget[] };

export function openReportIssue(defaults: ReportIssueDefaults = {}): void {
  window.dispatchEvent(new CustomEvent<ReportIssueDefaults>(REPORT_ISSUE_EVENT, { detail: defaults }));
}
