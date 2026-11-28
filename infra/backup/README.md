# 업로드 파일 백업 (S3)

회원이 올린 파일(포트폴리오 PDF·프로필 사진)은 EC2 디스크의 Docker 볼륨(`backend_uploads`)에만 있어요. 서버가 망가지면 함께 사라지니까 **매일 S3 backup 버킷으로 복사**해요.
DB 는 RDS 자동 백업(7일)이 따로 있어요.

| 파일 | 하는 일 |
|---|---|
| `backup-uploads.sh` | backend 컨테이너의 `/app/uploads` 폴더를 찾아 `s3://labbridge-backup-apne2/prod/uploads/` 로 `aws s3 sync --delete` |
| `labbridge-uploads-backup.service` | 위 스크립트를 root 로 한 번 실행 |
| `labbridge-uploads-backup.timer` | 매일 UTC 18:30 (한국 03:30), 꺼져 있던 동안 놓친 실행은 켜질 때 |

## 버킷 (콘솔, 한 번만)

| 설정 | 값 |
|---|---|
| 이름 | `labbridge-backup-apne2` (서울) |
| 퍼블릭 액세스 | 모두 차단 |
| 버전 관리 | **켬** — `--delete` 로 지워지거나 덮어쓴 파일도 이전 버전으로 남아요 |
| 암호화 | SSE-S3 (기본) |
| 수명 주기 규칙 | 접두사 `prod/uploads/` · **이전 버전 30일 뒤 영구 삭제** · 만료된 삭제 마커 정리 |
| 태그 | `Project=LabBridge`, `Environment=prod`, `Component=backup` |

경로 규칙은 `<환경>/<데이터 종류>/` 예요 (팀 공유 문서 6-3). 나중에 DB 덤프는 `prod/rds/…` 처럼 같은 버킷에 둘 수 있어요.

## EC2 역할 권한 (인라인 정책 `labbridge-ec2-backup`)

`prod/uploads/` 아래만 읽고 쓰고 지울 수 있어요. 버킷 설정이나 다른 경로는 건드릴 수 없어요.

## 설치 (EC2, 한 번만)

```bash
sudo cp /opt/labbridge/infra/backup/labbridge-uploads-backup.service /etc/systemd/system/
sudo cp /opt/labbridge/infra/backup/labbridge-uploads-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now labbridge-uploads-backup.timer
```

확인:

```bash
systemctl list-timers labbridge-uploads-backup.timer          # 다음 실행 시각
sudo DRY_RUN=1 /opt/labbridge/infra/backup/backup-uploads.sh   # 연습 (무엇이 올라갈지만)
sudo systemctl start labbridge-uploads-backup.service          # 지금 한 번 백업
journalctl -u labbridge-uploads-backup --since today           # 기록
```

## 되살리기

- **서버 전체를 새로 만들었을 때**: backend 를 띄운 뒤 업로드 볼륨 폴더로 내려받아요.
  ```bash
  dir=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/app/uploads"}}{{.Source}}{{end}}{{end}}' labbridge-prod-backend)
  sudo aws s3 sync s3://labbridge-backup-apne2/prod/uploads/ "$dir/"
  ```
- **파일 하나를 실수로 지웠을 때 (30일 이내)**: S3 콘솔 → 버킷 → `prod/uploads/…` → **버전 표시** → 지우기 전 버전을 내려받아요.

## 문제가 생기면

| 기록에 보이는 말 | 확인할 곳 |
|---|---|
| `업로드 폴더를 찾지 못했어요` | backend 가 켜져 있는지 (`docker ps`). S3 는 건드리지 않았어요 |
| `S3 백업 실패` + `AccessDenied` | EC2 역할의 `labbridge-ec2-backup` 정책 (버킷 이름·접두사) |
