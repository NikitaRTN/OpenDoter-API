"""Build OpenDoter parsed_blob.json directly from a Source 2 .dem replay using gem-dota.

Replaces both the Java Clarity server and all Node.js processors/*.mjs scripts.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

import _gem_native
import gem
from gem.binary.stream import DemoStream
from gem.combat.log import CombatLogType
from gem.schema.sendtable.parser import parse_send_tables

TICKS_PER_SECOND = 30.0
WORLD_TO_GRID = 128.0


def _strip_item_prefix(name: str) -> str:
    return name[5:] if name.startswith("item_") else name


def _strip_item_dict(mapping: dict | None) -> dict[str, int]:
    if not isinstance(mapping, dict):
        return {}
    out: dict[str, int] = {}
    for k, v in mapping.items():
        key = _strip_item_prefix(str(k))
        out[key] = out.get(key, 0) + int(v or 0)
    return out


def _player_slot_from_index(slot: int) -> int:
    return slot if slot < 5 else 123 + slot


def _slot_from_player_slot(player_slot: int) -> int:
    return player_slot - 123 if player_slot >= 128 else player_slot


def _get_state_path(state_tuple: Any, path_idxs: list[int]) -> Any:
    cur = state_tuple
    for idx in path_idxs:
        if not isinstance(cur, tuple) or len(cur) < 2:
            return None
        children = cur[1]
        if not isinstance(children, list) or idx >= len(children):
            return None
        cur = children[idx]
    return cur[0] if isinstance(cur, tuple) else cur


def _extract_native_extras(dem_path: Path) -> tuple[dict[int, dict[str, Any]], list[dict[str, int]]]:
    """Read native damage-reduction counters and pauses via _gem_native (Rust)."""
    raw = dem_path.read_bytes()
    stream = DemoStream(raw)
    serializers = None
    for _tick, msg_type, data in stream:
        if msg_type == 4:  # DEM_SendTables
            serializers = parse_send_tables(data)
            break

    nr = _gem_native.parse_replay(str(dem_path))
    clock = nr.clock()
    game_start_tick = int(clock[0] or 0)
    raw_pauses = clock[6] if len(clock) > 6 and clock[6] else []
    pauses: list[dict[str, int]] = []
    for start_tick, end_tick in raw_pauses:
        if end_tick >= start_tick:
            pauses.append({
                "time": int(round((start_tick - game_start_tick) / TICKS_PER_SECOND)),
                "duration": int(round((end_tick - start_tick) / TICKS_PER_SECOND)),
            })

    reduction_by_slot: dict[int, dict[str, Any]] = {}
    if isinstance(serializers, dict):
        dr = serializers.get("CDOTA_DataRadiant")
        vec_idx = pre_idx = post_idx = None
        if dr is not None:
            for fidx, f in enumerate(dr.fields):
                if f.var_name == "m_vecDataTeam":
                    sub = serializers.get(f.serializer_name)
                    if sub is not None:
                        for j, sf in enumerate(sub.fields):
                            if sf.var_name == "m_flDamageByTypeReceivedPreReduction":
                                pre_idx = j
                            elif sf.var_name == "m_flDamageByTypeReceivedPostReduction":
                                post_idx = j
                    vec_idx = fidx
                    break
        if vec_idx is not None and pre_idx is not None and post_idx is not None:
            for entity in nr.entities():
                class_name = entity[3]
                if class_name not in ("CDOTA_DataRadiant", "CDOTA_DataDire"):
                    continue
                base = 0 if class_name == "CDOTA_DataRadiant" else 5
                state_tuple = entity[5]
                for team_slot in range(5):
                    pre = [_get_state_path(state_tuple, [vec_idx, team_slot, pre_idx, i]) for i in range(3)]
                    post = [_get_state_path(state_tuple, [vec_idx, team_slot, post_idx, i]) for i in range(3)]
                    if not all(isinstance(n, (int, float)) and math.isfinite(n) and n >= 0 for n in pre + post):
                        continue
                    pre_list = [float(n) for n in pre]
                    post_list = [float(n) for n in post]
                    pre_sum = sum(int(n) for n in pre_list)
                    post_sum = sum(int(n) for n in post_list)
                    reduction_by_slot[base + team_slot] = {
                        "damage_received_pre_reduction_by_type": pre_list,
                        "damage_received_post_reduction_by_type": post_list,
                        "damage_received_pre_reduction": pre_sum,
                        "damage_received_post_reduction": post_sum,
                        "damage_prevented": pre_sum - post_sum,
                        "damage_reduction_pct": (100.0 * (1.0 - post_sum / pre_sum)) if pre_sum > 0 else None,
                        "damage_reduction_source": "replay_team_damage_counters",
                        "damage_reduction_time": int(clock[5] or 0) if len(clock) > 5 else None,
                    }

    return reduction_by_slot, pauses


def _build_ward_logs(
    wards: list[Any],
    ward_type: str,
    player_id: int,
    game_start_tick: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    placed_log: list[dict[str, Any]] = []
    left_log: list[dict[str, Any]] = []
    placed_map: dict[str, int] = {}
    prefix = "obs" if ward_type == "observer" else "sen"
    player_slot = _player_slot_from_index(player_id)

    for idx, w in enumerate(wards):
        if getattr(w, "ward_type", None) != ward_type or getattr(w, "player_id", None) != player_id:
            continue
        gx = round(float(w.x) / WORLD_TO_GRID, 1)
        gy = round(float(w.y) / WORLD_TO_GRID, 1)
        key = f"[{int(round(gx))},{int(round(gy))}]"
        ehandle = (1 if ward_type == "observer" else 2) * 1000000 + player_id * 10000 + idx
        t_place = int(round((int(w.tick) - game_start_tick) / TICKS_PER_SECOND))
        placed_log.append({
            "time": t_place,
            "type": f"{prefix}_log",
            "slot": player_id,
            "x": gx,
            "y": gy,
            "z": 128,
            "entityleft": False,
            "ehandle": ehandle,
            "key": key,
            "player_slot": player_slot,
        })
        placed_map[key] = placed_map.get(key, 0) + 1

        left_tick = w.killed_tick if w.killed_tick is not None else w.expires_tick
        if left_tick is not None:
            t_left = int(round((int(left_tick) - game_start_tick) / TICKS_PER_SECOND))
            attacker = w.killer or w.left_attacker or ""
            left_log.append({
                "time": t_left,
                "type": f"{prefix}_left_log",
                "slot": player_id,
                "attackername": attacker,
                "x": gx,
                "y": gy,
                "z": 128,
                "entityleft": True,
                "ehandle": ehandle,
                "key": key,
                "player_slot": player_slot,
            })

    return placed_log, left_log, placed_map


def _build_teamfights(
    raw_fights: list[Any],
    combat_log: list[Any],
    hero_to_slot: dict[str, int],
) -> list[dict[str, Any]]:
    """Build OpenDoter teamfights with participation and chronological actions.

    Direct Python port of teamfightParticipation.mjs + teamfightDetails.mjs.
    """
    fights: list[dict[str, Any]] = []
    num_players = 10

    for rf in raw_fights:
        players: list[dict[str, Any]] = []
        for p in rf.players:
            killed = dict(p.killed) if isinstance(p.killed, dict) else {}
            deaths = int(p.deaths or 0)
            players.append({
                "deaths_pos": dict(p.deaths_pos) if isinstance(p.deaths_pos, dict) else {},
                "ability_uses": dict(p.ability_uses) if isinstance(p.ability_uses, dict) else {},
                "ability_targets": dict(p.ability_targets) if isinstance(p.ability_targets, dict) else {},
                "item_uses": _strip_item_dict(p.item_uses),
                "killed": killed,
                "deaths": deaths,
                "buybacks": int(p.buybacks or 0),
                "damage": int(p.damage or 0),
                "healing": int(p.healing or 0),
                "gold_delta": int(p.gold_delta or 0),
                "xp_delta": int(p.xp_delta or 0),
                "xp_start": int(p.xp_start or 0),
                "xp_end": int(p.xp_end or 0),
                "participated": deaths > 0 or any((v or 0) > 0 for v in killed.values()),
                "damage_taken": 0,
                "combat_healing": 0,
                "damage_sources": {},
                "damage_targets": {},
            })

        start = int(rf.start)
        end = int(rf.end)
        actions: list[dict[str, Any]] = []
        heals: list[tuple[int, int, int]] = []

        def valid(slot: int | None) -> bool:
            return isinstance(slot, int) and 0 <= slot < len(players)

        def enemies(a: int | None, b: int | None) -> bool:
            return valid(a) and valid(b) and (a // 5) != (b // 5)  # type: ignore[operator]

        def mark(slot: int | None) -> None:
            if valid(slot):
                players[slot]["participated"] = True  # type: ignore[index]

        for seq, e in enumerate(combat_log):
            t = e.game_time_s
            if t is None or t < start or t > end:
                continue
            lt = e.log_type
            src_name = e.damage_source_name or e.attacker_name
            att_slot = hero_to_slot.get(src_name) if not e.attacker_is_illusion else None
            tgt_slot = hero_to_slot.get(e.target_name) if not e.target_is_illusion else None
            val = int(e.value or 0)

            if lt == CombatLogType.DAMAGE and e.target_is_hero and not e.target_is_illusion and val > 0 and enemies(att_slot, tgt_slot):
                mark(att_slot)
                mark(tgt_slot)
                players[tgt_slot]["damage_taken"] += val  # type: ignore[index]
                src_key = str(att_slot)
                tgt_key = str(tgt_slot)
                players[tgt_slot]["damage_sources"][src_key] = players[tgt_slot]["damage_sources"].get(src_key, 0) + val  # type: ignore[index]
                players[att_slot]["damage_targets"][tgt_key] = players[att_slot]["damage_targets"].get(tgt_key, 0) + val  # type: ignore[index]
            elif lt == CombatLogType.DEATH and e.target_is_hero and not e.target_is_illusion:
                att_slot = hero_to_slot.get(e.damage_source_name or e.attacker_name)
                mark(att_slot)
                mark(tgt_slot)
            elif lt == CombatLogType.HEAL and e.target_is_hero and not e.target_is_illusion and val > 0:
                if valid(att_slot) and valid(tgt_slot) and att_slot != tgt_slot and (att_slot // 5) == (tgt_slot // 5):  # type: ignore[operator]
                    heals.append((att_slot, tgt_slot, val))  # type: ignore[arg-type]

        # Propagate participation to healers supporting an engaged ally.
        for _ in range(len(players)):
            changed = False
            for src, tgt, _val in heals:
                if players[tgt]["participated"] and not players[src]["participated"]:
                    players[src]["participated"] = True
                    changed = True
            if not changed:
                break

        for src, tgt, val in heals:
            if players[tgt]["participated"]:
                players[src]["combat_healing"] += val

        # Chronological action timeline (only after participation is finalized).
        for seq, e in enumerate(combat_log):
            t = e.game_time_s
            if t is None or t < start or t > end:
                continue
            lt = e.log_type
            slot = hero_to_slot.get(e.attacker_name) if not e.attacker_is_illusion else None
            victim = hero_to_slot.get(e.target_name) if not e.target_is_illusion else None
            kind: str | None = None
            key: str | None = None

            if lt == CombatLogType.ABILITY:
                if e.attacker_is_illusion or not e.inflictor_name:
                    continue
                kind = "ability"
                key = str(e.inflictor_name)
            elif lt == CombatLogType.ITEM:
                if e.attacker_is_illusion or not e.inflictor_name:
                    continue
                kind = "item"
                key = _strip_item_prefix(str(e.inflictor_name))
            elif lt == CombatLogType.DEATH and e.target_is_hero and not e.target_is_illusion:
                kind = "kill"
                slot = hero_to_slot.get(e.damage_source_name or e.attacker_name)
            elif lt == CombatLogType.BUYBACK:
                kind = "buyback"
                slot = int(e.value) if 0 <= int(e.value or -1) < num_players else slot
            else:
                continue

            if not (valid(slot) and players[slot]["participated"]) and not (  # type: ignore[index]
                kind == "kill" and valid(victim) and players[victim]["participated"]  # type: ignore[index]
            ):
                continue

            actions.append({
                "time": int(t),
                "sequence": seq,
                "slot": slot if valid(slot) else None,
                "kind": kind,
                "key": key,
                "target_slot": victim if valid(victim) else None,
            })

        actions.sort(key=lambda a: (a["time"], a["sequence"]))
        fights.append({
            "start": start,
            "end": end,
            "last_death": int(rf.last_death),
            "deaths": int(rf.deaths),
            "players": players,
            "actions": actions,
            "actions_version": 1,
            "actions_time_precision": "second",
        })

    return fights


def parse_replay_to_blob(match_id: str | int, dem_path: Path) -> dict[str, Any]:
    """Parse a Source 2 .dem replay into OpenDoter's parsed_blob.json schema."""
    dem_path = Path(dem_path)
    match = gem.parse(str(dem_path))
    reduction_by_slot, pauses = _extract_native_extras(dem_path)

    game_start_tick = int(getattr(match, "game_start_tick", 0) or 0)
    hero_to_slot: dict[str, int] = {}
    for p in match.players:
        if p.hero_name:
            hero_to_slot[str(p.hero_name)] = int(p.player_id)

    # Scan combat log once for max_hero_hit, stuns, and kills_log/runes_log/buyback_log fallback.
    max_hits: dict[int, dict[str, Any]] = {}
    stuns_by_slot: dict[int, float] = {int(p.player_id): 0.0 for p in match.players}
    buybacks_by_slot: dict[int, list[dict[str, Any]]] = {int(p.player_id): [] for p in match.players}
    runes_by_slot: dict[int, list[dict[str, Any]]] = {int(p.player_id): [] for p in match.players}

    for entry in match.combat_log:
        t = entry.game_time_s
        if t is None:
            continue
        lt = entry.log_type
        if lt == CombatLogType.DAMAGE and entry.target_is_hero and not entry.target_is_illusion and not entry.attacker_is_illusion:
            att_slot = hero_to_slot.get(entry.damage_source_name or entry.attacker_name)
            val = int(entry.value or 0)
            if att_slot is not None and val > 0:
                prev = max_hits.get(att_slot)
                if prev is None or val > prev["value"]:
                    max_hits[att_slot] = {
                        "type": "max_hero_hit",
                        "time": int(t),
                        "max": True,
                        "inflictor": entry.inflictor_name or None,
                        "unit": entry.attacker_name,
                        "key": entry.target_name,
                        "value": val,
                        "slot": att_slot,
                        "player_slot": _player_slot_from_index(att_slot),
                    }
        elif lt == CombatLogType.MODIFIER_ADD and entry.target_is_hero and not entry.target_is_illusion:
            stun = float(entry.stun_duration or 0.0)
            if stun > 0:
                att_slot = hero_to_slot.get(entry.attacker_name)
                if att_slot is not None:
                    stuns_by_slot[att_slot] = stuns_by_slot.get(att_slot, 0.0) + stun
        elif lt == CombatLogType.BUYBACK:
            val = int(entry.value or -1)
            if 0 <= val < 10:
                buybacks_by_slot.setdefault(val, []).append({"time": int(t)})
        elif lt == CombatLogType.PICKUP_RUNE:
            att_slot = hero_to_slot.get(entry.attacker_name)
            if att_slot is not None:
                runes_by_slot.setdefault(att_slot, []).append({"time": int(t), "key": int(entry.value or 0)})

    # Neutral item history per slot.
    neutral_history: dict[int, list[dict[str, Any]]] = {int(p.player_id): [] for p in match.players}
    for ev in getattr(match, "neutral_item_finds", []) or []:
        pid = getattr(ev, "player_id", None)
        if pid is None or not (0 <= int(pid) < 10):
            continue
        tick = getattr(ev, "tick", game_start_tick)
        t = int(round((int(tick) - game_start_tick) / TICKS_PER_SECOND))
        neutral_history[int(pid)].append({
            "time": t,
            "item_neutral": _strip_item_prefix(str(getattr(ev, "item_name", "") or "")),
        })

    players_out: list[dict[str, Any]] = []
    for p in sorted(match.players, key=lambda item: int(item.player_id)):
        pid = int(p.player_id)
        player_slot = _player_slot_from_index(pid)
        obs_log, obs_left_log, obs_map = _build_ward_logs(match.wards, "observer", pid, game_start_tick)
        sen_log, sen_left_log, sen_map = _build_ward_logs(match.wards, "sentry", pid, game_start_tick)

        gold_t = [int(v) for v in (p.gold_t_min or [])]
        xp_t = [int(v) for v in (p.xp_t_min or [])]
        lh_t = [int(v) for v in (p.lh_t_min or [])]
        dn_t = [int(v) for v in (p.dn_t_min or [])]
        times = [i * 60 for i in range(len(gold_t))]

        purchase_log: list[dict[str, Any]] = []
        purchase_counts: Counter[str] = Counter()
        for pe in p.purchase_log or []:
            key = _strip_item_prefix(str(getattr(pe, "value_name", "") or ""))
            if not key:
                continue
            t = int(pe.game_time_s) if pe.game_time_s is not None else 0
            purchase_log.append({"time": t, "key": key})
            purchase_counts[key] += 1

        kills_log: list[dict[str, Any]] = []
        for ke in p.kills_log or []:
            t = int(ke.game_time_s) if ke.game_time_s is not None else 0
            kills_log.append({"time": t, "key": str(ke.target_name or "")})

        buyback_log = buybacks_by_slot.get(pid, [])
        if not buyback_log and p.buyback_log:
            buyback_log = [
                {"time": int(round((int(b.tick) - game_start_tick) / TICKS_PER_SECOND))}
                for b in p.buyback_log
            ]

        runes_log = runes_by_slot.get(pid, [])
        if not runes_log and p.runes_log:
            runes_log = [
                {"time": int(round((int(r.tick) - game_start_tick) / TICKS_PER_SECOND)), "key": int(getattr(r, "rune_type", 0) or 0)}
                for r in p.runes_log
            ]

        player_entry: dict[str, Any] = {
            "player_slot": player_slot,
            "times": times,
            "gold_t": gold_t,
            "xp_t": xp_t,
            "lh_t": lh_t,
            "dn_t": dn_t,
            "damage": dict(p.damage or {}),
            "damage_taken": dict(p.damage_taken or {}),
            "damage_targets": {k: dict(v) for k, v in (p.damage_targets or {}).items()},
            "damage_inflictor": dict(p.damage_inflictor or {}),
            "damage_inflictor_received": dict(p.damage_inflictor_received or {}),
            "healing": dict(p.healing or {}),
            "hero_hits": dict(p.hero_hits or {}),
            "killed": dict(p.killed or {}),
            "killed_by": dict(p.killed_by or {}),
            "gold_reasons": dict(p.gold_reasons or {}),
            "xp_reasons": dict(p.xp_reasons or {}),
            "multi_kills": dict(p.multi_kills or {}),
            "kill_streaks": dict(p.kill_streaks or {}),
            "lane_pos": {k: dict(v) for k, v in (p.lane_pos or {}).items()},
            "ability_uses": dict(p.ability_uses or {}),
            "ability_targets": {k: dict(v) for k, v in (p.ability_targets or {}).items()},
            "item_uses": _strip_item_dict(p.item_uses),
            "purchase": dict(p.purchase or purchase_counts),
            "purchase_log": purchase_log,
            "kills_log": kills_log,
            "runes_log": runes_log,
            "buyback_log": buyback_log,
            "obs_log": obs_log,
            "obs_left_log": obs_left_log,
            "sen_log": sen_log,
            "sen_left_log": sen_left_log,
            "obs": obs_map,
            "sen": sen_map,
            "obs_placed": len(obs_log),
            "sen_placed": len(sen_log),
            "observers_placed": len(obs_log),
            "creeps_stacked": int(p.creeps_stacked or 0),
            "camps_stacked": int(p.camps_stacked or 0),
            "rune_pickups": int(p.rune_pickups or len(runes_log)),
            "roshans_killed": int(p.roshan_kills or 0),
            "towers_killed": int(p.tower_kills or 0),
            "firstblood_claimed": int(p.firstblood_claimed or 0),
            "stuns": round(float(stuns_by_slot.get(pid, 0.0) or p.stuns_dealt or 0.0), 2),
            "teamfight_participation": float(p.teamfight_participation or 0.0),
            "life_state_dead": int(p.life_state_dead or 0),
            "neutral_item_history": neutral_history.get(pid, []),
            "actions": {},
            "pings": 0,
            "max_hero_hit": max_hits.get(pid),
        }
        player_entry["purchase"] = _strip_item_dict(player_entry["purchase"])
        if pid in reduction_by_slot:
            player_entry.update(reduction_by_slot[pid])
        players_out.append(player_entry)

    teamfights = _build_teamfights(match.opendota_teamfights or [], match.combat_log or [], hero_to_slot)

    chat_out: list[dict[str, Any]] = []
    for c in match.chat or []:
        ps = int(c.player_slot)
        chat_out.append({
            "time": int(round((int(c.tick) - game_start_tick) / TICKS_PER_SECOND)),
            "type": "chat",
            "key": str(c.text),
            "slot": _slot_from_player_slot(ps),
            "player_slot": ps,
        })

    return {
        "version": 2,
        "match_id": str(match_id),
        "players": players_out,
        "teamfights": teamfights,
        "objectives": list(match.objectives or []),
        "chat": chat_out,
        "pauses": pauses,
        "cosmetics": [],
        "draft_timings": [],
        "radiant_gold_adv": [int(v) for v in (match.radiant_gold_adv or [])],
        "radiant_xp_adv": [int(v) for v in (match.radiant_xp_adv or [])],
    }


def refresh_teamfights_from_replay(match_id: str | int, dem_path: Path, blob_path: Path) -> None:
    """Rebuild teamfights atomically from the saved .dem file using pure Python."""
    dem_path = Path(dem_path)
    blob_path = Path(blob_path)
    if not dem_path.is_file():
        raise RuntimeError("Сохранённый файл реплея (.dem) недоступен; обновить хронологию не удалось.")
    old = json.loads(blob_path.read_text(encoding="utf-8"))
    if not isinstance(old, dict):
        raise RuntimeError("В сохранённом разборе некорректный формат.")
    rebuilt = parse_replay_to_blob(match_id, dem_path)
    fights = rebuilt.get("teamfights")
    if (
        not isinstance(fights, list)
        or (old.get("teamfights") and not fights)
        or any(
            not isinstance(f, dict) or f.get("actions_version") != 1 or not isinstance(f.get("actions"), list)
            for f in fights
        )
    ):
        raise RuntimeError("Не удалось восстановить командные бои из реплея.")
    old["teamfights"] = fights
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=blob_path.parent, prefix="teamfights-commit-", suffix=".tmp", delete=False
        ) as handle:
            tmp_path = Path(handle.name)
            json.dump(old, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, blob_path)
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
