import { useEffect, useState } from "react";

export type ThemeChoice = "light" | "dark" | "system";
const KEY = "cairn-theme";

function read(): ThemeChoice {
  try {
    const v = localStorage.getItem(KEY);
    return v === "light" || v === "dark" ? v : "system";
  } catch {
    return "system";
  }
}

function apply(choice: ThemeChoice) {
  const dark = choice === "dark" || (choice === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
}

const EVENT = "cairn-theme";

/** [choice, setChoice]. The choice is kept in localStorage (if allowed) and applied to <html>.
 * Every component that uses it stays in sync (the top bar button and the account menu item). */
export function useTheme(): [ThemeChoice, (c: ThemeChoice) => void] {
  const [choice, setLocal] = useState<ThemeChoice>(read);
  useEffect(() => {
    const on = (e: Event) => setLocal((e as CustomEvent<ThemeChoice>).detail);
    window.addEventListener(EVENT, on);
    return () => window.removeEventListener(EVENT, on);
  }, []);
  const setChoice = (c: ThemeChoice) => {
    setLocal(c);
    window.dispatchEvent(new CustomEvent(EVENT, { detail: c }));
  };
  useEffect(() => {
    apply(choice);
    try {
      localStorage.setItem(KEY, choice);
    } catch {
      /* storage may be blocked */
    }
    if (choice !== "system") return;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const on = () => apply("system");
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, [choice]);
  return [choice, setChoice];
}
