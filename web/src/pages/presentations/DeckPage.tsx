/**
 * One presentation (SPEC-V2 P.2): presentations/<name>.md, a Marp Markdown deck.
 *
 * Final-round slot (lane L0). The working page is pages/status/DeckPage.tsx (routed today at
 * /p/:slug/presentations/:name, with Present mode from pages/status/deck.tsx); this file
 * re-exports it so the new routes can point here.
 */
export { default } from "../status/DeckPage";
