import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data" / "matches"
PLAYERS_DIR = ROOT / "data" / "players"
WEB_PORT = int(os.environ.get("PORT", "8080"))

CONSTANTS = {
    "heroes": ROOT / "constants_heroes.json",
    "items": ROOT / "constants_items.json",
    "abilities": ROOT / "constants_abilities.json",
    "ability_ids": ROOT / "constants_ability_ids.json",
}
CONSTANT_URLS = {
    "heroes": "https://api.opendota.com/api/constants/heroes",
    "items": "https://api.opendota.com/api/constants/items",
    "abilities": "https://api.opendota.com/api/constants/abilities",
    "ability_ids": "https://api.opendota.com/api/constants/ability_ids",
}
