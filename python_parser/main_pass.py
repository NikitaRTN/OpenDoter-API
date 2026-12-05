"""Main pass: gem-dota parse reduced to what the match blob needs.

Runs in its own process (memory). Output: compact JSON consumed by blob.py.
"""
import bisect
import json
import sys

ASIS = [
    "ability_targets", "ability_uses", "camps_stacked", "creeps_stacked", "damage",
    "damage_inflictor", "damage_inflictor_received", "damage_taken", "damage_targets",
    "firstblood_claimed", "gold_reasons", "healing", "hero_hits", "kill_streaks", "killed",
    "killed_by", "lane_pos", "multi_kills", "obs", "sen", "obs_placed", "sen_placed",
    "observers_placed", "purchase", "rune_pickups", "teamfight_participation", "xp_reasons",
]


def _illusion(name, is_illusion):
    return ("illusion_" if is_illusion else "") + (name or "")


def _translate(name):
    if not name or name == "dota_unknown":
        return None
    return name[5:] if name.startswith("item_") else name


class TickClock:
    """Map replay ticks to game seconds using combat-log anchors."""

    def __init__(self, combat_log):
        pts = sorted({(e["tick"], e["game_time_s"]) for e in combat_log
                      if e.get("tick") is not None and e.get("game_time_s") is not None})
        self.ticks = [p[0] for p in pts]
        self.times = [p[1] for p in pts]

    def time(self, tick):
        if tick is None or not self.ticks:
            return None
        i = bisect.bisect_right(self.ticks, tick) - 1
        if i < 0:
            return round(self.times[0] - (self.ticks[0] - tick) / 30)
        return round(self.times[i] + (tick - self.ticks[i]) / 30)


def _cell(v):
    return round(v / 128, 1)


def wards(match, clock, hero_slot, slot_to_ps, end_tick=None):
    out = {}
    for n, w in enumerate(match.get("wards") or []):
        kind = "obs" if w.get("ward_type") == "observer" else "sen"
        slot = w.get("player_id")
        if slot is None:
            slot = hero_slot.get(w.get("placer"))
        if slot is None:
            continue
        x, y = _cell(w["x"]), _cell(w["y"])
        key = json.dumps([round(x), round(y)], separators=(",", ":"))
        ehandle = n + 1  # synthetic: pairs placement and removal (site uses it only to match them)
        base = {"slot": slot, "x": x, "y": y, "ehandle": ehandle, "key": key, "player_slot": slot_to_ps[slot]}
        logs = out.setdefault(slot, {"obs_log": [], "sen_log": [], "obs_left_log": [], "sen_left_log": []})
        logs[kind + "_log"].append({"time": clock.time(w.get("tick")), "type": kind + "_log", **base, "entityleft": False})
        left_tick = w.get("killed_tick") or w.get("expires_tick")
        # a ward still standing when the game ended has no removal event
        if left_tick is not None and (end_tick is None or left_tick <= end_tick):
            left = {"time": clock.time(left_tick), "type": kind + "_left_log", **base, "entityleft": True}
            if w.get("killed_tick") and w.get("left_attacker"):  # expiry has no attacker
                left["attackername"] = w["left_attacker"]
            logs[kind + "_left_log"].append(left)
    for logs in out.values():
        for v in logs.values():
            v.sort(key=lambda e: (e["time"] is None, e["time"]))
    return out


def teamfight_extras(fights, combat_log, hero_slot):
    """Port of teamfightParticipation.mjs + teamfightDetails.mjs on the raw combat log."""
    entries = []
    for e in combat_log:
        t, lt = e.get("game_time_s"), e.get("log_type")
        if t is None:
            continue
        if lt == "DAMAGE":
            entries.append({"time": t, "type": "damage", "slot": hero_slot.get(e.get("damage_source_name")),
                            "key": _illusion(e.get("target_name"), e.get("target_is_illusion")),
                            "targethero": e.get("target_is_hero"), "targetillusion": e.get("target_is_illusion"),
                            "value": e.get("value") or 0})
        elif lt == "DEATH":
            entries.append({"time": t, "type": "killed", "slot": hero_slot.get(e.get("damage_source_name")),
                            "key": _illusion(e.get("target_name"), e.get("target_is_illusion")),
                            "targethero": e.get("target_is_hero"), "targetillusion": e.get("target_is_illusion")})
        elif lt in ("ABILITY", "ITEM"):
            slot = hero_slot.get(e.get("attacker_name"))
            entries.append({"time": t, "type": "ability_uses" if lt == "ABILITY" else "item_uses", "slot": slot,
                            "key": _translate(e.get("inflictor_name")), "targetname": e.get("target_name"),
                            "targetillusion": e.get("target_is_illusion"), "attackerillusion": e.get("attacker_is_illusion")})
            if lt == "ABILITY" and e.get("target_is_hero") and not e.get("target_is_illusion"):
                entries.append({"time": t, "type": "ability_targets", "slot": slot,
                                "key": [_translate(e.get("inflictor_name")), _translate(e.get("target_name"))]})
        elif lt == "HEAL":
            entries.append({"time": t, "type": "healing", "slot": hero_slot.get(e.get("damage_source_name")),
                            "key": _illusion(e.get("target_name"), e.get("target_is_illusion")),
                            "targethero": e.get("target_is_hero"), "targetillusion": e.get("target_is_illusion"),
                            "value": e.get("value") or 0})
        elif lt == "BUYBACK":
            entries.append({"time": t, "type": "buyback_log", "slot": e.get("value")})

    def valid(s, fight):
        return isinstance(s, int) and 0 <= s < len(fight["players"])

    for fight in fights:
        players = fight["players"]
        enemies = lambda a, b: valid(a, fight) and valid(b, fight) and a // 5 != b // 5
        for p in players:
            p["participated"] = (p.get("deaths") or 0) > 0 or any(v > 0 for v in (p.get("killed") or {}).values())
            p["damage_taken"] = 0
            p["combat_healing"] = 0
        heals = []
        window = [e for e in entries if fight["start"] <= e["time"] <= fight["end"]]
        for e in window:
            target = hero_slot.get(e.get("key")) if isinstance(e.get("key"), str) else None
            if e["type"] == "damage" and e["targethero"] and not e["targetillusion"] and e["value"] > 0 and enemies(e["slot"], target):
                players[e["slot"]]["participated"] = players[target]["participated"] = True
                players[target]["damage_taken"] += e["value"]
            elif e["type"] == "killed" and e["targethero"] and not e["targetillusion"]:
                for s in (e["slot"], target):
                    if valid(s, fight):
                        players[s]["participated"] = True
            elif e["type"] == "ability_targets":
                victim = hero_slot.get("npc_dota_hero_" + e["key"][1][len("npc_dota_hero_"):]) if e["key"][1] else None
                if enemies(e["slot"], victim):
                    players[e["slot"]]["participated"] = players[victim]["participated"] = True
            elif (e["type"] == "healing" and e["targethero"] and not e["targetillusion"] and e["value"] > 0
                  and valid(e["slot"], fight) and valid(target, fight) and e["slot"] != target and e["slot"] // 5 == target // 5):
                heals.append((e["slot"], target, e["value"]))
        for _ in range(len(players)):
            changed = False
            for src, tgt, _v in heals:
                if players[tgt]["participated"] and not players[src]["participated"]:
                    players[src]["participated"] = True
                    changed = True
            if not changed:
                break
        for src, tgt, v in heals:
            if players[tgt]["participated"]:
                players[src]["combat_healing"] += v
        # details
        fight["actions"] = []
        fight["actions_version"] = 1
        fight["actions_time_precision"] = "second"
        for p in players:
            p["damage_sources"] = {}
            p["damage_targets"] = {}
        for seq, e in enumerate(window):
            target = hero_slot.get(e.get("key")) if isinstance(e.get("key"), str) else None
            if (e["type"] == "damage" and e["targethero"] and not e["targetillusion"] and e["value"] > 0
                    and valid(e["slot"], fight) and valid(target, fight) and e["slot"] // 5 != target // 5):
                ps, pa = players[target], players[e["slot"]]
                ps["damage_sources"][str(e["slot"])] = ps["damage_sources"].get(str(e["slot"]), 0) + e["value"]
                pa["damage_targets"][str(target)] = pa["damage_targets"].get(str(target), 0) + e["value"]
            slot, name, victim = e.get("slot"), e.get("key"), None
            if e["type"] in ("ability_uses", "item_uses"):
                if e.get("attackerillusion") or not isinstance(name, str) or not name:
                    continue
                kind = "ability" if e["type"] == "ability_uses" else "item"
                if not e.get("targetillusion") and isinstance(hero_slot.get(e.get("targetname")), int):
                    victim = hero_slot[e["targetname"]]
            elif e["type"] == "killed" and e["targethero"] and not e["targetillusion"]:
                kind, victim, name = "kill", target, None
            elif e["type"] == "buyback_log":
                kind, name = "buyback", None
            else:
                continue
            ok = (valid(slot, fight) and players[slot]["participated"]) or (
                kind == "kill" and valid(victim, fight) and players[victim]["participated"])
            if not ok:
                continue
            fight["actions"].append({"time": e["time"], "sequence": seq, "slot": slot if valid(slot, fight) else None,
                                     "kind": kind, "key": name, "target_slot": victim if valid(victim, fight) else None})
        fight["actions"].sort(key=lambda a: (a["time"], a["sequence"]))
    return fights


def build(dem_path):
    import gem
    data = json.loads(gem.to_json(gem.parse(dem_path)))
    players = sorted(data["players"], key=lambda p: p["player_id"])
    hero_slot = {p["hero_name"]: p["player_id"] for p in players}
    slot_to_ps = {p["player_id"]: (p["player_id"] if p["player_id"] < 5 else 128 + p["player_id"] - 5) for p in players}
    cl = data.get("combat_log") or []
    clock = TickClock(cl)
    ward_logs = wards(data, clock, hero_slot, slot_to_ps, data.get("post_game_tick") or data.get("game_end_tick"))
    out_players = []
    for p in players:
        s = p["player_id"]
        q = {f: p.get(f) for f in ASIS}
        q.update({
            "slot": s, "hero_name": p["hero_name"], "player_slot": slot_to_ps[s],
            "lh_t": p.get("lh_t_min") or [], "dn_t": p.get("dn_t_min") or [],
            "gold_t": p.get("gold_t_min") or [], "xp_t": p.get("xp_t_min") or [],
            "item_uses": {k[5:] if k.startswith("item_") else k: v for k, v in (p.get("item_uses") or {}).items()},
            # deaths that pop Aegis / reincarnate are not kills; tower/creep-finished kills are credited
            # as Valve does (can be one more than the combat-log "killed" counts)
            "kills_log": [{"time": e["game_time_s"], "key": e["target_name"]} for e in p.get("kills_log") or []
                          if e.get("target_is_hero") and not e.get("target_is_illusion")
                          and not e.get("will_reincarnate")],
            "runes_log": [{"time": e["game_time_s"], "key": str(e["rune_type"])} for e in p.get("runes_log") or []],
            "buyback_log": [{"time": e["game_time_s"], "slot": s, "type": "buyback_log", "player_slot": slot_to_ps[s]}
                            for e in p.get("buyback_log") or []],
            "purchase_log": [{"time": e["game_time_s"], "key": e["value_name"][5:]} for e in cl
                             if e.get("log_type") == "PURCHASE" and e.get("target_name") == p["hero_name"]
                             and (e.get("value_name") or "").startswith("item_")
                             and not e["value_name"].startswith("item_recipe_")],
        })
        q["times"] = [60 * i for i in range(len(q["lh_t"]))]
        runes = {}
        for e in q["runes_log"]:
            runes[e["key"]] = runes.get(e["key"], 0) + 1
        q["runes"] = runes
        mh = dict(p.get("max_hero_hit") or {"value": 0})
        if mh.get("value"):
            mh.setdefault("inflictor", None)
            mh.update({"slot": s, "player_slot": slot_to_ps[s]})
        q["max_hero_hit"] = mh
        q.update(ward_logs.get(s, {"obs_log": [], "sen_log": [], "obs_left_log": [], "sen_left_log": []}))
        out_players.append(q)
    fights = teamfight_extras(data.get("opendota_teamfights") or [], cl, hero_slot)
    clock_info = data.get("game_clock") or {}
    return {
        "match_id": data.get("match_id"),
        "duration": data.get("duration"),
        "players": out_players,
        "radiant_gold_adv": data.get("radiant_gold_adv") or [],
        "radiant_xp_adv": data.get("radiant_xp_adv") or [],
        "objectives": [{**o, "key": str(o["key"])} if o.get("key") is not None else o
                       for o in data.get("objectives") or []],
        "teamfights": fights,
        "pauses_raw": clock_info.get("pauses") or [],
        "gem_version": data.get("gem_version"),
        "clock": [list(x) for x in zip(clock.ticks, clock.times)][::5] + ([[clock.ticks[-1], clock.times[-1]]] if clock.ticks else []),
    }


if __name__ == "__main__":
    json.dump(build(sys.argv[1]), open(sys.argv[2], "w"), separators=(",", ":"))
