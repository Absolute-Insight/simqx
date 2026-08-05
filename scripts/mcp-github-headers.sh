#!/usr/bin/env bash
# headersHelper for the `github` server in .mcp.json.
#
# api.githubcopilot.com/mcp/ authenticates with a bearer token, and its OAuth
# authorization server does not support dynamic client registration — so Claude
# Code cannot register a client and reports "Incompatible auth server". Supplying
# the token as a header is the documented alternative.
#
# The token is read from the gh CLI at connection time rather than written into
# .mcp.json, which is committed: no credential enters the repository, and each
# developer authenticates as themselves with `gh auth login`. gh issues a gho_
# OAuth token, which this endpoint accepts.
#
# Per the headersHelper contract this writes a JSON object of headers to stdout
# and must finish within ten seconds. It prints an empty object when no token is
# available, so a session without gh still starts — the server then reports as
# failed rather than taking the whole session with it.
set -uo pipefail

# Cloud sessions have no gh, and their GH_TOKEN/GITHUB_TOKEN read as the
# placeholder 'proxy-injected' — the GitHub proxy swaps in real credentials only
# on outbound GitHub requests, so the placeholder is not a usable bearer. Those
# sessions use the built-in GitHub tools instead.
placeholder='proxy-injected'

token=''
if command -v gh >/dev/null 2>&1; then
    token=$(gh auth token 2>/dev/null) || token=''
fi
if [ -z "$token" ] || [ "$token" = "$placeholder" ]; then
    token=${GH_TOKEN:-${GITHUB_TOKEN:-}}
fi
if [ -z "$token" ] || [ "$token" = "$placeholder" ]; then
    printf '{}\n'
    exit 0
fi

printf '{"Authorization": "Bearer %s"}\n' "$token"
