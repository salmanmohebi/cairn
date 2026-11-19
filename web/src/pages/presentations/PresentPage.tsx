/**
 * Present mode as its own page (SPEC-V2 P.2): full screen slides with arrow keys / space, a slide
 * counter, and the presenter view with speaker notes in a second window.
 *
 * Final-round slot (lane L0): empty for now. Today Present mode is an overlay inside DeckPage
 * (PresentMode in pages/status/deck.tsx); a lane may build the standalone page here (e.g. for
 * /p/:slug/presentations/:name/present and the presenter window). Not routed yet (lane L6 wires
 * routes).
 */
export default function PresentPage() {
  return null;
}
