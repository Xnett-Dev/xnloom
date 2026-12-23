---
name: data-analysis
description: "Analyse tables and measurements: check the data, answer the question with the right method, and show it honestly."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.1"
  author: Xnett
  category: Data Analysis
  permissions: "read, edit, run"
  triggers: ["data analysis", "csv", "spreadsheet", "dataset", "statistics", "pandas", "sql query", "chart"]
---
# Data analysis

1. Write down the question and the decision it is for. Then which number would answer it.
2. Look at the data before you count: rows, columns, types, units, time span, missing values, duplicates, impossible values. Never change the original file.
3. Clean in a script that can run again, and say how many rows were removed or changed and why.
4. Start simple: counts, median and spread, per group and over time. Check that groups add up to the total, and that a join did not multiply rows.
5. Compare fairly: the same period and population, rates rather than totals when sizes differ. With few observations, say how uncertain it is.

Two things that move together need not cause each other: name other explanations. Do not search through many splits and report only the one that stands out.
Charts: a line for time, bars from zero for amounts, points for relations; axis names with units, and a title that says the finding.

Answer in the first sentence, with the number, the period and the number of rows. Then how it was done and what could make it wrong.
