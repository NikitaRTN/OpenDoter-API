"""OpenDoter Python replay parser (intermediate version).

Extra replay data that gem-dota's high-level API does not expose, read from raw
replay messages and entity state: unit orders (actions), pings, chat wheel,
damage-reduction counters, life state per second and end-of-game player fields.

The main pass (combat log, per-minute series, wards, teamfights, ...) comes from
``gem.parse``. Run it in a separate process; both passes in one process can
exceed 1 GB of memory on long replays.

Usage:
    python -m python_parser.extract replay.dem extra.json

Status: experimental. Not wired into the API server. The Java parser and the
Node.js processors remain the production pipeline.
"""
import json, sys, time, collections
from gem.parser import ReplayParser
from gem.proto import dota_usermessages_pb2 as um

UNIT_ORDERS = um.DOTA_UM_SpectatorPlayerUnitOrders
PING = um.DOTA_UM_LocationPing
CHATWHEEL = um.DOTA_UM_ChatWheel

class OpenDoterParser(ReplayParser):
    def __init__(self, src):
        super().__init__(src)
        self.actions = collections.defaultdict(collections.Counter)
        self.pings = collections.Counter()
        self.chatwheel = []
        self.data_team = {}      # (class_name) -> latest entity
        self.player_resource = None
        self.life_counts = collections.defaultdict(collections.Counter)
        self._next_interval = 0
        self.on_entity(self._ent)
        self.on_tick_start(self._tick)

    def _ent(self, ent, op):
        cn = ent.get_class_name()
        if cn in ("CDOTA_DataRadiant", "CDOTA_DataDire"):
            self.data_team[cn] = ent
        elif cn == "CDOTA_PlayerResource":
            self.player_resource = ent

    def valid_players(self):
        pr = self.player_resource
        out = []
        if pr is None:
            return out
        for i in range(24):
            try:
                team = pr.get(f"m_vecPlayerData.{i:04d}.m_iPlayerTeam")
            except Exception:
                team = None
            if team in (2, 3):
                out.append(i)
        return out

    def _tick(self, *args):
        t = self.game_time_s
        if t is None or t < 0 or self.post_game_tick is not None or t < self._next_interval:
            return
        pr = self.player_resource; em = self.entity_manager
        if pr is None or em is None:
            return
        for slot, i in enumerate(self.valid_players()):
            try:
                h = pr.get(f"m_vecPlayerTeamData.{i:04d}.m_hSelectedHero")
            except Exception:
                h = None
            if not h:
                continue
            idx = h & 0x3FFF
            ents = em.entities
            e = ents[idx] if idx < len(ents) else None
            if e is None:
                continue
            try:
                ls = e.get("m_lifeState")
            except Exception:
                ls = None
            if ls is not None:
                self.life_counts[slot][str(ls)] += 1
        self._next_interval = t + 1

    def _player_slot_from_entindex(self, idx):
        em = self.entity_manager
        if em is None:
            return None
        ents = getattr(em, "entities", None) or []
        e = ents[idx] if 0 <= idx < len(ents) else None
        if e is None:
            return None
        for prop in ("m_nPlayerID", "m_iPlayerID", "m_iPlayerOwnerID"):
            try:
                v = e.get(prop)
            except Exception:
                v = None
            if v is not None:
                return v
        return None

    def _dispatch_inner(self, type_id, payload):
        super()._dispatch_inner(type_id, payload)
        self._extra(type_id, payload)

    def _on_user_message(self, msg):
        super()._on_user_message(msg)
        self._extra(msg.msg_type, msg.msg_data)

    def _extra(self, t, data):
        if t == UNIT_ORDERS:
            m = um.CDOTAUserMsg_SpectatorPlayerUnitOrders(); m.ParseFromString(data)
            self.actions[self._player_slot_from_entindex(m.entindex)][str(m.order_type)] += 1
        elif t == PING:
            m = um.CDOTAUserMsg_LocationPing(); m.ParseFromString(data)
            self.pings[m.player_id] += 1
        elif t == CHATWHEEL:
            m = um.CDOTAUserMsg_ChatWheel(); m.ParseFromString(data)
            self.chatwheel.append((self.game_time_s, m.player_id, str(m.chat_message_id)))

def damage_counters(ent):
    out = {}
    for slot in range(5):
        pre=[];post=[]
        for kind,arr in (("Pre",pre),("Post",post)):
            for i in range(3):
                try:
                    v = ent.get(f"m_vecDataTeam.{slot:04d}.m_flDamageByTypeReceived{kind}Reduction.{i:04d}")
                except Exception:
                    v = None
                arr.append(v)
        out[slot]={"pre":pre,"post":post}
    return out

def end_state(p):
    pr=p.player_resource; out={}
    if pr is None: return out
    for slot,i in enumerate(p.valid_players()):
        g=lambda f: _safe(pr, f"m_vecPlayerTeamData.{i:04d}.{f}")
        team=_safe(pr, f"m_vecPlayerData.{i:04d}.m_iPlayerTeam"); ts=g("m_iTeamSlot")
        dt=p.data_team.get("CDOTA_DataRadiant" if team==2 else "CDOTA_DataDire")
        d=lambda f: _safe(dt, f"m_vecDataTeam.{ts:04d}.{f}") if dt is not None and ts is not None else None
        out[slot]={"randomed":g("m_bHasRandomed"),"pred_vict":g("m_bHasPredictedVictory"),"firstblood_claimed":g("m_iFirstBloodClaimed"),
                   "towers_killed":d("m_iTowerKills"),"roshans_killed":d("m_iRoshanKills"),"stuns":d("m_fStuns")}
    return out

def _safe(e,f):
    try: return e.get(f)
    except Exception: return None

if __name__ == "__main__":
    t=time.time(); p=OpenDoterParser(sys.argv[1]); p.parse()
    res={"secs":round(time.time()-t,1),
         "actions":{str(k):dict(v) for k,v in p.actions.items()},
         "pings":{str(k):v for k,v in p.pings.items()},
         "chatwheel":p.chatwheel[:200],
         "damage":{cn:damage_counters(e) for cn,e in p.data_team.items()},
         "end_state":end_state(p),
         "life_state":{str(k):dict(v) for k,v in p.life_counts.items()}}
    json.dump(res,open(sys.argv[2],"w"),default=str)
    print("DONE",res["secs"])
