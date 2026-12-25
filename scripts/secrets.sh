#!/bin/sh
# Stops keys, tokens and private files from reaching this public repository. Prints file and line, never the value.
P='(sk|rk)_live_[A-Za-z0-9]{16,}|(sk|rk)_test_[A-Za-z0-9]{16,}|whsec_[A-Za-z0-9]{16,}|(AKIA|ASIA)[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY|sk-ant-[A-Za-z0-9-]{20,}|AIza[0-9A-Za-z_-]{30,}|aws_secret_access_key *= *[A-Za-z0-9/+]{30,}'
bad=0
git grep -nIE -e "$P" -- . ':!scripts/secrets.sh' | cut -d: -f1,2 | grep . && bad=1
git ls-files | grep -E '(^|/)(data|data-demo|outbox|uploads)/|(^|/)\.env|\.(key|pem|db|sqlite|tfstate|tfvars)(\.|$)|setup-link' && bad=1
if [ $bad = 1 ]; then echo 'Hemligheter eller privata filer hittades. Lägg dem i AWS Parameter Store.'; exit 1; fi
echo 'Inga hemligheter hittades'
