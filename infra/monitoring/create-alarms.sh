#!/usr/bin/env bash
# 운영 경보 6개와 알림 메일용 SNS 주제를 만들어요. (CloudShell 에서 관리자 사용자로 실행)
# 여러 번 실행해도 같은 이름은 덮어써서 결과가 같아요. 설명: infra/monitoring/README.md
set -euo pipefail

REGION="${REGION:-ap-northeast-2}"
TOPIC_NAME="${TOPIC_NAME:-labbridge-prod-alerts}"
INSTANCE_NAME="${INSTANCE_NAME:-labbridge-app}"
ALERT_EMAIL="${ALERT_EMAIL:-}"   # 비우면 메일 구독은 건너뛰어요 (이미 구독했을 때)

# 다른 자원과 같은 태그 5개 (태그는 처음 만들 때만 붙어요)
TAGS=(Key=Project,Value=LabBridge Key=Environment,Value=prod Key=Component,Value=monitoring
      Key=Owner,Value=infra Key=ManagedBy,Value=cli)

log() { printf '[%s] %s\n' "$(date '+%H:%M:%S')" "$*"; }
fail() { log "멈춤: $*" >&2; exit 1; }

# Name 태그로 실행 중인 EC2 를 찾아요. (번호를 코드에 적지 않으려고)
find_instance_id() {
  aws ec2 describe-instances --region "$REGION" \
    --filters "Name=tag:Name,Values=$INSTANCE_NAME" "Name=instance-state-name,Values=running" \
    --query 'Reservations[].Instances[].InstanceId' --output text
}

# 계정에 RDS 가 하나뿐이라 그 이름을 써요. 여러 개면 DB_ID=... 로 직접 알려 줘요.
find_db_id() {
  aws rds describe-db-instances --region "$REGION" \
    --query 'DBInstances[].DBInstanceIdentifier' --output text
}

# 경보 하나를 만들어요. 문제가 생길 때(ALARM)와 풀릴 때(OK) 둘 다 메일을 보내요.
put_alarm() {
  local name="$1" description="$2"; shift 2
  aws cloudwatch put-metric-alarm --region "$REGION" \
    --alarm-name "$name" --alarm-description "$description" \
    --alarm-actions "$TOPIC_ARN" --ok-actions "$TOPIC_ARN" \
    --tags "${TAGS[@]}" "$@" >/dev/null
  log "경보 준비: $name"
}

INSTANCE_ID="${INSTANCE_ID:-$(find_instance_id)}"
[[ "$INSTANCE_ID" =~ ^i-[0-9a-f]+$ ]] || fail "실행 중인 EC2($INSTANCE_NAME)를 하나로 찾지 못했어요: '$INSTANCE_ID'"
DB_ID="${DB_ID:-$(find_db_id)}"
[[ -n "$DB_ID" && "$DB_ID" != "None" && "$DB_ID" != *[[:space:]]* ]] || fail "RDS 를 하나로 찾지 못했어요. DB_ID=<식별자> 로 알려 주세요"

TOPIC_ARN="$(aws sns create-topic --region "$REGION" --name "$TOPIC_NAME" --tags "${TAGS[@]}" \
  --query TopicArn --output text)"
log "알림 주제: $TOPIC_NAME"
if [ -n "$ALERT_EMAIL" ]; then
  aws sns subscribe --region "$REGION" --topic-arn "$TOPIC_ARN" --protocol email \
    --notification-endpoint "$ALERT_EMAIL" >/dev/null
  log "메일 구독 요청을 보냈어요. 받은 편지함에서 'Confirm subscription' 을 눌러야 메일이 와요"
fi

# 1. 서버가 응답하지 않음. 서버가 꺼져 값이 안 들어와도(missing) 문제로 봐요.
put_alarm labbridge-prod-api-status-check "EC2 상태 검사 실패 2분 연속 (서버 멈춤·하드웨어 문제)" \
  --namespace AWS/EC2 --metric-name StatusCheckFailed --dimensions "Name=InstanceId,Value=$INSTANCE_ID" \
  --statistic Maximum --period 60 --evaluation-periods 2 --datapoints-to-alarm 2 \
  --threshold 1 --comparison-operator GreaterThanOrEqualToThreshold --treat-missing-data breaching

# 2. t4g.micro 는 CPU 크레딧을 다 쓰면 느려지거나(standard) 추가 요금이 나와요(unlimited).
put_alarm labbridge-prod-api-cpu-credit-low "EC2 CPU 크레딧 30 미만 15분 (계속 바쁜 상태)" \
  --namespace AWS/EC2 --metric-name CPUCreditBalance --dimensions "Name=InstanceId,Value=$INSTANCE_ID" \
  --statistic Minimum --period 300 --evaluation-periods 3 \
  --threshold 30 --comparison-operator LessThanThreshold --treat-missing-data missing

# 3. DB 가 계속 바쁨 (느린 쿼리·접속 폭주)
put_alarm labbridge-prod-db-cpu-high "RDS CPU 80% 초과 10분" \
  --namespace AWS/RDS --metric-name CPUUtilization --dimensions "Name=DBInstanceIdentifier,Value=$DB_ID" \
  --statistic Average --period 300 --evaluation-periods 2 \
  --threshold 80 --comparison-operator GreaterThanThreshold --treat-missing-data missing

# 4. DB 저장 공간이 2 GiB 아래 (가득 차면 쓰기가 모두 실패해요)
put_alarm labbridge-prod-db-storage-low "RDS 남은 저장 공간 2 GiB 미만" \
  --namespace AWS/RDS --metric-name FreeStorageSpace --dimensions "Name=DBInstanceIdentifier,Value=$DB_ID" \
  --statistic Minimum --period 300 --evaluation-periods 1 \
  --threshold 2147483648 --comparison-operator LessThanThreshold --treat-missing-data missing

# 5·6. EC2 안쪽 값은 CloudWatch Agent 가 보내요 (install-cloudwatch-agent.sh).
# 에이전트가 꺼져 값이 안 오면 상태 검사 경보가 아니라 여기선 '데이터 부족'으로 둬요.
put_alarm labbridge-prod-api-disk-high "EC2 디스크(/) 사용률 80% 초과 (가득 차면 DB 연결·로그·업로드가 함께 실패)"   --namespace CWAgent --metric-name disk_used_percent --dimensions "Name=InstanceId,Value=$INSTANCE_ID"   --statistic Maximum --period 300 --evaluation-periods 1   --threshold 80 --comparison-operator GreaterThanThreshold --treat-missing-data missing

put_alarm labbridge-prod-api-memory-high "EC2 메모리 사용률 90% 초과 10분 (t4g.small 상향 검토)"   --namespace CWAgent --metric-name mem_used_percent --dimensions "Name=InstanceId,Value=$INSTANCE_ID"   --statistic Average --period 300 --evaluation-periods 2   --threshold 90 --comparison-operator GreaterThanThreshold --treat-missing-data missing

log "완료: 경보 6개 → $TOPIC_NAME"
