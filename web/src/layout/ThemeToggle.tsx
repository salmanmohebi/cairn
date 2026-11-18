import { Monitor, Moon, Sun } from "lucide-react";
import { useTheme, type ThemeChoice } from "./theme";

const next: Record<ThemeChoice, ThemeChoice> = { light: "dark", dark: "system", system: "light" };
const label: Record<ThemeChoice, string> = { light: "Light theme", dark: "Dark theme", system: "System theme" };

export function ThemeToggle() {
  const [choice, setChoice] = useTheme();
  const Icon = choice === "light" ? Sun : choice === "dark" ? Moon : Monitor;
  return (
    <button
      type="button"
      onClick={() => setChoice(next[choice])}
      className="rounded-md p-2 text-muted hover:bg-subtle hover:text-fg"
      title={`${label[choice]} (click to change)`}
      aria-label={label[choice]}
    >
      <Icon size={17} />
    </button>
  );
}
