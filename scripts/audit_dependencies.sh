#!/usr/bin/env bash
set -euo pipefail

base_sha=${1:?기준 커밋 SHA가 필요합니다}
[[ "$base_sha" =~ ^[0-9a-f]{40}$ ]]
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT

audit() {
  local ref=$1 output=$2 status=0
  for file in requirements.txt requirements-test.txt; do
    git show "$ref:$file" > "$tmp/$file"
  done
  python -m pip_audit --strict --progress-spinner off --format json \
    -r "$tmp/requirements.txt" -r "$tmp/requirements-test.txt" \
    --output "$tmp/report-$output.json" || status=$?
  # 취약점 검출과 검사 오류가 모두 종료 코드 1을 사용할 수 있다.
  jq -e --argjson status "$status" '
    (.dependencies | type == "array" and length > 0) and
    all(.dependencies[]; (.name | type == "string") and (.vulns | type == "array")) and
    (if any(.dependencies[]; .vulns | length > 0) then $status == 1 else $status == 0 end)
  ' "$tmp/report-$output.json" > /dev/null
  jq -r '.dependencies[] | .name as $name | .vulns[] | [$name, .id] | @tsv' \
    "$tmp/report-$output.json" | LC_ALL=C sort -u > "$tmp/$output"
}

audit "$base_sha" base
audit HEAD merged
LC_ALL=C comm -13 "$tmp/base" "$tmp/merged" > "$tmp/new"
if [[ -s "$tmp/new" ]]; then
  echo '::error::새로 유입된 Python 의존성 취약점이 있습니다.'
  cat "$tmp/new"
  exit 1
fi
echo "병합 결과의 기존 취약점 수: $(wc -l < "$tmp/merged")"
