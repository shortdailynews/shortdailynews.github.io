#!/usr/bin/env bash
# 쌓인 뉴스를 data 가지에 저장한다. 하루에 기록 하나만 남겨, 몇 년을 돌려도 저장소가 붓지 않게 한다.
set -euo pipefail
remote="$1"
cd "${HARU_STORE:-store}"
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add -A
if [ -n "$(git diff --cached --name-only --diff-filter=D -- data)" ]; then
  echo "::error::지난 뉴스가 지워지려 해서 저장을 멈췄습니다."
  exit 1
fi
git diff --cached --quiet && exit 0
message="뉴스 $(TZ=Asia/Seoul date +%F)"
old="$(git rev-parse -q --verify HEAD || true)"
if [ "$(git log -1 --format=%s 2>/dev/null || true)" = "$message" ]; then
  git commit -q --amend -m "$message"
else
  git commit -q -m "$message"
fi
git push -q --force-with-lease="data:$old" "$remote" HEAD:data
