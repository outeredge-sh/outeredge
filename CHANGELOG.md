# Changelog

All notable changes to this project are documented here.

## [1.1.5] — release day (date set at release) — Household cash, volume and delta, install command (OUTEREDGE-11, OUTEREDGE-15, OUTEREDGE-16)

- `query_fiscal` has a new operation, `household_cash`: federal cash benefits and refunds minus taxes on persons, by month, in USD millions. `SKILL.md`, `docs/tool-reference.md` and `docs/workflows.md` say how to read it: the 12-month sum, and a yearly change only where `sign_reliable` is true. The labels in the answer say what the figure includes and leaves out.
- New offline recipe `volume-delta` (Python, standard library only): total volume, volume at bid, volume at ask, delta, cumulative delta per bar and the volume-weighted price, over the last N bars or a time range. It names what it leaves out or flags: a forming or provisional bar, a missing field, a selection shorter than N, a roll and a continuous symbol. Intraday volume mixes bundled and unbundled trades, and the result says so.
- The install and update commands no longer set `DISABLE_TELEMETRY=1`. The skills CLI sends skills.sh an anonymous report of the install: the skill name, the skill files and the time. To send none, put `DISABLE_TELEMETRY=1` in front of the command.

## [1.1.4] — 2026-12-27 — Liquidity index and Public Finance notes (OUTEREDGE-12)

- `SKILL.md` and `docs/concepts.md` explain the five labels of the liquidity index in words. The tool returns the label with the reading.
- `docs/concepts.md` names what each pillar of the index measures today.
- Connection guide and README: the Public Finance notes say how the index treats a missing input, that its newest readings are provisional, and when each group of data counts as stale.

## [1.1.3] — 2026-12-27 — Clients that hide the tools, such as Pi (OUTEREDGE-4, OUTEREDGE-5)

- Some clients, for example Pi, do not list the Outeredge tools; the model must call them in a script. `SKILL.md` now explains how: find the full tool name, put the arguments in `request`, and return the result. It has one complete example. In our tests small models failed at these steps, saw empty output and said that Outeredge was not available.
- If no Outeredge tool can be reached, `SKILL.md` tells the agent to stop, to say so first and to say how to connect. It must not give prices or other figures, also not from sample data.
- `references/client-reads.md` has a short script for several reads at once in Pi. The longer helper there does not run in Pi, and the page now says so.
- The Pi guide names the command that loads the skill: `/skill:outeredge`.
- The skill no longer uses an internal service name for the news tools.
- The connection guide no longer shows internal ticket numbers.
- CI runs the new examples and finds internal names in the plugin and in the connection guide.

## [1.1.2] — 2026-12-26 — z-score and ADR examples, corrections (PROGRAM-215)

- Two new Python examples that run on your computer, on data already read through the connector. `zscore`: how far the latest daily close of any future or spread lies from its average, in standard deviations. It gives no value when a trade date is missing or a holiday date does not fit the market. `move-adr`: a move over 1, 5 or 20 trade dates divided by the average daily range.
- `SKILL.md` lists the bundled scripts and tells the agent to check them, and to run the one that fits, before it writes its own calculation.
- Correct what 1.1.1 said about SR3 and ZQ contracts in `query_candles`: they have no stored bars for now. While the market is open, only the bar that is still forming is served; while it is closed, the read is refused.
- Setup no longer reads missing bars as an expired contract. It looks at the contracts that are listed or active.
- A question about a named contract, such as "what is `ZNH27` doing?", starts with the right symbol for each tool.
- Describe the three studies of the SR3 curve in `query_studies`: PCA, Nelson-Siegel fit and convexity.
- Say that a `scope_id` in `query_options` carries a one-digit year, and that a missing `stir_matrix` spread is named as missing.
- README and docs start with the connection, the setup and a short tour. The examples use contracts such as `ZNH27`.
- Codex guide: the way with only the CLI also ends with a `/mcp` check.
- Client table: ChatGPT (private app), claude.ai, Claude Code, the Codex app, Codex CLI and VS Code with Copilot are now shown as verified. Their sign-in tests were on record.
- The release text starts with how to update.
- Connection guide: the volatility regime counts exchange trade dates since 2026-12-21, no longer UTC days.
- CI finds more forms of the old claim that contracts are not served.

## [1.1.1] — 2026-12-24 — Explicit futures contracts (PROGRAM-139)

- Correct the skill and the docs: explicit contracts such as `ESH27` and `SR3H27` are served, with raw traded prices. 1.1.0 said that only the front continuous series was served, and the setup refused contracts.
- Always prefer the explicit contract, for current prices and for its history. When you name only a market, the skill reads the active contract. `c1` stays for a long history across rolls, mainly in scripts, and for the tools that take no other form: for now its bars have no bid or ask volume, VWAP, POC, VAH or VAL. A table lists which tool takes which form.
- State the present limit of SR3 and ZQ contracts in `query_candles`: bars of the current trade date only.
- Setup saves explicit contracts, offers the listed SR3 contracts to users who follow short-term rates, and says when a saved contract has expired instead of rolling it silently.
- CI fails if the old claim returns.

## [1.1.0] — 2026-12-23 — Outeredge Workspace (PROGRAM-72)

- Answer the request first. Offer setup only after a useful result and only when the session can reach the user's own device. End each reply with at most one request.
- Optional device-local workspace: preferences, markets, presentation and notes saved by a bundled stdlib helper with revisions, a per-workspace lock and owner-only permissions. Nothing is stored on the server.
- Research method levels (focused, connected, exploratory) with an alternative explanation and a distinguishing check for material interpretations.
- Session follow-up templates and a pure monitor evaluator; offline recipes for ES/ZN correlation and SOFR-IORB spreads; an offline usage audit.
- Bounded client reads (one queue per question, flat news arguments, the time left to the original deadline) and selective research delegation to the client's own subagents only when the user and host permit it (PROGRAM-75, #155).
- A portable plugin ZIP (`skills/outeredge-plugin.zip`: `plugin.json`, `mcp.json` and `skills/`) for ChatGPT, built reproducibly with the skill ZIP and checked in CI.
- Client guides: Claude installs the plugin from the marketplace repository; ChatGPT installs the plugin ZIP; Antigravity CLI replaces Gemini CLI; Grok web uses Connect apps. The plugin is the preferred route and a bare connector is the fallback.
- Right after a scheduled release, check squawks for the figure while the calendar has no actual yet. Quote it as provisional with its time and confirm it against the calendar.

## [1.0.1] — not released on its own, part of 1.1.0

- Read independent market and research queries in parallel within the client's limits. Refine only the branches that need more evidence.
- Compare SOFR and IORB from separate sources on aligned observation dates. Use economic state snapshots only on profiles that serve them.

## [1.0.0] — not released, starting point of this plugin

PROGRAM-69 reset the earlier 3.0.x drafts to this version. The first GitHub Release with these changes is 1.1.0. The older tag `v1.0.0` is a different plugin line.

- Introduce the `outeredge` marketplace, plugin, MCP server, and shared workflow skill for Claude Code and Codex.
- OAuth sign-in is the default in every client (PROGRAM-55). The Claude Code plugin carries its OAuth block (registered client, local callback 8766, scopes `openid offline_access`), so it signs in without an API key or `OUTEREDGE_MCP_TOKEN`.
- The connection guide, README, troubleshooting and MCP examples lead with OAuth sign-in for Claude, Claude Code, Codex, Hermes and other clients. A scoped API key is documented only as a fallback for clients that cannot sign in with OAuth.
- One source for every harness (PROGRAM-56): `plugins/outeredge/plugin.json` feeds every manifest and the install table, generated by `scripts/build-packages.py` and checked in CI, with a generic route through `npx skills add` for other agents.
- CI requires the Claude plugin's OAuth block, forbids auth headers in both packaged configs, and requires a higher plugin version whenever `plugins/outeredge/` changes.
- Package the workflow skill as a reproducible ZIP for the operator-cut GitHub Release.

Earlier history, including the older release tagged `v2.0.0`, is in the [commit log](https://github.com/outeredge-sh/outeredge/commits/main).
