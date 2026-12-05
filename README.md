# OpenDoter API Server

API and replay parsing service for OpenDoter.

This repository contains the local Python API server, the Python replay parser (`python_parser/`) and, as an optional fallback, the legacy Java parser sources and Node.js processors. Runtime caches, downloaded replays and generated parser output are intentionally ignored.

## Replay parser

- Default: `OPENDOTER_PARSER=python`. The match blob is built directly from the `.dem` replay by `python_parser/` (gem-dota). Java, Maven and Node.js are not required.
- Fallback: `OPENDOTER_PARSER=legacy` uses the Java parser (port 5600) and `processors/createParsedDataBlob.mjs`. In python mode a failed parse also falls back to legacy, which only works if Java/Maven and Node.js are installed.
- Docker: `Dockerfile` builds the Python API server (port 8080). `Dockerfile.java-legacy` builds the old Java parser image (`scripts/rebuild.sh`).
