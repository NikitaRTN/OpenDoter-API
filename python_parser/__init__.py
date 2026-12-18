"""Pure-Python Dota 2 replay parser backed by gem-dota (no Java, no Node.js)."""

from .parse_replay import parse_replay_to_blob, refresh_teamfights_from_replay

__all__ = ["parse_replay_to_blob", "refresh_teamfights_from_replay"]
