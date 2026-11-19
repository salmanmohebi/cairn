/**
 * Reduced motion (PLAN A13). True when the person asked their system for less motion. Use it for
 * motion made in JavaScript, which the CSS block in index.css cannot stop:
 *
 *   window.scrollTo({ top, behavior: scrollBehavior() });
 *   flow.setCenter(x, y, { zoom, duration: prefersReducedMotion() ? 0 : 400 });
 *   <ReactFlow edges={edges.map((e) => ({ ...e, animated: e.animated && !prefersReducedMotion() }))} />
 */
export function prefersReducedMotion(): boolean {
  try {
    return typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  } catch {
    return false;
  }
}

/** "smooth", or "auto" when the person prefers reduced motion. */
export function scrollBehavior(): ScrollBehavior {
  return prefersReducedMotion() ? "auto" : "smooth";
}
