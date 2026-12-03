# Skill: infographics (PNG)

Call create_infographic(infographic). A branded one-pager: header, 2-4 headline KPI tiles, one chart,
2-4 numbered takeaways, sources. Every number on it comes from the data.
- title: the headline message, short (under ~8 words if you can). subtitle: scope and period.
- kpis: the 2-4 numbers that tell the story, values copied from sources, status good / warn / bad when a
  target or standard applies, optional delta (copied).
- chart: the single chart that shows the story best (chart_id from the conversation, or a new bar / column /
  line chart over a source). Keep it simple: one measure, few categories.
- takeaways: 2-4 short sentences, each one insight or action, with citations.
- orientation: portrait (default; phones, documents) or landscape (slides, screens).
- image_id (optional): a generated illustration for the header; generate it first with generate_image
  (decorative only, no text or numbers in it).
