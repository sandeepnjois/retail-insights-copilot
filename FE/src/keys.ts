// Keyboard shortcuts that work anywhere in the chat screen, with the label each button's tooltip shows.
// New chat is Cmd+Shift+O on a Mac and Ctrl+Shift+O elsewhere (the shortcut other chat assistants use).

const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent)

/** "⌘⇧O" on a Mac, "Ctrl+Shift+O" elsewhere. */
export const NEW_CHAT_KEYS = isMac ? '⌘⇧O' : 'Ctrl+Shift+O'

/** The new-chat shortcut: Cmd (Mac) or Ctrl (others) + Shift + O. */
export function isNewChatKey(e: KeyboardEvent): boolean {
  return (isMac ? e.metaKey : e.ctrlKey) && e.shiftKey && !e.altKey && e.code === 'KeyO'
}
