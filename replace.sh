#!/bin/sh

# 2. Riscrivi i messaggi di tutte le branch e i tag
FILTER_BRANCH_SQUELCH_WARNING=1 git filter-branch \
  --msg-filter "sed 's/ command:/:/g'" \
  --tag-name-filter cat -- --all

# 3. Elimina i backup creati da filter-branch, altrimenti finiscono nel push
git for-each-ref --format='%(refname)' refs/original/ | xargs -n1 git update-ref -d

# 4. Controlla: non deve uscire più nulla
git log --all --oneline --grep='command'
