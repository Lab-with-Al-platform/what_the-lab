#!/usr/bin/env bash
# EC2 안의 메모리·스왑·디스크 사용률을 CloudWatch(CWAgent)로 1분마다 보내요. (EC2 에서 sudo 로 실행)
# 여러 번 실행해도 결과가 같아요. 설정을 바꾼 뒤 다시 실행하면 새 설정으로 재시작해요.
# 설명: infra/monitoring/README.md
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_SRC="${CONFIG_SRC:-$SCRIPT_DIR/cloudwatch-agent.json}"
AGENT_DIR="${AGENT_DIR:-/opt/aws/amazon-cloudwatch-agent}"
CONFIG_DST="$AGENT_DIR/etc/labbridge.json"
CTL="$AGENT_DIR/bin/amazon-cloudwatch-agent-ctl"

log() { printf '[%s] %s\n' "$(date '+%H:%M:%S')" "$*"; }
fail() { log "멈춤: $*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || fail "sudo 로 실행해 주세요"
[ -f "$CONFIG_SRC" ] || fail "설정 파일이 없어요: $CONFIG_SRC"

# 1. 설치 (Amazon Linux 2023 기본 저장소에 있어요). 이미 있으면 건너뛰어요.
if [ ! -x "$CTL" ]; then
  log "에이전트 설치"
  dnf install -y amazon-cloudwatch-agent
fi

# 2. 저장소의 설정 파일을 에이전트 폴더로 복사해요.
install -m 0644 "$CONFIG_SRC" "$CONFIG_DST"
log "설정 복사: $CONFIG_DST"

# 3. 설정을 읽고(-a fetch-config) 시작(-s)해요. EC2 역할 권한으로 보내요(-m ec2).
"$CTL" -a fetch-config -m ec2 -s -c "file:$CONFIG_DST"
"$CTL" -a status
log "완료: 5분쯤 뒤 CloudWatch → 지표 → CWAgent 에서 mem_used_percent 가 보여요"
