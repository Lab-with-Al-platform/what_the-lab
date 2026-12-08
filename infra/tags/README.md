# 태그 규칙과 점검

모든 AWS 자원에 아래 **키 5개**를 붙여요. 비용 보고서와 오류를 "어느 부분 것인지" 좁혀 보고, 문제가 생기면 누구에게 물을지 알기 위해서예요.

| 키 | 값 | 답해 주는 질문 |
|---|---|---|
| `Project` | `LabBridge` | 우리 프로젝트 것인가 |
| `Environment` | `prod` / `dev` | 운영인가 연습인가 |
| `Component` | 아래 표 | 어느 부분의 비용·오류인가 |
| `Owner` | `infra` / `backend` / `frontend` | 문제가 생기면 누구에게 묻나 |
| `ManagedBy` | `console` / `cli` / `github-actions` | 손으로 만들었나, 스크립트로 만들었나 |

## Component 와 Owner

| Component | 자원 | Owner |
|---|---|---|
| `frontend` | S3 화면 버킷 · CloudFront 배포 | `frontend` |
| `api` | EC2 · EBS · 탄력적 IP · ECR · 로그 그룹 `/labbridge/prod/*` | `backend` |
| `database` | RDS · 파라미터 그룹 · DB 서브넷 그룹 · 로그 그룹 `/aws/rds/*` | `backend` |
| `network` | VPC · 서브넷 · 보안 그룹 · 인터넷 게이트웨이 · 라우팅 테이블 | `infra` |
| `dns` | Route 53 호스팅 영역 · ACM 인증서 | `infra` |
| `cicd` | GitHub 배포 역할 · OIDC 공급자 | `infra` |
| `monitoring` | CloudWatch 경보 · SNS 주제 · 로그 버킷 | `infra` |
| `backup` | 백업 버킷 | `infra` |
| `iam` | IAM 정책 · 사용자 (그룹은 태그 미지원) | `infra` |

- 스크립트로 만든 자원(`create-alarms.sh`)은 `ManagedBy=cli` 로 이미 붙어 있어요.
- RDS 스냅샷은 "스냅샷으로 태그 복사" 가 켜져 있으면 DB 태그를 따라가요.

## 1. 점검 → 계획 → 채우기 (CloudShell)

```bash
curl -fsSLO https://raw.githubusercontent.com/Lab-with-Al-platform/what_the-lab/main/infra/tags/check-tags.sh
bash check-tags.sh                 # 점검만 (읽기 전용)
MODE=plan bash check-tags.sh       # 무엇을 붙일지 보기 (읽기 전용)
MODE=apply bash check-tags.sh      # 빠진 키만 붙이기
bash check-tags.sh                 # 다시 점검 → 0개 확인
```

- **빠진 키만** 보내요. 이미 있는 값(예: 경보의 `ManagedBy=cli`)은 바꾸지 않아요.
- 값은 위 표대로 정해요: `Project=LabBridge`, `Environment=prod`, `Component`=ARN 모양으로, `Owner`=Component 로, `ManagedBy=console`.
- **RDS 자동 스냅샷**(`snapshot:rds:…`)은 건너뛰어요. DB 태그를 복사해 만들어지고 7일 뒤 사라져요.
- Component 를 정하지 못한 자원(`Component=?`)이나 태그를 못 붙인 자원(`실패`)은 Tag Editor 에서 직접 붙여요.
- **한 번도 태그가 붙지 않은 자원은 이 점검에 안 나와요** (AWS 태그 API 의 한계). 아래 Tag Editor 로 한 번 더 봐요.

### us-east-1 자원은 서비스 자체 명령으로

조직 SCP 가 서울 밖 리전 작업을 막아서, `us-east-1` 자원(CloudFront·ACM·IAM OIDC)은 `MODE=apply` 가 `AccessDenied ... service control policy` 로 실패해요. SCP 는 바꾸지 않고, 각 서비스의 태그 명령으로 붙여요 (2026-12-08 이 방법으로 성공).

```bash
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
CF_TAGS='Items=[{Key=Environment,Value=prod},{Key=Component,Value=frontend},{Key=Owner,Value=frontend},{Key=ManagedBy,Value=console}]'
aws cloudfront tag-resource --resource "arn:aws:cloudfront::$ACCOUNT:distribution/<배포 ID>" --tags "$CF_TAGS"
aws cloudfront tag-resource --resource "arn:aws:cloudfront::$ACCOUNT:function/labbridge-url-rewrite" --tags "$CF_TAGS"
aws iam tag-open-id-connect-provider \
  --open-id-connect-provider-arn "arn:aws:iam::$ACCOUNT:oidc-provider/token.actions.githubusercontent.com" \
  --tags Key=Environment,Value=prod Key=Component,Value=cicd Key=Owner,Value=infra Key=ManagedBy,Value=console
aws acm add-tags-to-certificate --region us-east-1 --certificate-arn "<인증서 ARN>" \
  --tags Key=Environment,Value=prod Key=Component,Value=dns Key=Owner,Value=infra Key=ManagedBy,Value=console
```

## 2. Tag Editor 로 보완 (콘솔)

1. **Resource Groups & Tag Editor → Tag Editor**
2. 리전: `ap-northeast-2`, `us-east-1` · 리소스 유형: **All supported resource types** · **태그가 없는 리소스 포함** → **리소스 검색**
3. 기본 VPC 처럼 우리가 안 쓰는 것은 건너뛰고, 같은 Component 끼리 체크 → **선택한 리소스의 태그 관리** → 키 5개 → 저장

## 3. 비용 할당 태그 (관리 계정, 한 번만)

**Billing → 비용 할당 태그** 에서 `Project`, `Environment`, `Component`, `Owner` 를 **활성화**해야 Cost Explorer 에서 태그별로 나눠 볼 수 있어요. 활성화한 날부터만 집계돼요 (지난 비용은 안 나뉘어요).
