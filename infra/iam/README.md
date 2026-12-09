# 사람 계정 나누기 (IAM 그룹 · 사용자 · MFA)

강사님 피드백 "root / admin / service 를 나눠서 관리"를 LabBridge 계정에 적용한 기준이에요.
프로그램(service)은 이미 **IAM 역할**(EC2 역할, GitHub Actions OIDC 역할)이라 키가 없어요. 이 폴더는 **사람** 몫이에요.

| 구분 | 누가 | 어떻게 들어오나 | 권한 |
|---|---|---|---|
| root | 계정 주인 1명 | 평소 로그인 안 함 | MFA · 액세스 키 없음 · 결제 수단·계정 해지 같은 root 만 되는 일 |
| admin | 인프라 담당 1~2명 | 개인 IAM 사용자 + MFA | 그룹 `LabBridge-Admins` |
| developer | 나머지 팀원 | 개인 IAM 사용자 + MFA | 그룹 `LabBridge-Developers` (보기 위주, 비밀값·회원 파일 못 봄) |
| service | EC2 · GitHub Actions | IAM 역할 (키 없음) | `infra/deploy`, `infra/backup`, `infra/certbot` README 참고 |

## 그룹과 정책

| 그룹 | 붙이는 정책 | 할 수 있는 일 |
|---|---|---|
| `LabBridge-Admins` | `AdministratorAccess` (AWS 관리형) + [`labbridge-require-mfa`](labbridge-require-mfa.json) | 모든 설정. 단 MFA 로 로그인해야 해요 |
| `LabBridge-Developers` | `ReadOnlyAccess` (AWS 관리형) + [`labbridge-require-mfa`](labbridge-require-mfa.json) + [`labbridge-developer-guardrails`](labbridge-developer-guardrails.json) | 콘솔에서 EC2·RDS·로그·CloudFront·비용 화면 **보기** |

- `labbridge-require-mfa`: MFA 없이 로그인하면 **비밀번호 바꾸기와 MFA 등록만** 돼요 (AWS 문서 예시 그대로).
- `labbridge-developer-guardrails`: `ReadOnlyAccess` 는 Parameter Store 값(`ssm:GetParameter*`)과 S3 파일까지 읽을 수 있어요. 그래서 명시적 거부(Deny)로 막아요.

| 막는 것 | 이유 |
|---|---|
| `/labbridge/…` 파라미터 **값**과 변경 이력 | DB 비밀번호·JWT·봇 토큰. 이름 목록(`DescribeParameters`)은 보여요 |
| `labbridge-backup-apne2` 파일 내려받기 | 회원이 올린 포트폴리오·사진 (개인정보) |
| `labbridge-logs-apne2` 파일 내려받기 | CloudFront 접근 기록 (방문자 IP) |
| Session Manager · Run Command · EC2 Instance Connect | 서버 안에 들어가면 `.env.production` 을 볼 수 있어요 |

정책 파일에는 계정 번호를 쓰지 않았어요 (`*`). 이 저장소는 공개예요.

## 태그

정책·사용자에는 다른 자원과 같은 5개 키를 붙여요. **사용자 그룹은 AWS 가 태그를 지원하지 않아요.**
IAM 은 요금이 없어서 비용 보고서용이라기보다 "누가 만든 무엇인지" 찾기 위한 이름표예요.

| 키 | 값 |
|---|---|
| `Project` | `LabBridge` |
| `Environment` | `prod` |
| `Component` | `iam` |
| `Owner` | `infra` |
| `ManagedBy` | `console` |

## 만드는 순서 (콘솔, LabBridge 계정)

1. **IAM → 계정 설정 → 암호 정책**: 최소 14자, 대·소문자·숫자·기호, 재사용 금지 5개.
2. **IAM → 정책 → 정책 생성 → JSON**: 위 JSON 두 개를 그대로 붙여 이름을 파일 이름과 같게.
3. **IAM → 사용자 그룹**: `LabBridge-Admins`, `LabBridge-Developers` 를 만들고 위 표대로 정책을 붙여요.
4. **IAM → 사용자 → 사용자 생성** (팀원마다):
   - 이름은 영문 소문자 (예: `jang`), **콘솔 접근 켬**, 자동 생성 암호, **다음 로그인 때 암호 변경**.
   - **액세스 키는 만들지 않아요.** CLI 가 필요하면 콘솔의 CloudShell 을 써요.
   - 그룹 하나에만 넣어요.
5. 팀원에게 로그인 주소(`https://<계정ID 또는 별칭>.signin.aws.amazon.com/console`)·사용자 이름·임시 암호를 **따로따로** 전해요 (같은 메시지에 다 넣지 않기).
6. 팀원 첫 로그인: 암호 변경 → 오른쪽 위 이름 → **보안 자격 증명 → MFA 디바이스 할당** → 로그아웃 후 다시 로그인.

## 확인

| 시험 | 기대 결과 |
|---|---|
| MFA 등록 전 EC2 화면 열기 | 권한 없음 |
| developer 로 Parameter Store `/labbridge/prod/server/auth/JWT_SECRET` 값 보기 | AccessDenied |
| developer 로 CloudWatch 로그 `/labbridge/prod/backend` 보기 | 보임 |
| developer 로 EC2 → 연결 → Session Manager | 거부 |
| admin 으로 같은 일 | 모두 됨 (MFA 로그인 후) |

## root 잠그기

평소에는 **AWS Builder ID**(Google 로그인 + 패스키 MFA)로 관리 계정에 들어와 `AccountFullAccessRole` 을 받아요. root 는 이것과 별개인 "처음 계정을 만든 이메일" 계정이에요.

2026-11-30 자격 증명 보고서(IAM → 자격 증명 보고서, `<root_account>` 줄) 확인 결과:

| 계정 | `password_enabled` | `mfa_active` | 액세스 키 1·2 | 판단 |
|---|---|---|---|---|
| 관리 계정 | FALSE | FALSE | FALSE | 암호·키가 없어 로그인 수단이 없음 → 잠김 |
| LabBridge(멤버) 계정 | FALSE | FALSE | FALSE | Organizations 로 만든 계정 기본값 → 잠김 |

- root 를 다시 여는 유일한 통로는 **root 이메일의 "암호 찾기"** 예요. 그래서 그 메일 계정(그리고 Builder ID 의 Google 계정)에 **2단계 인증**이 켜져 있어야 해요.
- 누가 root 암호를 만들면 `password_enabled` 가 TRUE 가 돼요. 그때는 바로 root 로 로그인해 MFA 를 등록하고, 이유를 팀에 공유해요.
- 관리 계정의 **IAM → 루트 액세스 관리**는 조직 전체 설정이라 켜지 않았어요 (계정을 관리하는 쪽과 맞춘 뒤 결정).
- 평소에는 개인 IAM 사용자로 들어와요. Builder ID 의 `AccountFullAccessRole` 은 비상용이에요. 그래야 CloudTrail 에 **누가** 했는지 이름이 남아요.

## 사람이 나갈 때

IAM 사용자 → **콘솔 접근 비활성화** → MFA 디바이스 제거 → 그룹에서 빼기 → 사용자 삭제. 그 사람이 알던 비밀값이 있으면 Parameter Store 값도 바꿔요.
