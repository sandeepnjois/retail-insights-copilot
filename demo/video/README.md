# Demo video

A narrated walkthrough of the copilot (about 9 minutes) recorded from the running app, so it can be re-made
whenever the app changes. The browser is driven by a script; nothing is mocked: every answer is live.

| File | What it does |
|---|---|
| `narration.json` | The voice-over, one line per scene (edit the words here) |
| `tts.py` | Turns narration lines and the spoken questions into audio through the LLM gateway's speech endpoint |
| `record.mjs` | The storyboard: signs in, asks the questions, uses voice, switches roles, opens admin; records each segment |
| `stage.mjs` | Recording engine: screencast frames, visible cursor, smooth moves and scrolls, narration timing, audio capture |
| `assemble.mjs` | Builds `out/demo.mp4`: speeds up waits (with a "Sped up" badge), joins segments, mixes all audio |
| `cards.html` | Title, architecture and closing cards |
| `pdf-viewer.mjs` | Opens the downloaded PDF report on screen (pdf.js renders the real file in a document window) |
| `make-doc.mjs` | Renders the fictional store visit notes (`eval/fixtures`) as the PDF uploaded in the demo |
| `explore.mjs`, `explore-admin.mjs`, `rehearse.mjs`, `rehearse-dm.mjs`, `rehearse-upload.mjs`, `voice-test.mjs` | Helpers used while planning: screenshots, trial questions, fake-microphone check |

## Run it

Needs the app running (`make up`), ffmpeg, Node 20+, and a filled-in `.env.demo` (copy `.env.demo.example`: a
fictional demo account with about 50 daily credits, and the admin account).

```bash
cd demo/video
npm install && npx playwright install chromium
npm run tts            # narration, spoken questions and the upload PDF (only changed lines are regenerated)
npm run record         # all segments, about 9 minutes; or: node record.mjs appA admin
npm run assemble       # -> out/demo.mp4  (or: node assemble.mjs demo-v2.mp4)
```

Recording first clears the demo account's chats and generated files and flushes the answer cache, so answers
stream live. It also retires a verified query approved in an earlier take of the table question, so the thumbs up
is reviewed afresh. Segments: `intro`, `appA` (store manager: sign-in incl. Google, questions, why, what-if, the
policy document viewer, read-aloud following the highlighted words, data access, dictation, table filter/download/copy, thumbs up), `appB` (live
voice, district manager, a PDF report downloaded and opened, an uploaded document, settings incl. the model list), `admin` (usage down to agents
and tools, a trace, approving the thumbs-up query, the net sales driver tree, a what-if model and how to register
one), `arch`, `close`. Run `admin` after `appA`: it approves the query that appA's thumbs up queued. Re-record one
segment and run `assemble` again; the others keep their last take.

## How the voice scenes work

There is no microphone in a scripted browser, so Chrome's fake audio device plays a spoken question generated
with the same speech service (`out/mic/`). Page audio isn't part of a screen recording, so the recorder captures
what the app plays (read-aloud clips, live voice audio from the WebSocket) with timestamps, and the assembler
mixes it back in at the right moments, after the time warp of the sped-up waits.

## Notes

- Answers are live, so wording changes between takes. Narration names only figures that come from the data or
  the models (plan %, the driver-tree root cause, the what-if estimate), which stay the same.
- Admin tables list people: rows for anyone other than the seeded demo users and the demo account are blurred in
  the recording, and the Users tab is skipped.
- Side effects in the app: the demo account's chats and files, one approved verified query for the table question,
  and a read (not a registration) of the reference host's sales-forecast endpoint. Persona boxes on the model are
  ticked and unticked without saving.
- The district manager's ranking question runs on GPT-6 Luna (`DM_MODEL` in `record.mjs`, set through the
  settings API and shown under the answer); it draws that chart best. The setting is cleared after the report.
- The model list in Settings is a native drop-down, which screen recordings don't draw; it is shown expanded as a
  list for the scene and restored afterwards.
- Everything generated (`out/`, `shots/`) and `.env.demo` stay out of git.
