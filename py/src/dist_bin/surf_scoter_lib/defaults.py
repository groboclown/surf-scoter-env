#SPDX:MIT
"""Default values.  Will need a better home."""

DISTRIBUTION_BIN_DIR = "bin"
SCOTER_HOST_EXEC = "scoter-host"
GEN_SCOTER_UC_EXEC = "gen-scoter-uc"
VCS_SECTION_SUFFIX = "-vcs"
# The compose file `scoter run` assembles (JSON, which compose reads as YAML).
DOCKER_COMPOSE_FILENAME = "docker-compose.json"
PUB_KEY_EXT = ".pub"
CONTAINER_HOST_KEY_FILE_NAME = "ssh_host_ed25519_key"
AUTHORIZED_KEYS_FILE_NAME = "authorized_keys"
BRIDGE_COMMANDS_FILE_NAME = "bridge-cmds.txt"
# The project's branches and tags, for the clone to fetch (FILE-1).
PROJECT_BUNDLE_FILE_NAME = "project.bundle"
TOP_PORT_NUMBER = 32767
CONTAINER_START_TIME_SEC = 60.0
