# 서버 보안 패치 자동화 (Patch Manager)

API 서버(EC2 `labbridge-app`, Amazon Linux 2023)에 보안 패치를 **매주 자동으로** 깔아요.
사람이 `dnf upgrade` 를 잊어도 알려진 취약점이 오래 남지 않게 하는 것이 목표예요.

| 항목 | 값 |
|---|---|
| 방식 | Systems Manager **상태 관리자(State Manager) 연결** + 문서 `AWS-RunPatchBaseline` |
| 연결 이름 | `labbridge-weekly-patch-install` |
| 일정 | `cron(0 19 ? * SAT *)` → **매주 일요일 04:00 (KST)** |
| 동작 | `Operation=Install`, `RebootOption=RebootIfNeeded` |
| 기준(baseline) | AWS 기본 Amazon Linux 2023 기준 (따로 만들지 않음) |
| 대상 | 인스턴스 수동 선택 `labbridge-app` (1대) |
| 속도 제어 | 동시성 1, 오류 임계값 1 |
| 출력 | S3 저장 안 함 (콘솔 실행 내역으로 확인) |

- 시간은 **UTC 기준**이에요. 토 19:00 UTC = 일 04:00 KST.
- 일요일 새벽은 사용자가 가장 적고, RDS 자동 백업(03:30) 바로 뒤예요.
- "다음 지정된 cron 간격에만 연결 적용" 을 켜 두어서, 만든 즉시 설치가 돌지 않아요.

## 왜 Quick Setup(패치 정책)을 쓰지 않았나

Quick Setup 은 편하지만 인스턴스 역할에 `AmazonSSMManagedInstanceCore` 를 다시 붙일 수 있어요.
이 관리형 정책에는 `ssm:GetParameter(s)` 가 들어 있어서, 우리가 일부러 막아 둔 Parameter Store 읽기 범위가 넓어져요.
그래서 역할은 그대로 두고 연결 하나만 직접 만들었어요.

필요한 권한은 이미 인라인 정책 `labbridge-ec2-ssm-agent` 에 있어요.
- `ssm:GetDeployablePatchSnapshotForInstance`: 기준 받아오기
- `ssm:PutComplianceItems`, `ssm:PutInventory`: 결과 보고
- `ssm:ListInstanceAssociations`, `ssm:UpdateInstanceAssociationStatus`: 연결 실행

## 만들 때 한 순서 (2026-12-09)

1. **스캔만 먼저**: Run Command → `AWS-RunPatchBaseline`, `Operation=Scan`, `RebootOption=NoReboot`.
   - 결과: 누락 0, 실패 0, **설치 후 재부팅 대기 9개** (docker, containerd, git, postgresql17 등).
   - `PatchWindows` 단계가 "건너뜀" 으로 나오는 건 정상이에요 (Linux 서버라서).
2. **서버에서 확인** (Session Manager):
   ```bash
   sudo systemctl is-enabled docker   # enabled 여야 재부팅 후 컨테이너가 다시 켜져요
   uptime
   sudo dnf needs-restarting -r       # 핵심 부품(커널 등)이 바뀌었는지
   ```
   - Patch Manager 는 "부팅 뒤 설치된 패키지" 를 모두 재부팅 대기로 봐요. `needs-restarting` 은 핵심 부품만 봐요. 그래서 둘의 답이 달랐어요.
3. **재부팅 리허설**: EC2 콘솔 → 인스턴스 재부팅 → 다시 접속해서
   ```bash
   sudo docker ps --format "table {{.Names}}\t{{.Status}}"
   ```
   - backend, nginx, discord-bot 3개가 모두 `Up` (healthy) 으로 스스로 돌아왔어요.
   - `docker-compose.prod.yml` 의 `restart: unless-stopped` 덕분이에요.
4. **다시 스캔** → 재부팅 대기 0, **규정 준수**.
5. **연결 생성**: 상태 관리자 → 연결 생성 (위 표의 값).

## 확인하는 법

- 상태 관리자 → `labbridge-weekly-patch-install` → **실행 내역**: 매주 "성공" 인지 봐요.
- 패치 관리자 → **규정 준수 보고**: `labbridge-app` 이 "규정 준수" 인지 봐요.
- 패치 뒤 재부팅이 있었다면, 아침에 사이트·디스코드 봇이 정상인지 한 번 봐요.
  `api-status-check` 알람이 울리지 않았다면 서버는 정상으로 돌아온 거예요.

## 멈추거나 되돌리기

| 상황 | 방법 |
|---|---|
| 이번 주만 건너뛰기 (발표·시연 주간 등) | 연결 **편집** → 일정을 다른 요일로 잠깐 바꾸고, 끝나면 원래대로 |
| 자동 패치를 완전히 끄기 | 연결 **삭제** (서버·패키지에는 영향 없음) |
| 패치 뒤 서비스가 안 뜸 | Session Manager 로 접속 → `sudo docker ps -a` 와 `sudo journalctl -u docker -n 100` 확인 → 필요하면 `/opt/labbridge` 에서 compose 로 다시 올리기 |
| 특정 패키지가 문제 | 해당 패키지만 `sudo dnf downgrade <패키지>` 후, 기준에서 제외할지 팀과 정하기 |

## 나중에 할 일

- **전용 실행 역할**: 지금은 Association Dispatch Role 을 비워 두어 서비스 연결 역할 `AWSServiceRoleForAmazonSSM` 을 써요. 콘솔 안내대로 이 방식은 점차 없어질 예정이라, 그때 전용 IAM 역할을 만들어 지정해요.
- **첫 자동 실행 확인**: 2026-12-13(일) 04:00 실행 결과를 아침에 확인해요.
- 서버가 2대 이상이 되면 수동 선택 대신 **태그**(`Component=api`)로 대상을 고르고, 동시성을 1로 두어 한 대씩 패치해요.
