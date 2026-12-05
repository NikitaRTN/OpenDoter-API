"""Unit tests for python_parser (no replay files needed)."""
import json
import unittest

from python_parser import blob, main_pass


def _main():
    players = []
    for s in range(10):
        players.append({
            "slot": s, "hero_name": f"npc_dota_hero_h{s}", "player_slot": s if s < 5 else 123 + s,
            "lh_t": [0, 5.0], "dn_t": [0, 1], "gold_t": [0, 600], "xp_t": [0, 400], "times": [0, 60],
            "kills_log": [], "purchase_log": [], "max_hero_hit": {"value": 0},
        })
    return {"players": players, "duration": 1800, "clock": [[1000, 0], [2800, 60]],
            "teamfights": [], "objectives": [{"time": 1, "type": "CHAT_MESSAGE_FIRSTBLOOD", "key": "3"}],
            "radiant_gold_adv": [0, 100.0], "radiant_xp_adv": [0, 50], "pauses_raw": []}


def _extra():
    return {
        "actions": {"0": {"1": 10}}, "pings": {"0": 3},
        "chat": [{"tick": 1900, "type": "chat", "key": "gg", "slot": 7}],
        "connection_log": [{"tick": 2800, "slot": 2, "event": "disconnect"}],
        "neutral_items": [{"tick": 2800, "slot": 1, "key": "Enhancement_Vital", "active": False, "passive": True}],
        "neutral_tokens": [], "wearables": [[5, 4242]],
        "end_state": {"0": {"stuns": 1.5, "randomed": False, "steamid": blob.STEAM_ID64_BASE + 5,
                            "damage_pre": [10.5, 20.0, 0.0], "damage_post": [5.0, 10.9, 0.0]}},
        "life_state": {"0": {"0": 59, "2": 1}}, "end_time": 1800,
    }


class CombineTest(unittest.TestCase):
    def test_shape_and_values(self):
        b = blob.combine(_main(), _extra(), "123")
        self.assertEqual(b["version"], 22)
        self.assertEqual(b["match_id"], 123)
        self.assertEqual(len(b["players"]), 10)
        p0 = b["players"][0]
        self.assertEqual(p0["actions"], {"1": 10})
        self.assertEqual(p0["pings"], {"0": 3})
        self.assertEqual(b["players"][1]["pings"], {})
        self.assertEqual(p0["lh_t"], [0, 5])          # whole floats written as ints
        self.assertIsInstance(p0["lh_t"][1], int)
        self.assertEqual(p0["damage_received_pre_reduction"], 30)
        self.assertEqual(p0["damage_received_post_reduction"], 15)
        self.assertEqual(p0["damage_prevented"], 15)
        self.assertEqual(b["chat"][0]["time"], 30)     # tick 1900 -> 30 s
        self.assertEqual(b["chat"][0]["player_slot"], 130)
        self.assertEqual(b["players"][2]["connection_log"][0]["event"], "disconnect")
        self.assertEqual(b["players"][1]["neutral_item_history"],
                         [{"time": 60, "item_neutral": None, "item_neutral_enhancement": "enhancement_vital"}])
        self.assertEqual(b["cosmetics"], {"4242": 0})
        json.dumps(b)

    def test_neutral_name(self):
        self.assertEqual(blob._neutral_name("Enhancement_Timelss"), "enhancement_timeless")
        self.assertEqual(blob._neutral_name("RevenantsBrooch"), "revenants_brooch")


class MainPassTest(unittest.TestCase):
    def test_tick_clock(self):
        c = main_pass.TickClock([{"tick": 1000, "game_time_s": 0}, {"tick": 2800, "game_time_s": 60}])
        self.assertEqual(c.time(1000), 0)
        self.assertEqual(c.time(1300), 10)
        self.assertEqual(c.time(700), -10)

    def test_wards_standing_at_end_have_no_removal(self):
        match = {"wards": [
            {"tick": 1000, "player_id": 0, "ward_type": "observer", "x": 128 * 100, "y": 128 * 120,
             "killed_tick": 1600, "left_attacker": "npc_dota_hero_x"},
            {"tick": 1000, "player_id": 0, "ward_type": "sentry", "x": 128 * 90, "y": 128 * 90,
             "expires_tick": 9999},
        ]}
        clock = main_pass.TickClock([{"tick": 1000, "game_time_s": 0}])
        logs = main_pass.wards(match, clock, {}, {0: 0}, end_tick=5000)[0]
        self.assertEqual(len(logs["obs_left_log"]), 1)
        self.assertEqual(logs["obs_left_log"][0]["time"], 20)
        self.assertEqual(logs["obs_log"][0]["ehandle"], logs["obs_left_log"][0]["ehandle"])
        self.assertEqual(logs["sen_left_log"], [])
        self.assertEqual(logs["obs_log"][0]["key"], "[100,120]")


if __name__ == "__main__":
    unittest.main()
