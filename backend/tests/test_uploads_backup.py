"""infra/backup/backup-uploads.sh 를 가짜 docker·aws 로 확인해요. (실제 AWS 없이)

- 회원 업로드 파일(포트폴리오 PDF·프로필 사진)은 EC2 디스크의 Docker 볼륨에만 있어요.
  서버가 망가지면 사라지니까 매일 S3 backup 버킷의 prod/uploads/ 로 복사해요.
- 볼륨 위치는 이름을 짐작하지 않고, 실행 중인 backend 컨테이너에서 /app/uploads 가 연결된 곳을 물어봐요.
- --delete 로 S3 를 서버와 똑같이 맞춰요. 버킷 버전 관리를 켜 두어 지워진 파일도 30일 동안 되살릴 수 있어요.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "infra" / "backup" / "backup-uploads.sh"
SERVICE = ROOT / "infra" / "backup" / "labbridge-uploads-backup.service"
TIMER = ROOT / "infra" / "backup" / "labbridge-uploads-backup.timer"

# 가짜 docker: inspect 에는 업로드 볼륨 위치를 돌려줘요. (FAKE_NO_MOUNT=1 이면 빈 값)
FAKE_DOCKER = r"""#!/usr/bin/env bash
echo "docker $*" >> "$FAKE_LOG"
case "$*" in
  inspect*) [ "${FAKE_NO_MOUNT:-0}" = "1" ] || echo "$FAKE_UPLOAD_DIR" ;;
esac
"""

# 가짜 aws: 받은 명령을 기록해요. FAKE_AWS_FAIL=1 이면 실패해요.
FAKE_AWS = r"""#!/usr/bin/env bash
echo "aws $*" >> "$FAKE_LOG"
[ "${FAKE_AWS_FAIL:-0}" != "1" ] || { echo "AccessDenied" >&2; exit 1; }
"""


def find_bash() -> str | None:
    """Windows 에서는 WSL bash 가 아니라 Git Bash 를 써요."""
    git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
    if os.name == "nt":
        return str(git_bash) if git_bash.exists() else None
    return shutil.which("bash")


BASH = find_bash()
pytestmark = pytest.mark.skipif(BASH is None, reason="bash 가 없어요")


def run_backup(tmp_path: Path, **fake: str) -> tuple[int, list[str], str]:
    """가짜 docker·aws 로 백업 스크립트를 실행하고 (종료 코드, 명령 목록, 출력)을 돌려줘요."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, body in (("docker", FAKE_DOCKER), ("aws", FAKE_AWS)):
        tool = bin_dir / name
        tool.write_text(body, encoding="utf-8", newline="\n")
        tool.chmod(0o755)
    uploads = tmp_path / "volume" / "_data"
    (uploads / "portfolios").mkdir(parents=True, exist_ok=True)
    (uploads / "portfolios" / "a.pdf").write_text("pdf", encoding="utf-8")
    log = tmp_path / "calls.log"
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "FAKE_LOG": str(log), "FAKE_UPLOAD_DIR": str(uploads),
        **fake,
    }
    # 실패(종료 코드 1)도 테스트할 값이라 check=False 로 직접 확인해요.
    result = subprocess.run([BASH, str(SCRIPT)], check=False, cwd=tmp_path, env=env,
                            capture_output=True, text=True, encoding="utf-8", timeout=60)
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return result.returncode, calls, result.stdout + result.stderr


def test_finds_upload_volume_from_running_backend(tmp_path):
    code, calls, out = run_backup(tmp_path)
    assert code == 0, out
    inspect = next(c for c in calls if c.startswith("docker inspect"))
    assert "labbridge-prod-backend" in inspect
    assert "/app/uploads" in inspect


def test_syncs_to_backup_bucket_prod_uploads_with_delete(tmp_path):
    code, calls, out = run_backup(tmp_path)
    assert code == 0, out
    sync = next(c for c in calls if c.startswith("aws s3 sync"))
    assert "s3://labbridge-backup-apne2/prod/uploads/" in sync
    assert "--delete" in sync
    assert "--dryrun" not in sync
    assert "파일 1개" in out


def test_dry_run_only_shows_what_would_change(tmp_path):
    code, calls, out = run_backup(tmp_path, DRY_RUN="1")
    assert code == 0, out
    sync = next(c for c in calls if c.startswith("aws s3 sync"))
    assert "--dryrun" in sync


def test_missing_mount_stops_before_touching_s3(tmp_path):
    """backend 가 꺼져 있거나 볼륨을 못 찾으면, 빈 폴더로 S3 를 지우는 일이 없게 멈춰요."""
    code, calls, out = run_backup(tmp_path, FAKE_NO_MOUNT="1")
    assert code == 1
    assert not any(c.startswith("aws") for c in calls)
    assert "업로드 폴더를 찾지 못했어요" in out


def test_s3_failure_is_reported(tmp_path):
    code, _, out = run_backup(tmp_path, FAKE_AWS_FAIL="1")
    assert code == 1
    assert "S3 백업 실패" in out


def test_systemd_timer_runs_daily_and_catches_up():
    timer = TIMER.read_text(encoding="utf-8")
    assert "OnCalendar=*-*-* 18:30:00" in timer  # UTC 18:30 = 한국 03:30 (사용자가 적은 시간)
    assert "Persistent=true" in timer
    service = SERVICE.read_text(encoding="utf-8")
    assert "Type=oneshot" in service
    assert "User=root" in service  # Docker 볼륨 폴더는 root 만 읽을 수 있어요
    assert "ExecStart=/opt/labbridge/infra/backup/backup-uploads.sh" in service
