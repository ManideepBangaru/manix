/**
 * Going back to the empty chat screen.
 *
 * A brand-new thread gets its URL from `window.history.replaceState` in
 * `Chat.onThreadId`, which moves the address bar without telling the Next
 * router — the rendered tree is still `app/chat/page.tsx`. So every
 * `<Link href="/chat">` in the shell resolves to the segment already mounted
 * and does nothing at all, which is why "New" and the logo were dead while a
 * fresh thread was open.
 *
 * `Chat` listens for this event and resets itself. Dispatch it *alongside* the
 * navigation rather than instead of it: from `/agents` or a real
 * `/chat/[threadId]` route the navigation is genuine and does the work, and the
 * event is a harmless no-op because `Chat` is not mounted (or bails on its own
 * `threadId` guard).
 */
export const NEW_CHAT_EVENT = "harness:new-chat";

/** Use as the `onClick` of anything that navigates to `/chat`. */
export function announceNewChat(): void {
  window.dispatchEvent(new CustomEvent(NEW_CHAT_EVENT));
}
