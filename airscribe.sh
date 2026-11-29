#!/bin/sh
# Start AirScribe from any folder.
here=$(cd "$(dirname "$0")" && pwd)
exec env PYTHONPATH="$here${PYTHONPATH:+:$PYTHONPATH}" python3 -m airscribe "$@"
