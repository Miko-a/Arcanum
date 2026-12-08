# Prydwen DOM regression fixtures

These compact Build-only HTML fixtures were derived from the 10 Prydwen HTML page snapshots supplied with the v0.2.4 audit on 29 November 2026. Each fixture retains the character page title, Last updated label, and the Build DOM cards used by the parser (weapon intro, weapon ranking, artifact ranking, and Main Stats). They intentionally omit unrelated page sections, scripts, statistics, teams, and synergy content.

`item_catalog.json` is the Genshin DB catalog snapshot supplied alongside the same audit. Tests use this snapshot so regression outcomes do not depend on a live API request.

The fixtures are intended for local regression testing of the extraction structure, not for public redistribution or for semantic approval of build recommendations.
