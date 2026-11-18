/**
 * Open the "Log a step" form from anywhere in a project (the project layout listens for this
 * event and shows the form). Pass defaults to pre-fill it, e.g. the dataset a step used.
 */
import type { Stage } from "@/api/core";
import type { RefInput } from "@/api/log";

export const LOG_STEP_EVENT = "cairn:log-step";

export type LogStepRef = RefInput & { title?: string };
export type LogStepDefaults = { stage?: Stage; run_id?: string; inputs?: LogStepRef[]; outputs?: LogStepRef[] };

export function openLogStep(defaults: LogStepDefaults = {}): void {
  window.dispatchEvent(new CustomEvent<LogStepDefaults>(LOG_STEP_EVENT, { detail: defaults }));
}
