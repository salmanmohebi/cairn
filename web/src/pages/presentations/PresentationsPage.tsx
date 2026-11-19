/**
 * Presentations list (SPEC-V2 P.2; Docs tab "Presentations" in the U.3 navigation).
 *
 * Final-round slot (lane L0). The working page is pages/status/PresentationsPage.tsx (routed today
 * at /p/:slug/presentations); this file re-exports it so the new routes can point here. Lanes that
 * improve the list may move the code here; keep NewDeckModal exported (StatusPage uses it).
 */
export { default, NewDeckModal } from "../status/PresentationsPage";
