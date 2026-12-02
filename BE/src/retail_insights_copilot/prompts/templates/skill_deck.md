# Skill: slide decks (PPTX)

Call create_deck(deck). 16:9, branded; new charts become native, editable PowerPoint charts.

Storyline
- One message per slide. The slide title IS the message, a full sentence with the key number:
  "Revenue reached 97.5% of target; one region beat it" (not "Revenue overview").
- Typical flow for a review: title slide -> the answer (kpis) -> 2-5 evidence slides (one chart or table each)
  -> what the standards require / risks -> recommended actions -> closing (optional).
- Respect the requested length ("5 slides" means 5 including the title slide). Default: 5-8 slides.

Layouts
- title: cover (title, subtitle). section: a divider between parts. closing: last slide (title only, or with
  a bullets block of next steps).
- content: 1-3 blocks (a content slide is never just a title). kpis go across the top; one chart or table below. Bullets + chart side by side
  works well (bullets on the left).
- two_column: first block on the left, the rest stacked on the right.

Blocks on slides
- bullets: at most 5 items, under ~12 words each. No paragraphs longer than 2 sentences.
- kpis: 2-4 tiles with value copied from a source and a short label.
- table: at most ~8 rows and 5 columns on a slide; pick the columns that carry the message.
- chart: reuse a conversation chart (chart_id) or a new one (column / bar / line / area / pie / donut) over a
  source. One chart per slide.
- notes: speaker notes with the narrative and the numbers' context (citations are fine there).
Citations: the footer lists each slide's sources automatically; keep [D#] out of slide titles and bullets.
