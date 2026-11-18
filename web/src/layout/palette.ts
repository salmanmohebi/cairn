/** Open the Cmd-K palette from anywhere (the CommandPalette component listens for this event). */
export const OPEN_PALETTE_EVENT = "cairn:open-palette";

export function openCommandPalette(): void {
  window.dispatchEvent(new CustomEvent(OPEN_PALETTE_EVENT));
}
