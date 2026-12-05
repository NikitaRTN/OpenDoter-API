#!/bin/bash
# Legacy Java parser only (fallback, OPENDOTER_PARSER=legacy). The default image is ./Dockerfile (Python).

# To build on M1 MacOS specify the platform argument
# For example: sh scripts/rebuild.sh --platform linux/arm64/v8
sudo docker build -t opendoter-parser $1 -f Dockerfile.java-legacy .
sudo docker rm -fv parser
sudo docker run -d --name parser -p 5600:5600 opendoter-parser