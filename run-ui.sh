#!/bin/sh
# Start the leads UI.
#
# Identity (name, company, address, unsubscribe, website, phone) lives in the
# ICP file — icp/<profile>.yaml — and the file WINS. The environment variables
# below are only a fallback for a profile that has no sender block, and are
# deliberately not set here: a launcher that pre-set the address made edits to
# the YAML invisible, which is exactly the confusion this note exists to stop.
#
#   one-off override, if you ever need it:
#     AMETHYST_POSTAL_ADDRESS="..." ./run-ui.sh
cd "$(dirname "$0")"
AMETHYST_AGENT_CMD="${AMETHYST_AGENT_CMD:-claude -p}" exec ./.venv/bin/python -m src.ui
