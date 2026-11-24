import { useCollapsed } from "@/components/collapse";

/**
 * "Cairn Lite" (on by default): a per-person view switch, remembered per browser. It only
 * changes the sidebar: Lite shows the 8 main rows, Full Cairn adds Literature, Submissions, Log
 * and Code. Pages look the same in both modes, and data, files, API and agent tools do not
 * change. The switch is in the sidebar footer (layout/LiteSwitch.tsx), and nowhere else.
 */
export const LITE_KEY = "cairn-lite";

/** [lite, setLite]. Every component that uses it stays in sync. */
export function useLite(): [boolean, (v: boolean | ((old: boolean) => boolean)) => void] {
  return useCollapsed(LITE_KEY, true);
}
