import { useCollapsed } from "@/components/collapse";

/**
 * "Cairn Lite": the simple mode (on by default). Lite shows 8 sidebar rows and calm item pages
 * with notes in the margin; Full shows every part of Cairn. Only the UI changes: data, files,
 * API and agent (MCP) tools are the same in both modes. Remembered per browser.
 */
export const LITE_KEY = "cairn-lite";

/** [lite, setLite]. Every component that uses it stays in sync. */
export function useLite(): [boolean, (v: boolean | ((old: boolean) => boolean)) => void] {
  return useCollapsed(LITE_KEY, true);
}
