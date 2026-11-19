import clsx from "clsx";
import { Monitor, Moon, Sun } from "lucide-react";
import { useTheme, type ThemeChoice } from "./theme";

export const NEXT_THEME: Record<ThemeChoice, ThemeChoice> = { light: "dark", dark: "system", system: "light" };
export const THEME_LABEL: Record<ThemeChoice, string> = { light: "Light theme", dark: "Dark theme", system: "System theme" };
export const THEME_ICON = { light: Sun, dark: Moon, system: Monitor } as const;
const next = NEXT_THEME;
const label = THEME_LABEL;

export function ThemeToggle({ className }: { className?: string }) {
  const [choice, setChoice] = useTheme();
  const Icon = choice === "light" ? Sun : choice === "dark" ? Moon : Monitor;
  return (
    <button
      type="button"
      onClick={() => setChoice(next[choice])}
      className={clsx("rounded-md p-2 text-muted hover:bg-subtle hover:text-fg", className)}
      title={`${label[choice]} (click to change)`}
      aria-label={label[choice]}
    >
      <Icon size={17} />
    </button>
  );
}
