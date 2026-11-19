/**
 * Parts of the document view (module N): outline, margin comments, selection toolbar,
 * suggestions, presence, live editor. components/DocumentView.tsx is the entry point.
 */
export { findAnchor, anchorFromSelection, type Anchor } from "./anchors";
export { targetRef, useDocComments, useDocContext, type DocComment, type DocContext } from "./api";
export { CommentCard } from "./CommentCard";
// LiveEditor is not re-exported: it pulls in CodeMirror. DocumentView loads it with import().
export type { LiveEditorProps } from "./LiveEditor";
export { marginKey, useHasMargin } from "./marginRegistry";
export { applySuggestion, locateInSource, toggleTask } from "./markdownSource";
export { Outline, readOutline } from "./Outline";
export { EditingWarning, PresenceAvatars, usePresence } from "./Presence";
