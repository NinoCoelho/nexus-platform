#!/usr/bin/env bash
# Guarda leve de IP/licenciamento (roda local e no CI). Falha se:
#  1. LICENSE / NOTICE / COMMERCIAL.md / THIRD_PARTY.md sumirem;
#  2. "open source" descrever o Nexus em README/COMMERCIAL/NOTICE/LICENSE/CONTRIBUTING;
#  3. aparecer padrão óbvio de segredo em arquivo versionado.
set -u
cd "$(git rev-parse --show-toplevel)"
fail=0

for f in LICENSE NOTICE COMMERCIAL.md THIRD_PARTY.md CLA.md SECURITY.md; do
  [ -s "$f" ] || { echo "FALTA: $f"; fail=1; }
done

# "open source" só é aceito aqui negando ("not open source", "não é open source") ou em fonte de terceiros.
if grep -niE 'open[- ]?source' README.md COMMERCIAL.md NOTICE LICENSE CONTRIBUTING.md 2>/dev/null \
   | grep -viE "not (an? )?(OSI|open[- ]?source)|não (é|e) open|never.*open source|NOT open source|NOT licensed under any OSI|do not describe|as open source software, or use"; then
  echo "BRANDING: 'open source' descrevendo o Nexus (veja linhas acima)"; fail=1
fi
if git grep -nE 'Nexus ?®|NEXUS ?®' -- . ':!web/storybook-static' ':!*.min.js' ':!*lock*' | grep -v 'scripts/check-ip.sh'; then
  echo "TRADEMARK: ® sem registro comprovado"; fail=1
fi

# Segredos (padrões de alta confiança; fixtures de teste em tests/ são ignoradas).
pat='(sk-[A-Za-z0-9]{32,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{50,}|xox[bp]-[A-Za-z0-9-]{20,}|AIza[0-9A-Za-z_-]{35}|-----BEGIN [A-Z ]*PRIVATE KEY-----[A-Za-z0-9+/ ]{20,})'
hits=$(git grep -nIE "$pat" -- . ':!*/tests/*' ':!*tests_nexus*' ':!web/storybook-static' ':!*lock*' ':!scripts/check-ip.sh' \
   | sed -E 's/(.{0,50}[A-Za-z0-9]{4})[A-Za-z0-9_-]{8,}.*/\1…MASCARADO/')
if [ -n "$hits" ]; then
  echo "$hits"; echo "SEGREDO: possível credencial versionada (mascarada acima)"; fail=1
fi
[ $fail -eq 0 ] && echo "check-ip: OK"
exit $fail
