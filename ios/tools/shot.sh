#!/bin/zsh
# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

# Uso: shot.sh <nome> [VAR=valor ...]  — reinicia o app no simulador com env de debug e fotografa.
SC=/private/tmp/claude-501/s/564203109902/scratchpad/ios; UD=4BDDAF7F-206C-4479-8AF7-1131629FCE65
name=$1; shift
xcrun simctl terminate $UD br.com.opex.nexus-platform 2>/dev/null
args=()
for kv in "$@"; do args+=("SIMCTL_CHILD_$kv"); done
env "${args[@]}" SIMCTL_CHILD_NEXUS_DEBUG_SERVER=http://127.0.0.1:18951 SIMCTL_CHILD_NEXUS_DEBUG_EMAIL=$FAKE_EMAIL SIMCTL_CHILD_NEXUS_DEBUG_PASSWORD=$FAKE_PASSWORD xcrun simctl launch $UD br.com.opex.nexus-platform >/dev/null
sleep ${WAIT:-6}
xcrun simctl io $UD screenshot $SC/$name.png 2>&1 | tail -1
