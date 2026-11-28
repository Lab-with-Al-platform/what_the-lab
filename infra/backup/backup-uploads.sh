#!/usr/bin/env bash
# 회원 업로드 파일(포트폴리오 PDF·프로필 사진)을 S3 backup 버킷으로 매일 복사해요.
# 업로드 파일은 EC2 디스크의 Docker 볼륨에만 있어서, 서버가 망가지면 함께 사라지거든요.
# systemd 타이머(labbridge-uploads-backup.timer)가 하루 한 번 실행해요. 사람이 직접 실행해도 돼요.
#
#   sudo /opt/labbridge/infra/backup/backup-uploads.sh            # 실제 백업
#   sudo DRY_RUN=1 /opt/labbridge/infra/backup/backup-uploads.sh  # 연습: 무엇이 바뀔지만 보여 줘요
#
# - 볼륨 위치는 이름을 짐작하지 않고, 실행 중인 backend 컨테이너에 /app/uploads 로 연결된 폴더를 물어봐요.
#   못 찾으면(backend 꺼짐 등) S3 를 건드리지 않고 멈춰요. 빈 폴더로 --delete 해서 백업을 지우는 일이 없게요.
# - --delete 로 S3 를 서버와 똑같이 맞춰요. 버킷 버전 관리를 켜 두어, 지워지거나 덮어쓴 파일도
#   수명 주기 규칙(이전 버전 30일 보관) 동안 되살릴 수 있어요.
# - 경로 규칙: s3://<버킷>/<환경>/<데이터 종류>/  예) s3://labbridge-backup-apne2/prod/uploads/
#
# 필요한 권한 (EC2 역할): s3:ListBucket(prod/uploads/* 접두사만), s3:PutObject·DeleteObject(prod/uploads/*)
#
# 바꿀 수 있는 값 (환경변수):
#   BACKUP_BUCKET      기본 labbridge-backup-apne2
#   BACKUP_PREFIX      기본 prod/uploads
#   BACKEND_CONTAINER  기본 labbridge-prod-backend
#   UPLOAD_MOUNT       기본 /app/uploads (컨테이너 안 업로드 폴더)
#   AWS_REGION         기본 ap-northeast-2
#   DRY_RUN            1이면 연습만 해요
set -euo pipefail

BACKUP_BUCKET="${BACKUP_BUCKET:-labbridge-backup-apne2}"
BACKUP_PREFIX="${BACKUP_PREFIX:-prod/uploads}"
BACKEND_CONTAINER="${BACKEND_CONTAINER:-labbridge-prod-backend}"
UPLOAD_MOUNT="${UPLOAD_MOUNT:-/app/uploads}"
AWS_REGION="${AWS_REGION:-ap-northeast-2}"
DRY_RUN="${DRY_RUN:-0}"

log() { echo "[$(date '+%F %T')] $*"; }
fail() { log "실패: $*"; exit 1; }

# backend 컨테이너에서 업로드 폴더(/app/uploads)가 연결된 서버 쪽 폴더를 찾아요.
find_upload_dir() {
  docker inspect --format \
    "{{range .Mounts}}{{if eq .Destination \"$UPLOAD_MOUNT\"}}{{.Source}}{{end}}{{end}}" \
    "$BACKEND_CONTAINER" 2>/dev/null || true
}

main() {
  local source target extra=() count
  source="$(find_upload_dir)"
  [ -n "$source" ] && [ -d "$source" ] \
    || fail "업로드 폴더를 찾지 못했어요 ($BACKEND_CONTAINER 의 $UPLOAD_MOUNT). backend 가 켜져 있는지 확인해 주세요"

  target="s3://$BACKUP_BUCKET/$BACKUP_PREFIX/"
  if [ "$DRY_RUN" = "1" ]; then extra+=(--dryrun); fi
  count="$(find "$source" -type f | wc -l | tr -d ' ')"
  log "백업 시작: 파일 ${count}개 → $target (연습=$DRY_RUN)"

  aws s3 sync "$source/" "$target" --delete --only-show-errors --region "$AWS_REGION" "${extra[@]}" \
    || fail "S3 백업 실패 (EC2 역할의 backup 버킷 권한·버킷 이름 확인)"

  log "완료: 파일 ${count}개 → $target"
}

main "$@"
