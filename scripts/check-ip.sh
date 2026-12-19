#!/usr/bin/env bash
# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

# Lightweight IP/licensing guard (runs locally and in CI). Fails if:
#  1. LICENSE / NOTICE / COMMERCIAL.md / THIRD_PARTY.md go missing;
#  2. "open source" describes Nexus in README/COMMERCIAL/NOTICE/LICENSE/CONTRIBUTING;
#  3. an obvious secret pattern shows up in a versioned file.
set -u
cd "$(git rev-parse --show-toplevel)"
fail=0

for f in LICENSE NOTICE COMMERCIAL.md THIRD_PARTY.md CLA.md SECURITY.md; do
  [ -s "$f" ] || { echo "MISSING: $f"; fail=1; }
done

# "open source" is only accepted here when negated ("not open source", legacy pt-BR "não é open source") or in third-party sources.
if grep -niE 'open[- ]?source' README.md COMMERCIAL.md NOTICE LICENSE CONTRIBUTING.md 2>/dev/null \
   | grep -viE "not (an? )?(OSI|open[- ]?source)|não (é|e) open|never.*open source|NOT open source|NOT licensed under any OSI|do not describe|as open source software, or use"; then
  echo "BRANDING: 'open source' describing Nexus (see lines above)"; fail=1
fi
if git grep -nE 'Nexus ?®|NEXUS ?®' -- . ':!web/storybook-static' ':!*.min.js' ':!*lock*' | grep -v 'scripts/check-ip.sh'; then
  echo "TRADEMARK: ® without proven registration"; fail=1
fi

# Secrets (high-confidence patterns; test fixtures under tests/ are ignored).
pat='(sk-[A-Za-z0-9]{32,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{50,}|xox[bp]-[A-Za-z0-9-]{20,}|AIza[0-9A-Za-z_-]{35}|-----BEGIN [A-Z ]*PRIVATE KEY-----[A-Za-z0-9+/ ]{20,})'
hits=$(git grep -nIE "$pat" -- . ':!*/tests/*' ':!*tests_nexus*' ':!web/storybook-static' ':!*lock*' ':!scripts/check-ip.sh' \
   | sed -E 's/(.{0,50}[A-Za-z0-9]{4})[A-Za-z0-9_-]{8,}.*/\1…MASKED/')
if [ -n "$hits" ]; then
  echo "$hits"; echo "SECRET: possible versioned credential (masked above)"; fail=1
fi
[ $fail -eq 0 ] && echo "check-ip: OK"
exit $fail
