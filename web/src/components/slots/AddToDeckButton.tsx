import type { EntitySlotProps } from "./types";

/**
 * Slot (module P, final round): "Add to presentation" on results, runs, datasets, decisions,
 * figures and story chapters. Appends a slide about the item to a chosen deck.
 *
 * Lane L0 created this empty slot; it renders nothing. Note: the v2 PresentationButton
 * (./PresentationButton.tsx) already does this and is shown in EntityPageShell today. Whoever
 * wires this slot should build on PresentationButton (or replace it), so the page never shows two
 * "Add to presentation" buttons.
 */
export function AddToDeckButton(_props: EntitySlotProps) {
  return null;
}
