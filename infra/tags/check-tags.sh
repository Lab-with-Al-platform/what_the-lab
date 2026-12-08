#!/usr/bin/env bash
# 태그 5개(Project·Environment·Component·Owner·ManagedBy)가 빠진 자원을 찾아요. 읽기 전용이에요.
# CloudShell 에서 실행: bash check-tags.sh   설명: infra/tags/README.md
set -euo pipefail

# 서울 + 버지니아(us-east-1: CloudFront·CloudFront 용 ACM 인증서가 여기 있어요)
REGIONS="${REGIONS:-ap-northeast-2 us-east-1}"
REQUIRED=(Project Environment Component Owner ManagedBy)

# ARN 모양을 보고 Component 값을 추천해요. (팀 공유 문서 6-2 표)
suggest_component() {
  local arn="$1"
  case "$arn" in
    *:s3:::*backup*) echo backup ;;
    *:s3:::*log*) echo monitoring ;;
    *:s3:::*|*:cloudfront:*) echo frontend ;;
    *:rds:*|*:log-group:/aws/rds/*) echo database ;;
    *:ec2:*:vpc/*|*:ec2:*:subnet/*|*:ec2:*:security-group/*|*:ec2:*:internet-gateway/*|*:ec2:*:route-table/*|*:ec2:*:network-acl/*) echo network ;;
    *:ec2:*|*:ecr:*|*:log-group:*) echo api ;;
    *:route53:*|*:acm:*) echo dns ;;
    *:cloudwatch:*|*:sns:*) echo monitoring ;;
    *:ssm:*) echo api ;;
    *) echo "?" ;;
  esac
}

# 한 리전의 자원을 "ARN<탭>키1,키2,..." 줄로 받아요. (한 번이라도 태그가 붙었던 자원만 나와요)
list_resources() {
  aws resourcegroupstaggingapi get-resources --region "$1" \
    --query 'ResourceTagMappingList[].[ResourceARN, join(`,`, Tags[].Key)]' --output text
}

# 빠진 키 이름들을 공백으로 돌려줘요.
missing_keys() {
  local keys=",$1," key missing=()
  for key in "${REQUIRED[@]}"; do
    [[ "$keys" == *",$key,"* ]] || missing+=("$key")
  done
  echo "${missing[*]:-}"
}

total=0
bad=0
for region in $REGIONS; do
  while IFS=$'\t' read -r arn keys; do
    [ -n "$arn" ] || continue
    total=$((total + 1))
    missing="$(missing_keys "${keys:-}")"
    if [ -n "$missing" ]; then
      bad=$((bad + 1))
      printf '빠짐 [%s] %s\n    추천 Component=%s  ARN=%s\n' "$region" "$missing" "$(suggest_component "$arn")" "$arn"
    fi
  done < <(list_resources "$region")
done

echo "점검: 자원 ${total}개 중 태그가 빠진 자원 ${bad}개"
[ "$bad" -eq 0 ]
