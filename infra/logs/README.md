# 접근 기록 버킷 (`labbridge-logs-apne2`)

CloudFront 로 들어온 요청 기록(누가·언제·어떤 주소·어떤 응답)을 모아요. 장애나 이상한 요청을 "언제부터·어디로" 좁혀 볼 때 써요.
경로 규칙은 팀 공유 문서 6-3 (`<데이터 종류>/`)을 따라요.

| 경로 | 담는 것 | 보관 |
|---|---|---|
| `cloudfront/` | CloudFront 표준 로그 (w3c, `.gz`) | **90일** 뒤 삭제 (수명 주기 `expire-cloudfront-90d`) |
| `s3-access/` | (나중에) S3 서버 접근 기록 | 같은 규칙으로 추가 |

## 버킷 설정 (2026-12-08, 콘솔)

| 설정 | 값 | 이유 |
|---|---|---|
| 리전 | 서울 | |
| 객체 소유권 | **ACL 활성화 · 버킷 소유자 선호** | 레거시 CloudFront 로그는 ACL 로 파일을 써 넣어요. 버킷 소유자 선호라 우리가 파일 주인이 돼요 |
| 퍼블릭 액세스 | 모두 차단 | ACL 을 켜도 외부 공개는 막혀요 |
| 버전 관리 | 끔 | 로그는 덮어쓰지 않아요. 90일 만료가 바로 삭제가 돼요 |
| 암호화 | SSE-S3 | 레거시 CloudFront 로그는 SSE-KMS 를 지원하지 않아요 |
| 태그 | `Component=monitoring`, `Owner=infra` (+ 공통 3개) | [태그 규칙](../tags/README.md) |

## CloudFront 연결

CloudFront → 배포 → **로깅** 탭 → 액세스 로그 대상 **추가 → Amazon S3(레거시)**

- 버킷: 목록에서 `labbridge-logs-apne2` 선택 (`labbridge-logs-apne2.s3.amazonaws.com` 으로 들어가요)
- 접두사: `cloudfront/`
- 쿠키 기록 안 함 (레거시 기본값)

**왜 레거시인가**: 새 방식(v2, CloudWatch Logs 전달)은 us-east-1 에서 설정돼요. 조직 SCP 가 서울 밖 리전 작업을 막아서 쓸 수 없어요 (태그도 같은 이유로 막혔어요, [태그 README](../tags/README.md)). 레거시는 CloudFront 자체 설정이라 막히지 않아요.

"연결된 실시간 액세스 로그" 는 Kinesis 로 보내는 **다른 유료 기능**이라 꺼 둬요.

## 보는 법

```bash
aws s3 ls s3://labbridge-logs-apne2/cloudfront/ | tail          # 최근 파일
aws s3 cp s3://labbridge-logs-apne2/cloudfront/<파일>.gz - | gunzip | head
```

- 파일은 몇 분~1시간 늦게 쌓여요. 칸 순서는 파일 맨 위 `#Fields:` 줄에 있어요 (`date time x-edge-location ... c-ip ... cs-uri-stem sc-status ...`).
- 많이 볼 때는 Athena 로 표를 만들어 SQL 로 볼 수 있어요 (조회한 양만큼 요금).

## 개인정보

- 기록에 **방문자 IP** 가 남아요. 그래서 90일만 보관하고, `LabBridge-Developers` 는 파일을 내려받지 못하게 막아요 ([`labbridge-developer-guardrails`](../iam/labbridge-developer-guardrails.json) 의 `DenyReadingVisitorAccessLogs`).
- 쿠키는 기록하지 않아요 (로그인 정보가 남지 않게).
