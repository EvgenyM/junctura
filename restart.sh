#! /bin/bash

docker compose -f compose-dev.yml -f docker-compose.monitoring.yml down
docker compose -f compose-dev.yml -f docker-compose.monitoring.yml build
USER=$(whoami) UID=$(id -u) GID=$(id -g) docker compose -f compose-dev.yml -f docker-compose.monitoring.yml up -d
