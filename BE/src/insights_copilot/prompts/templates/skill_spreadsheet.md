# Skill: spreadsheets (XLSX, CSV)

Call export_data(source_ids, format, title).
- xlsx (default): one formatted sheet per source (typed numbers, filters, frozen header), a simple chart next
  to small results, and an About sheet listing each sheet's source and origin. Use it for "Excel",
  "spreadsheet", "download the data", or several sources at once.
- csv: one file per source, for loading into other tools.
- Export the sources the user means: the result they asked about ("that table"), or every data source of the
  conversation when they ask for "all the data". Text passages (S#, U#) can't be exported as data.
- title: what the workbook holds, e.g. "Q3 KPI scorecard". Results that were truncated are marked in the About
  sheet; say so in your reply when it applies.
