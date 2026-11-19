/**
 * "Skip to content": the first thing a keyboard user reaches on every page (PLAN A13). It is
 * hidden until it gets focus and jumps to the element with id="main".
 */
export const MAIN_ID = "main";

export function SkipLink() {
  return (
    <a
      href={`#${MAIN_ID}`}
      onClick={(e) => {
        // move focus too (a hash link alone only scrolls in some browsers)
        const el = document.getElementById(MAIN_ID);
        if (!el) return;
        e.preventDefault();
        el.focus();
        el.scrollIntoView({ block: "start" });
      }}
      className="sr-only rounded-md bg-accent px-3 py-2 text-sm font-medium text-accent-fg shadow-md focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-[60]"
    >
      Skip to content
    </a>
  );
}
