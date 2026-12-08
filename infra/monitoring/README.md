# 운영 경보 (CloudWatch → SNS 메일)

서버가 1대라 멈추면 사이트 전체가 멈춰요. 지금까지는 **사람이 들어가 봐야** 알았어요.
문제가 생기면 CloudWatch 경보가 SNS 주제 `labbridge-prod-alerts` 로 메일을 보내요. 풀리면(OK) 한 번 더 와요.

| 경보 | 지표 | 조건 | 받으면 볼 곳 |
|---|---|---|---|
| `labbridge-prod-api-status-check` | EC2 `StatusCheckFailed` | 1 이상 2분 연속, **값이 안 와도 경보** | EC2 → 상태 검사 탭. 시스템 검사 실패면 AWS 쪽, 인스턴스 검사 실패면 재부팅 |
| `labbridge-prod-api-cpu-credit-low` | EC2 `CPUCreditBalance` | 30 미만 15분 | 로그 그룹 `/labbridge/prod/backend` 에서 요청 폭주·무한 반복 |
| `labbridge-prod-db-cpu-high` | RDS `CPUUtilization` | 평균 80% 초과 10분 | RDS → 모니터링, 느린 쿼리 |
| `labbridge-prod-db-storage-low` | RDS `FreeStorageSpace` | 2 GiB 미만 | 저장 공간 늘리기 (콘솔에서 바로, 중단 없음) |

- 경보 10개까지 무료예요. 이름 규칙은 `labbridge-<환경>-<Component>-<무엇>` (태그 규칙과 같아요).
- 디스크·메모리 같은 EC2 **안쪽** 값은 CloudWatch Agent 가 있어야 보여요 (다음 단계).

## 만들기 (CloudShell, 서울 리전, Admins 사용자)

```bash
curl -fsSLO https://raw.githubusercontent.com/<조직>/<저장소>/develop/infra/monitoring/create-alarms.sh
ALERT_EMAIL='받을 메일 주소' bash create-alarms.sh
```

1. 받은 편지함의 **AWS Notification - Subscription Confirmation** 메일에서 **Confirm subscription** 을 눌러요. 누르기 전에는 메일이 오지 않아요.
2. 받는 사람을 늘릴 때는 SNS → 주제 → 구독 생성 (프로토콜 이메일), 또는 `ALERT_EMAIL` 만 바꿔 다시 실행해요.
3. 다시 실행해도 같은 이름은 덮어써요. EC2 를 바꿨다면(새 인스턴스 ID) 다시 실행하면 돼요.

## 시험 (메일이 오는지)

```bash
aws cloudwatch set-alarm-state --region ap-northeast-2 --alarm-name labbridge-prod-db-storage-low \
  --state-value ALARM --state-reason "알림 시험"
```

몇 초 안에 ALARM 메일이 와요. 다음 측정(5분 안)에 실제 값으로 OK 로 돌아오며 OK 메일이 와요.

## 느린 쿼리 로그 (RDS)

`labbridge-prod-db-cpu-high` 경보가 오면 **어떤 SQL 이 느린지** 봐야 해요. 기본 파라미터 그룹은 값을 못 바꿔서, 전용 그룹을 만들어 붙였어요.

| 항목 | 값 | 이유 |
|---|---|---|
| 파라미터 그룹 | `labbridge-prod-pg17` (패밀리 `postgres17`) | 기본 그룹 `default.postgres17` 은 수정 불가 |
| `log_min_duration_statement` | `1000` | 1초(1000ms) 넘는 SQL 만 기록. 0 이면 전부 기록돼 로그 비용이 커져요 |
| `log_parameter_max_length` | `0` | SQL 에 넣은 값(이메일·이름 등)은 로그에 남기지 않아요. 개인정보 보호 |
| 로그 내보내기 | RDS → 수정 → 로그 내보내기 "PostgreSQL 로그" | |
| 로그 그룹 | `/aws/rds/instance/labbridge-db/postgresql` | 보존 **14일** (기본값 "만료 없음" 은 비용이 계속 쌓여요) |

- 파라미터 그룹을 **바꿔 붙이면 재부팅**해야 적용돼요 (1~2분 중단). 구성 탭에서 그룹 옆이 "동기화 중(in-sync)" 이면 적용된 거예요.
- 같은 그룹 안에서 `log_min_duration_statement` 값만 바꾸는 건 재부팅 없이 바로 적용돼요 (dynamic 파라미터).
- 보는 법: CloudWatch → Logs Insights → 위 로그 그룹 선택 후

```
fields @timestamp, @message
| filter @message like /duration:/
| sort @timestamp desc
| limit 50
```
