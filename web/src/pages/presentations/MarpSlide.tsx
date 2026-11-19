/**
 * One Marp slide in a Shadow DOM (SPEC-V2 P.2): the slide CSS cannot change the app, and the app
 * CSS cannot change the slide. The slide scales to the width of its box (SVG viewBox).
 */
import clsx from "clsx";
import { useEffect, useLayoutEffect, useRef } from "react";
import { HOST_CSS, marpBrowser, sharedSheet } from "./marp";

type Controller = { update: () => Controller; cleanup: () => void };

export function MarpSlide({
  css,
  html,
  dark,
  className,
  label,
  onOverflow,
}: {
  css: string;
  html: string;
  /** follow the app's dark theme (Cairn theme only) */
  dark?: boolean;
  className?: string;
  /** accessible name, e.g. "Slide 3" */
  label?: string;
  /** called with true when the text is taller than the slide */
  onOverflow?: (overflow: boolean) => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const ctl = useRef<Controller | null>(null);
  const overflowRef = useRef(onOverflow);
  overflowRef.current = onOverflow;

  useLayoutEffect(() => {
    const el = host.current;
    if (!el) return;
    const root = el.shadowRoot ?? el.attachShadow({ mode: "open" });
    const sheet = sharedSheet(css);
    const hostSheet = sharedSheet(HOST_CSS);
    if (sheet && hostSheet && "adoptedStyleSheets" in root) {
      root.adoptedStyleSheets = [sheet, hostSheet];
      root.innerHTML = `<div class="marpit">${html}</div>`;
    } else {
      root.innerHTML = `<style>${css}\n${HOST_CSS}</style><div class="marpit">${html}</div>`;
    }
    const browser = marpBrowser();
    if (browser) {
      try {
        ctl.current = ctl.current ? ctl.current.update() : (browser(root) as unknown as Controller);
      } catch {
        /* the helper only adds auto-scaling; the slide still shows */
      }
    }
    if (overflowRef.current) {
      const id = window.requestAnimationFrame(() => {
        // A slide with a split background ("![bg right]") has several <section> layers: the
        // first ones hold the image, the text is in the "content" layer. Check every layer.
        const secs = [...root.querySelectorAll("section")];
        if (secs.length) overflowRef.current?.(secs.some((sec) => sec.scrollHeight > sec.clientHeight + 4));
      });
      return () => window.cancelAnimationFrame(id);
    }
  }, [css, html]);

  useEffect(
    () => () => {
      try {
        ctl.current?.cleanup();
      } catch {
        /* ignore */
      }
      ctl.current = null;
    },
    [],
  );

  return <div ref={host} role="group" aria-roledescription="slide" aria-label={label} data-dark={dark ? "" : undefined} className={clsx("marp-slide block w-full", className)} />;
}
