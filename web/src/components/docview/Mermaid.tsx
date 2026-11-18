/**
 * A Mermaid diagram (```mermaid code block). Mermaid is loaded only when a page has a diagram.
 * securityLevel "strict": no HTML labels, no click handlers; the SVG is sanitized by Mermaid.
 */
import { useEffect, useId, useState } from "react";

let ready: Promise<typeof import("mermaid").default> | null = null;
let lastTheme = "";

function load(dark: boolean) {
  const theme = dark ? "dark" : "neutral";
  if (!ready) ready = import("mermaid").then((m) => m.default);
  return ready.then((mermaid) => {
    if (theme !== lastTheme) {
      mermaid.initialize({ startOnLoad: false, securityLevel: "strict", theme, fontFamily: "inherit" });
      lastTheme = theme;
    }
    return mermaid;
  });
}

export default function Mermaid({ code }: { code: string }) {
  const id = "mmd" + useId().replace(/[^a-zA-Z0-9]/g, "");
  const [svg, setSvg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [dark, setDark] = useState(() => document.documentElement.classList.contains("dark"));

  useEffect(() => {
    const el = document.documentElement;
    const obs = new MutationObserver(() => setDark(el.classList.contains("dark")));
    obs.observe(el, { attributes: true, attributeFilter: ["class"] });
    return () => obs.disconnect();
  }, []);

  useEffect(() => {
    let alive = true;
    load(dark)
      .then((mermaid) => mermaid.render(`${id}-${dark ? "d" : "l"}`, code))
      .then((res) => {
        if (alive) {
          setSvg(res.svg);
          setError(null);
        }
      })
      .catch((err: unknown) => {
        if (alive) setError(err instanceof Error ? err.message.split("\n")[0] : "This diagram has an error.");
      });
    return () => {
      alive = false;
    };
  }, [code, dark, id]);

  if (error) {
    return (
      <div className="not-prose rounded-md border border-danger/30 bg-danger-soft/40 p-3 text-xs">
        <p className="mb-1 font-medium text-danger">The diagram could not be drawn: {error}</p>
        <pre className="overflow-x-auto whitespace-pre-wrap text-fg">{code}</pre>
      </div>
    );
  }
  if (!svg) return <pre className="text-xs text-muted">Drawing diagram…</pre>;
  // The SVG comes from Mermaid with securityLevel "strict" (sanitized with DOMPurify).
  return <div className="cairn-mermaid not-prose my-4 flex justify-center overflow-x-auto" role="img" aria-label="Diagram" dangerouslySetInnerHTML={{ __html: svg }} />;
}
