"""Compare the Python parser output with the old Java + Node.js blob.

Usage:
    python -m gem replay.dem --format json --output gem.json
    python -m python_parser.extract replay.dem extra.json
    python python_parser/compare.py old_blob.json gem.json extra.json

Prints per-field agreement (players out of 10). Format-only differences are
converted before comparison; real differences are listed.
"""
import json
import sys


def _slot(pid):
    return pid if pid < 5 else 128 + pid - 5


def purchases_from_combat_log(gem_match, hero_name):
    """Purchases from the raw combat log, including item_ward_dispenser.

    gem's ready-made purchase_log drops ward_dispenser entries, but in the raw
    combat log they are sometimes the only record of a ward purchase.
    Recipes are excluded, as in the old Node.js processors (site compatibility).
    """
    return sorted(
        (e["game_time_s"], (e.get("value_name") or "").replace("item_", ""))
        for e in gem_match["combat_log"]
        if e.get("log_type") == "PURCHASE" and e.get("target_name") == hero_name
        and not (e.get("value_name") or "").startswith("item_recipe_")
    )


def main(old_path, gem_path, extra_path):
    old = json.load(open(old_path))
    gem = json.load(open(gem_path))
    extra = json.load(open(extra_path))
    gp = {_slot(p["player_id"]): p for p in gem["players"]}
    rows = []

    def cmp(name, fold, fnew):
        ok, diffs = 0, []
        for i, p in enumerate(old["players"]):
            q = gp[p["player_slot"]]
            try:
                a = fold(p)
            except Exception as exc:  # noqa: BLE001
                a = f"ERR {exc}"
            try:
                b = fnew(q, i)
            except Exception as exc:  # noqa: BLE001
                b = f"ERR {exc}"
            if a == b:
                ok += 1
            else:
                diffs.append((p["player_slot"], a, b))
        rows.append((name, ok, len(old["players"]), diffs[:2]))

    cmp("per-minute lh/dn/gold/xp", lambda p: (p["lh_t"], p["dn_t"], p["gold_t"], p["xp_t"]),
        lambda q, i: (q["lh_t_min"], q["dn_t_min"], q["gold_t_min"], q["xp_t_min"]))
    for f in ["obs_placed", "sen_placed", "camps_stacked", "creeps_stacked", "teamfight_participation",
              "damage", "damage_taken", "healing", "killed", "killed_by", "ability_uses", "gold_reasons",
              "xp_reasons", "multi_kills", "kill_streaks", "lane_pos"]:
        cmp(f, lambda p, f=f: p.get(f), lambda q, i, f=f: q.get(f))
    cmp("item_uses", lambda p: p["item_uses"], lambda q, i: {k.replace("item_", ""): v for k, v in q["item_uses"].items()})
    cmp("runes_log", lambda p: sorted((e["time"], str(e["key"])) for e in p["runes_log"]),
        lambda q, i: sorted((e["game_time_s"], str(e["rune_type"])) for e in q["runes_log"]))
    cmp("buyback_log", lambda p: sorted(e["time"] for e in p["buyback_log"]),
        lambda q, i: sorted(e["game_time_s"] for e in q["buyback_log"]))
    cmp("hero kills_log", lambda p: sorted((e["time"], e["key"]) for e in p["kills_log"]),
        lambda q, i: sorted((e["game_time_s"], e["target_name"]) for e in q["kills_log"]
                            if e["target_is_hero"] and not e["target_is_illusion"]))
    cmp("purchase_log", lambda p: sorted((e["time"], e["key"]) for e in p["purchase_log"]),
        lambda q, i: purchases_from_combat_log(gem, q["hero_name"]))
    cmp("actions", lambda p: p["actions"], lambda q, i: extra["actions"].get(str(i), {}))
    cmp("pings", lambda p: sum(p["pings"].values()), lambda q, i: extra["pings"].get(str(i), 0))
    cmp("life_state", lambda p: p["life_state"], lambda q, i: extra["life_state"].get(str(i), {}))
    for f in ["randomed", "pred_vict", "firstblood_claimed", "towers_killed", "roshans_killed"]:
        cmp(f, lambda p, f=f: p.get(f), lambda q, i, f=f: extra["end_state"][str(i)][f])
    cmp("stuns", lambda p: round(p["stuns"], 2), lambda q, i: round(extra["end_state"][str(i)]["stuns"], 2))

    for name, ok, n, diffs in rows:
        print(f"{name:26} {ok}/{n}" + (f"  e.g. {diffs}" if diffs else ""))
    tf_old = [(t["start"], t["end"], t["deaths"]) for t in old["teamfights"]]
    tf_new = [(t["start"], t["end"], t["deaths"]) for t in gem["opendota_teamfights"]]
    print("teamfights equal:", tf_old == tf_new)
    print("gold/xp advantage equal:", old["radiant_gold_adv"] == gem["radiant_gold_adv"],
          old["radiant_xp_adv"] == gem["radiant_xp_adv"])
    old_cw = sorted(c["key"] for c in old["chat"] if c.get("type") == "chatwheel")
    print("chat wheel equal:", old_cw == sorted(c[2] for c in extra["chatwheel"]))


if __name__ == "__main__":
    main(*sys.argv[1:4])
