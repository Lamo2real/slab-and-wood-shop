#!/bin/sh
# Stops keys, passwords and private files from reaching this public repository, in the files and in every new commit.
# Prints where, never the value. Usage: scripts/secrets.sh [commit range, default origin/main..HEAD]
P='(sk|rk)_(live|test)_[A-Za-z0-9]{16,}|whsec_[A-Za-z0-9]{16,}|(AKIA|ASIA)[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY|sk-ant-[A-Za-z0-9-]{20,}|AIza[0-9A-Za-z_-]{30,}'
P="$P|[Aa][Ww][Ss]_([Ss][Ee][Cc][Rr][Ee][Tt]_[Aa][Cc][Cc][Ee][Ss][Ss]_[Kk][Ee][Yy]|[Ss][Ee][Ss][Ss][Ii][Oo][Nn]_[Tt][Oo][Kk][Ee][Nn])[\"' ]*[:=][\"' ]*[A-Za-z0-9/+]{30,}|SMTP_PASS[\"' ]*[:=][\"' ]*[A-Za-z0-9]{8,}"
F='(^|/)(data|data-demo|outbox|uploads)/|(^|/)\.env|\.(key|pem|p12|pfx|db|sqlite3?|tfstate|tfvars)([.-]|$)|setup-link'
R="${1:-origin/main..HEAD}"
bad=0
git grep -nIE -e "$P" -- . ':!scripts/secrets.sh' | cut -d: -f1,2 | grep . && bad=1
git -c core.quotePath=false ls-files | grep -E "$F" && bad=1
commits=$(git rev-list "$R") || { echo "Kunde inte läsa $R"; exit 1; }
for c in $commits; do
  if git show --format= "$c" -- . ':!scripts/secrets.sh' | grep -aE '^\+' | grep -aqE -e "$P"; then echo "commit $c"; bad=1; fi
  git -c core.quotePath=false show --format= --name-only "$c" | grep -E "$F" && bad=1
done
if [ $bad = 1 ]; then echo 'Hemligheter eller privata filer hittades. Lägg dem i AWS Parameter Store.'; exit 1; fi
echo 'Inga hemligheter hittades'
