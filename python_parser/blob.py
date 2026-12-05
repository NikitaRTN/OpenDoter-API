"""Build the OpenDoter match blob from a .dem replay in Python (no Java, no Node.js).

Two passes run in separate processes to keep peak memory low:
  - main_pass.py: gem-dota parse (combat log, per-minute series, wards, teamfights...)
  - extract.py:   raw replay messages/entities gem does not expose (actions, pings,
                  chat, damage-reduction counters, life state, neutral items...)

The output keeps the shape the API and PHP site already read (schema version 22).
"""
import json
import os
import subprocess
import sys
import tempfile

SCHEMA_VERSION = 22
STEAM_ID64_BASE = 76561197960265728


def _run(module, dem_path, out_path, timeout):
    cmd = [sys.executable, "-m", f"python_parser.{module}", str(dem_path), str(out_path)]
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    res = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=timeout)
    if res.returncode:
        raise RuntimeError(f"{module} failed: {res.stderr[-2000:]}")
    with open(out_path, encoding="utf-8") as f:
        return json.load(f)


def _neutral_name(key):
    out = []
    for ch in key:
        out.append("_" + ch.lower() if ch.isupper() else ch)
    name = "".join(out).lower().replace("__", "_").lstrip("_")
    return "enhancement_timeless" if name == "enhancement_timelss" else name


def _ints(v):
    """Write whole floats as integers, like the old Node.js output (JSON.stringify)."""
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, dict):
        return {k: _ints(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_ints(x) for x in v]
    return v


def _clock(main):
    import bisect
    pts = main.get("clock") or []
    ticks = [p[0] for p in pts]
    times = [p[1] for p in pts]

    def to_time(tick):
        if tick is None or not ticks:
            return None
        i = bisect.bisect_right(ticks, tick) - 1
        if i < 0:
            return round(times[0] - (ticks[0] - tick) / 30)
        return round(times[i] + (tick - ticks[i]) / 30)
    return to_time


def combine(main, extra, match_id):
    to_time = _clock(main)
    for key in ("chat", "connection_log", "neutral_items", "neutral_tokens"):
        for e in extra.get(key) or []:
            if "tick" in e:
                e["time"] = to_time(e.pop("tick"))
    players = main["players"]
    slot_to_ps = {p["slot"]: p["player_slot"] for p in players}
    steam_to_ps = {}
    end_state = extra.get("end_state") or {}
    end_time = main.get("duration") or extra.get("end_time")
    out_players = []
    for p in players:
        s = p["slot"]
        es = end_state.get(str(s)) or {}
        q = {k: v for k, v in p.items() if k not in ("slot", "hero_name")}
        q["actions"] = (extra.get("actions") or {}).get(str(s), {})
        n_pings = (extra.get("pings") or {}).get(str(s), 0)
        q["pings"] = {"0": n_pings} if n_pings else {}
        q["life_state"] = (extra.get("life_state") or {}).get(str(s), {})
        for f in ("randomed", "pred_vict", "towers_killed", "roshans_killed", "stuns"):
            if es.get(f) is not None:
                q[f] = es[f]
        if es.get("steamid"):
            steam_to_ps[int(es["steamid"])] = p["player_slot"]
        pre, post = es.get("damage_pre"), es.get("damage_post")
        if pre and post and all(isinstance(v, (int, float)) and v >= 0 for v in pre + post):
            pre_sum = sum(int(v) for v in pre)
            post_sum = sum(int(v) for v in post)
            q.update({
                "damage_received_pre_reduction_by_type": pre,
                "damage_received_post_reduction_by_type": post,
                "damage_received_pre_reduction": pre_sum,
                "damage_received_post_reduction": post_sum,
                "damage_prevented": pre_sum - post_sum,
                "damage_reduction_pct": 100 * (1 - post_sum / pre_sum) if pre_sum > 0 else None,
                "damage_reduction_source": "replay_team_damage_counters",
                "damage_reduction_time": end_time,
            })
        q["connection_log"] = [{"time": e["time"], "type": "connection_log", "slot": s, "event": e["event"],
                                "player_slot": slot_to_ps[s]}
                               for e in extra.get("connection_log") or [] if e.get("slot") == s]
        q["neutral_tokens_log"] = [{"time": e["time"], "key": e["key"]}
                                   for e in extra.get("neutral_tokens") or [] if e.get("slot") == s]
        history = []
        for e in extra.get("neutral_items") or []:
            if e.get("slot") != s:
                continue
            name = _neutral_name(e["key"])
            row = next((h for h in history if h["time"] == e["time"]), None)
            if row is None:
                row = {"time": e["time"], "item_neutral": None, "item_neutral_enhancement": None}
                history.append(row)
            if e.get("active"):
                row["item_neutral"] = name
            if e.get("passive"):
                row["item_neutral_enhancement"] = name
        q["neutral_item_history"] = history
        out_players.append(q)

    chat = [{**c, "player_slot": slot_to_ps.get(c["slot"])} for c in extra.get("chat") or []]
    cosmetics = {}
    for account_id, item_def in extra.get("wearables") or []:
        ps = steam_to_ps.get(STEAM_ID64_BASE + int(account_id))
        if ps is not None:
            cosmetics[str(item_def)] = ps
    pauses = [{"time": p.get("start_game_time_s", p.get("time")), "duration": p.get("duration_s", p.get("duration"))}
              for p in main.get("pauses_raw") or [] if isinstance(p, dict)]
    return _ints({
        "version": SCHEMA_VERSION,
        "match_id": int(match_id) if str(match_id).isdigit() else match_id,
        "draft_timings": [],
        "teamfights": main.get("teamfights") or [],
        "objectives": main.get("objectives") or [],
        "chat": chat,
        "radiant_gold_adv": main.get("radiant_gold_adv") or [],
        "radiant_xp_adv": main.get("radiant_xp_adv") or [],
        "pauses": [p for p in pauses if p["time"] is not None and p["duration"]],
        "cosmetics": cosmetics,
        "players": out_players,
        "parser": {"name": "python", "gem_version": main.get("gem_version")},
    })


def build_blob(dem_path, match_id, timeout=1800):
    with tempfile.TemporaryDirectory(prefix="opendoter-parse-") as tmp:
        main = _run("main_pass", dem_path, os.path.join(tmp, "main.json"), timeout)
        extra = _run("extract", dem_path, os.path.join(tmp, "extra.json"), timeout)
    return combine(main, extra, match_id)


if __name__ == "__main__":
    json.dump(build_blob(sys.argv[1], sys.argv[2]), open(sys.argv[3], "w", encoding="utf-8"),
              ensure_ascii=False, separators=(",", ":"))
