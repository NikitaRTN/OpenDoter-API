# Python parser (experimental, opt-in)

Goal: replace the Java parser (`src/main/java`) and the Node.js processors
(`processors/`) with Python. **The old pipeline is still the default production path
and is not changed or disabled.**

Opt in on the API server with `OPENDOTER_PARSER=python` (needs `pip install -r
python_parser/requirements.txt`). In that mode `parse_match` builds the match blob with
`python_parser.blob.build_blob`; on any error it falls back to Java + Node.js for that
match. Standalone: `python -m python_parser.blob replay.dem MATCH_ID out.json`.

Known gaps in python mode: "refresh teamfights" still needs `parsed.jsonl` from the
legacy parser; purchase `charges` (e.g. 2x mango) are not reported; draft timings and
cosmetics stay empty (as in the old output).

## Parts

- `gem.parse` from [gem-dota](https://github.com/whanyu1212/gem-dota) 0.15.0 (pure Python):
  combat log, per-minute series, wards, runes, purchases, teamfights, gold/XP advantage.
- `extract.py`: data gem does not expose, read from raw replay messages and entities:
  unit orders (actions), pings, chat wheel, damage-reduction counters, life state per
  second, randomed / predicted victory / first blood / towers / Roshans / stuns.
- `compare.py`: field-by-field comparison with the old Java + Node.js blob.

## Verified so far (2 replays: Turbo 9120709416, pro match 9119518629)

Identical to the old pipeline for all 10 players: per-minute LH/DN/gold/XP, wards placed,
stacks, teamfight participation, damage / damage taken / healing, kills by whom, ability
and item uses, gold/XP reasons, multi-kills, kill streaks, lane positions, hero kills log,
runes, buybacks, purchases, teamfights, gold/XP advantage, objectives, actions, pings, chat wheel,
randomed, predicted victory, first blood, towers, Roshans.

Checked against Valve's postgame summary embedded in the replay (pro match): kills, deaths,
assists, last hits, denies, net worth, hero/tower damage, healing, gold spent and level
match for all 10 players.

## Known differences

- Stuns: one player differs (old 11.4 s, new 12.13 s); Valve's `disable_duration` is 12,
  so the new value is the correct one (old parser stops sampling before game end).
- Purchases: built from the raw combat log (`compare.purchases_from_combat_log`), because
  gem's own purchase_log drops `ward_dispenser` entries; recipes are excluded as in the old
  processors. With this, purchases match the old pipeline for all 10 players on both replays.
- Damage reduction: 9/10 players identical on the pro match; one player differs
  (new value read at replay end, old one a second before). Not yet checked against Valve.
- Life state per second: off by one sample for some players. Not yet resolved.

## Not done yet

Pauses, draft timings, cosmetics, neutral item history and tokens, connection log,
teamfight action details, one-pass parsing, output in the old blob format, CI.

## Performance (sandbox, 2 vCPU)

Old: Java 4-5 s + Node.js 1 s. New: gem 30 s (22-min Turbo match, 264 MB), extra pass
20-37 s (174 MB). Running both passes in one process exceeded 1 GB on a 25-min match.
