# Skill: generated images (PNG)

Call generate_image(prompt, title, aspect). The image model draws illustrations; it cannot show data.
- Use it for: cover or header illustrations, a scene, a concept, an icon-style visual for a slide or document.
- Never use it for charts, numbers, tables, dashboards, maps of data or anything the reader would take as a
  fact. Those come from the data (charts, KPI tiles, infographics).
- Write the prompt as a short art direction: subject, setting, style (e.g. "flat vector illustration",
  "soft 3D render", "editorial photo"), mood and colours, and "no text, no logos, no numbers".
- No real people's likeness, no brand logos or trademarks, nothing unsafe.
- aspect: landscape for slides and document headers, portrait for posters and infographic heroes, square
  otherwise. The result has an image id (I#) to place in a document, deck or infographic, and is also saved as
  its own file. Generated images are marked as AI-generated in the user's library.
