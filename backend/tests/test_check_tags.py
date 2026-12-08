"""infra/tags/check-tags.sh 를 가짜 aws 로 확인해요. (실제 AWS 없이)

- 태그 5개 중 하나라도 빠진 자원을 찾아 알려 주고, 빠진 게 있으면 종료 코드 1 이에요.
- 기본(check)과 plan 은 읽기 전용이라 tag-resources 를 부르지 않아요. apply 일 때만 빠진 키만 붙여요.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "infra" / "tags" / "check-tags.sh"
FULL = "Project,Environment,Component,Owner,ManagedBy"

# 가짜 aws: 받은 명령을 기록하고, 리전마다 테스트가 정한 "ARN<탭>키들" 줄을 돌려줘요.
FAKE_AWS = r"""#!/usr/bin/env bash
echo "aws $*" >> "$FAKE_LOG"
if [ "$2" = tag-resources ] && [[ "$*" == *"${FAKE_FAIL_ON:-NEVER}"* ]]; then exit 1; fi
case "$*" in
  *"--region ap-northeast-2"*) printf '%b' "$FAKE_SEOUL" ;;
  *"--region us-east-1"*) printf '%b' "$FAKE_VIRGINIA" ;;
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


def run_check(tmp_path: Path, seoul: str, virginia: str = "", mode: str | None = None) -> tuple[int, list[str], str]:
    """가짜 aws 로 점검 스크립트를 실행하고 (종료 코드, 명령 목록, 출력)을 돌려줘요."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    aws = bin_dir / "aws"
    aws.write_text(FAKE_AWS, encoding="utf-8", newline="\n")
    aws.chmod(0o755)
    log = tmp_path / "calls.log"
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
           "FAKE_LOG": str(log), "FAKE_SEOUL": seoul, "FAKE_VIRGINIA": virginia}
    env.pop("REGIONS", None)
    env.pop("MODE", None)
    if mode:
        env["MODE"] = mode
    result = subprocess.run([BASH, str(SCRIPT)], check=False, cwd=tmp_path, env=env,
                            capture_output=True, text=True, encoding="utf-8", timeout=60)
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return result.returncode, calls, result.stdout + result.stderr


def test_all_tagged_passes(tmp_path):
    seoul = f"arn:aws:rds:ap-northeast-2:111:db:labbridge-db\\t{FULL}\\n"
    code, _, out = run_check(tmp_path, seoul)
    assert code == 0, out
    assert "자원 1개 중 태그가 빠진 자원 0개" in out


def test_reports_missing_keys_and_suggests_component(tmp_path):
    seoul = ("arn:aws:ec2:ap-northeast-2:111:instance/i-0abc\\tProject,Name\\n"
             f"arn:aws:rds:ap-northeast-2:111:db:labbridge-db\\t{FULL}\\n")
    virginia = "arn:aws:cloudfront::111:distribution/E123\\tProject,Environment\\n"
    code, _, out = run_check(tmp_path, seoul, virginia)
    assert code == 1
    assert "빠짐 [ap-northeast-2] Environment Component Owner ManagedBy" in out
    assert "Component=api" in out
    assert "빠짐 [us-east-1] Component Owner ManagedBy" in out
    assert "Component=frontend" in out
    assert "자원 3개 중 태그가 빠진 자원 2개" in out
    assert "Component=api  ARN=" in out


def test_resource_with_no_tags_lists_all_five(tmp_path):
    code, _, out = run_check(tmp_path, "arn:aws:s3:::labbridge-backup-apne2\\t\\n")
    assert code == 1
    assert "Project Environment Component Owner ManagedBy" in out
    assert "Component=backup" in out


def test_checks_both_regions_and_never_changes_tags(tmp_path):
    _, calls, _ = run_check(tmp_path, "")
    assert any("--region ap-northeast-2" in c for c in calls)
    assert any("--region us-east-1" in c for c in calls)
    assert all("get-resources" in c for c in calls)
    assert not any("tag-resources" in c or "untag" in c for c in calls)


def test_script_has_no_account_ids():
    text = SCRIPT.read_text(encoding="utf-8")
    assert not re.search(r"\d{12}", text)
    assert text.startswith("#!/usr/bin/env bash\n") and "set -euo pipefail" in text


MIXED = ("arn:aws:ec2:ap-northeast-2:111:instance/i-0abc\\tProject,Name\\n"
         "arn:aws:rds:ap-northeast-2:111:snapshot:rds:labbridge-db-2026-12-01\\tProject\\n"
         "arn:aws:cloudwatch:ap-northeast-2:111:alarm:x\\tProject,Environment,Component,Owner\\n"
         "arn:aws:foo:ap-northeast-2:111:thing/x\\tProject\\n")


def test_plan_shows_values_but_changes_nothing(tmp_path):
    code, calls, out = run_check(tmp_path, MIXED, mode="plan")
    assert code == 1
    assert "붙일 것: Environment=prod,Component=api,Owner=backend,ManagedBy=console" in out
    assert not any("tag-resources" in c for c in calls)


def test_apply_adds_only_missing_keys_and_skips_auto_snapshots(tmp_path):
    code, calls, out = run_check(tmp_path, MIXED, mode="apply")
    assert code == 0, out
    tags = [c for c in calls if "tag-resources" in c]
    assert len(tags) == 2  # 인스턴스, 경보 (스냅샷·모르는 자원은 건너뜀)
    instance = next(c for c in tags if "instance/i-0abc" in c)
    assert "--tags Environment=prod,Component=api,Owner=backend,ManagedBy=console" in instance
    alarm = next(c for c in tags if "alarm:x" in c)
    assert alarm.endswith("--tags ManagedBy=console")  # 이미 있는 Project 등은 보내지 않아요
    assert not any("snapshot:rds" in c for c in tags)
    assert "자동 스냅샷 1개 제외, 직접 정할 자원 1개" in out


def test_unknown_mode_stops(tmp_path):
    code, calls, _ = run_check(tmp_path, MIXED, mode="delete")
    assert code == 2 and calls == []


def test_oidc_provider_is_cicd(tmp_path):
    code, _, out = run_check(tmp_path, "", "arn:aws:iam::111:oidc-provider/token.actions.githubusercontent.com\\tProject\\n", mode="plan")
    assert code == 1  # 빠진 키가 있으니 1
    assert "Component=cicd,Owner=infra" in out


def test_apply_keeps_going_when_one_resource_fails(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_FAIL_ON", "instance/i-0abc")
    code, calls, out = run_check(tmp_path, MIXED, mode="apply")
    assert code == 1
    assert "실패: Tag Editor" in out and "적용 끝 (실패 1개)" in out
    assert any("tag-resources" in c and "alarm:x" in c for c in calls)
