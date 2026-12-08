#!/usr/bin/env bash
# 태그 5개(Project·Environment·Component·Owner·ManagedBy)가 빠진 자원을 찾고, 원하면 빠진 키만 채워요.
#   bash check-tags.sh                    점검만 (읽기 전용)
#   MODE=plan bash check-tags.sh          무엇을 붙일지 계획만 보여 줘요 (읽기 전용)
#   MODE=apply bash check-tags.sh         계획대로 빠진 키만 붙여요 (이미 있는 값은 안 바꿔요)
# CloudShell 에서 실행. 설명: infra/tags/README.md
set -euo pipefail

# 서울 + 버지니아(us-east-1: CloudFront·CloudFront 용 ACM 인증서·IAM 이 여기 나와요)
REGIONS="${REGIONS:-ap-northeast-2 us-east-1}"
MODE="${MODE:-check}"
REQUIRED=(Project Environment Component Owner ManagedBy)

case "$MODE" in check|plan|apply) ;; *) echo "MODE 는 check / plan / apply 중 하나예요: $MODE" >&2; exit 2 ;; esac

# ARN 모양을 보고 Component 값을 정해요. (infra/tags/README.md 표)
suggest_component() {
  local arn="$1"
  case "$arn" in
    *:s3:::*backup*) echo backup ;;
    *:s3:::*log*) echo monitoring ;;
    *:s3:::*|*:cloudfront:*) echo frontend ;;
    *:rds:*|*:log-group:/aws/rds/*) echo database ;;
    *:ec2:*:vpc/*|*:ec2:*:subnet/*|*:ec2:*:security-group/*|*:ec2:*:internet-gateway/*|*:ec2:*:route-table/*|*:ec2:*:network-acl/*) echo network ;;
    *:ec2:*|*:ecr:*|*:log-group:*|*:ssm:*) echo api ;;
    *:route53:*|*:acm:*) echo dns ;;
    *:iam::*:oidc-provider/*|*:iam::*:role/*github*|*:iam::*:role/*deploy*) echo cicd ;;
    *:iam:*) echo iam ;;
    *:cloudwatch:*|*:sns:*) echo monitoring ;;
    *) echo "?" ;;
  esac
}

# Component 로 담당(Owner)을 정해요.
owner_for() {
  case "$1" in
    frontend) echo frontend ;;
    api|database) echo backend ;;
    *) echo infra ;;
  esac
}

# 키 하나의 값을 정해요.
value_for() {
  local key="$1" component="$2"
  case "$key" in
    Project) echo LabBridge ;;
    Environment) echo prod ;;
    Component) echo "$component" ;;
    Owner) owner_for "$component" ;;
    ManagedBy) echo console ;;
  esac
}

# RDS 자동 스냅샷은 DB 태그를 복사해 만들어지고 7일 뒤 사라져요. 직접 붙이지 않아요.
is_skipped() {
  [[ "$1" == *":snapshot:rds:"* ]]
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

# 빠진 키만 "Key=Value,Key=Value" 로 만들어 붙여요. 이미 있는 키는 보내지 않아 값이 바뀌지 않아요.
apply_tags() {
  local region="$1" arn="$2" component="$3" missing="$4" key pairs=()
  for key in $missing; do
    pairs+=("$key=$(value_for "$key" "$component")")
  done
  local joined
  joined="$(IFS=,; echo "${pairs[*]}")"
  if [ "$MODE" = apply ]; then
    # 태그를 지원하지 않는 자원이 있어도 나머지는 계속 붙여요.
    if aws resourcegroupstaggingapi tag-resources --region "$region" \
      --resource-arn-list "$arn" --tags "$joined" >/dev/null; then
      echo "    붙임: $joined"
    else
      failed=$((failed + 1))
      echo "    실패: Tag Editor 에서 직접 붙여 주세요 ($joined)"
    fi
  else
    echo "    붙일 것: $joined"
  fi
}

total=0
bad=0
skipped=0
unknown=0
failed=0
for region in $REGIONS; do
  while IFS=$'\t' read -r arn keys; do
    [ -n "$arn" ] || continue
    total=$((total + 1))
    if is_skipped "$arn"; then
      skipped=$((skipped + 1))
      continue
    fi
    missing="$(missing_keys "${keys:-}")"
    [ -n "$missing" ] || continue
    bad=$((bad + 1))
    component="$(suggest_component "$arn")"
    printf '빠짐 [%s] %s\n    Component=%s  ARN=%s\n' "$region" "$missing" "$component" "$arn"
    if [ "$component" = "?" ]; then
      unknown=$((unknown + 1))
      echo "    건너뜀: Component 를 정하지 못했어요. Tag Editor 에서 직접 붙여 주세요"
    elif [ "$MODE" != check ]; then
      apply_tags "$region" "$arn" "$component" "$missing"
    fi
  done < <(list_resources "$region")
done

echo "점검: 자원 ${total}개 중 태그가 빠진 자원 ${bad}개 (자동 스냅샷 ${skipped}개 제외, 직접 정할 자원 ${unknown}개)"
if [ "$MODE" = apply ]; then
  echo "적용 끝 (실패 ${failed}개). MODE 없이 다시 실행해 0개인지 확인해요"
  [ "$failed" -eq 0 ]
  exit
fi
[ "$bad" -eq 0 ]
