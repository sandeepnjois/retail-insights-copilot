# Frontend

React 19 + TypeScript + Vite in `FE/`. The dev server proxies `/api` (including the voice WebSocket) to the
API on `:8010`.

```bash
cd FE
npm run dev      # http://localhost:5173
npm run build    # type-check (tsc) + production build into FE/dist
npm run lint     # oxlint
```

## How it is organised

- **`App.tsx`** decides between the public home page, sign-in, the chat and the admin screen.
- **`api.ts`** is the one place that talks to the backend, including the SSE stream of a chat turn.
  **`types.ts`** has the shapes of everything the API returns.
- **`components/ChatView.tsx`** owns a conversation: it sends a question, consumes the SSE events and renders
  `MessageItem`s. Citations (`CiteChip`, `Sources`), data cards (`Chart`, `DataTable`), diagnoses (`Diagnosis`,
  lazy `DriverTreeCanvas`) and generated files (`Outputs`) hang off a message. While an answer is written, the
  `Composer` queues new questions (sent when it is done) and offers to steer the running answer with one; a
  cited knowledge document opens in the side viewer (`DocViewer`, opened through the `docViewer.ts` context from
  `Sources` and from references in the answer text, which show the document's title instead of its id).
- **Keyboard:** `keys.ts` holds the app-wide shortcuts (new chat: Cmd+Shift+O on a Mac, Ctrl+Shift+O elsewhere);
  a new chat puts the cursor in the composer.
- **`components/admin/`** is the governance screen: usage, traces, users, verified queries, models, driver trees.
- **Presentation belongs to the app.** The model chooses *what* to chart; `chartTheme.ts` and `chartLayout.ts`
  decide colours, sizing, labels and legends, so every chart looks the same whatever the model wrote.
- **Settings** (`settings.ts`, `components/SettingsPanel.tsx`) apply theme, density, font and size as `data-*`
  attributes on `<html>`.

CSS prefixes are owned by one component each (for example `dt-` for `DataTable`, `dtree-` for the driver-tree
diagram), so styles never collide.

## Source map

Generated from the header comment at the top of each file. A file without one shows "No header comment yet":
add a short block comment that says what the file is for and anything non-obvious about how it works (see
{doc}`../contributing/documentation`).

```{frontend-map}
```
