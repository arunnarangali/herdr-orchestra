#!/bin/sh
# Opens the context transfer popup via the herdr-orchestra plugin.
herdr=${HERDR_BIN_PATH:-herdr}
exec "$herdr" plugin pane open --plugin herdr-orchestra.board --entrypoint transfer --placement popup
