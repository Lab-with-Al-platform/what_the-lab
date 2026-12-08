"""infra/monitoring/create-alarms.sh 를 가짜 aws 로 확인해요. (실제 AWS 없이)

- 서버가 멈추거나 DB 가 꽉 차면 사람이 사이트에 들어가 보기 전에 메일로 알려 줘야 해요.
- EC2·RDS 번호는 코드에 적지 않고 이름(Name 태그)과 계정의 RDS 목록에서 찾아요. (공개 저장소)
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "infra" / "monitoring" / "create-alarms.sh"
TOPIC_ARN = "arn:aws:sns:ap-northeast-2:123456789012:labbridge-prod-alerts"
ALARMS = ["labbridge-prod-api-status-check", "labbridge-prod-api-cpu-credit-low",
          "labbridge-prod-db-cpu-high", "labbridge-prod-db-storage-low",
          "labbridge-prod-api-disk-high", "labbridge-prod-api-memory-high"]

# 가짜 aws: 받은 명령을 기록하고, 찾기 명령에는 테스트가 정한 값을 돌려줘요.
FAKE_AWS = r"""#!/usr/bin/env bash
echo "aws $*" >> "$FAKE_LOG"
case "$1 $2" in
  "ec2 describe-instances") printf '%s\n' "$FAKE_INSTANCES" ;;
  "rds describe-db-instances") printf '%s\n' "$FAKE_DBS" ;;
  "sns create-topic") echo "$FAKE_TOPIC" ;;
esac
"""


def find_bash() -> str | None:
    """Windows 에서는 WSL bash 가 아니라 Git Bash 를 써요."""
    git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
    if os.name == "nt":
        return str(git_bash) if git_bash.exists() else None
    return shutil.which("bash")


BASH = find_bash()
pytestmark = pytest.mark.skipif(BASH is None, reason="bash 가 없어요")


def run_script(tmp_path: Path, **env_extra: str) -> tuple[int, list[str], str]:
    """가짜 aws 로 경보 스크립트를 실행하고 (종료 코드, 명령 목록, 출력)을 돌려줘요."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    aws = bin_dir / "aws"
    aws.write_text(FAKE_AWS, encoding="utf-8", newline="\n")
    aws.chmod(0o755)
    log = tmp_path / "calls.log"
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
           "FAKE_LOG": str(log), "FAKE_INSTANCES": "i-0abc123", "FAKE_DBS": "labbridge-db",
           "FAKE_TOPIC": TOPIC_ARN, **env_extra}
    env.pop("INSTANCE_ID", None)
    env.pop("DB_ID", None)
    env.update(env_extra)
    # 실패(종료 코드 1)도 테스트할 값이라 check=False 로 직접 확인해요.
    result = subprocess.run([BASH, str(SCRIPT)], check=False, cwd=tmp_path, env=env,
                            capture_output=True, text=True, encoding="utf-8", timeout=60)
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return result.returncode, calls, result.stdout + result.stderr


def alarm_call(calls: list[str], name: str) -> str:
    """이름이 name 인 put-metric-alarm 명령을 찾아요."""
    return next(c for c in calls if "put-metric-alarm" in c and f"--alarm-name {name} " in c)


def test_creates_all_alarms_that_mail_on_alarm_and_ok(tmp_path):
    code, calls, out = run_script(tmp_path)
    assert code == 0, out
    for name in ALARMS:
        call = alarm_call(calls, name)
        assert f"--alarm-actions {TOPIC_ARN}" in call and f"--ok-actions {TOPIC_ARN}" in call
        assert "--region ap-northeast-2" in call


def test_alarms_point_at_found_instance_and_db(tmp_path):
    code, calls, out = run_script(tmp_path)
    assert code == 0, out
    assert "Name=tag:Name,Values=labbridge-app" in next(c for c in calls if "describe-instances" in c)
    assert "Name=InstanceId,Value=i-0abc123" in alarm_call(calls, "labbridge-prod-api-status-check")
    assert "Name=DBInstanceIdentifier,Value=labbridge-db" in alarm_call(calls, "labbridge-prod-db-storage-low")


def test_stopped_server_counts_as_problem(tmp_path):
    """서버가 꺼지면 상태 값이 안 들어와요. 그것도 경보로 봐야 해요."""
    code, calls, out = run_script(tmp_path)
    assert code == 0, out
    assert "--treat-missing-data breaching" in alarm_call(calls, "labbridge-prod-api-status-check")


def test_subscribes_email_only_when_given(tmp_path):
    code, calls, _ = run_script(tmp_path)
    assert code == 0 and not any("sns subscribe" in c for c in calls)
    code, calls, out = run_script(tmp_path / "again", ALERT_EMAIL="ops@example.com")
    assert code == 0, out
    assert "--notification-endpoint ops@example.com" in next(c for c in calls if "sns subscribe" in c)


@pytest.mark.parametrize("instances", ["", "i-0abc123\ti-0def456"])
def test_stops_before_creating_anything_when_instance_is_unclear(tmp_path, instances):
    code, calls, out = run_script(tmp_path, FAKE_INSTANCES=instances)
    assert code == 1
    assert "EC2" in out
    assert not any("create-topic" in c or "put-metric-alarm" in c for c in calls)


def test_stops_when_several_dbs_and_no_db_id(tmp_path):
    code, calls, out = run_script(tmp_path, FAKE_DBS="db-a\tdb-b")
    assert code == 1
    assert "DB_ID" in out
    assert not any("put-metric-alarm" in c for c in calls)


def test_script_has_no_account_or_resource_ids():
    """공개 저장소라 계정 번호·인스턴스 번호를 적지 않아요."""
    text = SCRIPT.read_text(encoding="utf-8")
    assert not re.search(r"\d{12}", text)
    assert not re.search(r"i-0[0-9a-f]{8,}", text)
    assert text.startswith("#!/usr/bin/env bash\n") and "set -euo pipefail" in text


def test_disk_and_memory_alarms_read_agent_metrics_of_found_instance(tmp_path):
    """에이전트 설정의 이름·차원과 경보가 같아야 값이 연결돼요. (다르면 경보가 영원히 '데이터 부족')"""
    code, calls, out = run_script(tmp_path)
    assert code == 0, out
    disk = alarm_call(calls, "labbridge-prod-api-disk-high")
    memory = alarm_call(calls, "labbridge-prod-api-memory-high")
    for call, metric in [(disk, "disk_used_percent"), (memory, "mem_used_percent")]:
        assert "--namespace CWAgent" in call and f"--metric-name {metric}" in call
        assert "--dimensions Name=InstanceId,Value=i-0abc123 " in call
