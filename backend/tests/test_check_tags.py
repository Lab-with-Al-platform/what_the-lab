"""infra/tags/check-tags.sh 를 가짜 aws 로 확인해요. (실제 AWS 없이)

- 태그 5개 중 하나라도 빠진 자원을 찾아 알려 주고, 빠진 게 있으면 종료 코드 1 이에요.
- 읽기 전용이라 태그를 바꾸는 명령(tag-resources)은 절대 부르지 않아요.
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


def run_check(tmp_path: Path, seoul: str, virginia: str = "") -> tuple[int, list[str], str]:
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
    result = subprocess.run([BASH, str(SCRIPT)], check=False, cwd=tmp_path, env=env,
                            capture_output=True, text=True, encoding="utf-8", timeout=60)
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return result.returncode, calls, result.stdout + result.stderr


def test_all_tagged_passes(tmp_path):
    seoul = f"arn:aws:rds:ap-northeast-2:111:db:labbridge-db\\t{FULL}\\n"
    code, calls, out = run_check(tmp_path, seoul)
    assert code == 0, out
    assert "자원 1개 중 태그가 빠진 자원 0개" in out


def test_reports_missing_keys_and_suggests_component(tmp_path):
    seoul = ("arn:aws:ec2:ap-northeast-2:111:instance/i-0abc\\tProject,Name\\n"
             f"arn:aws:rds:ap-northeast-2:111:db:labbridge-db\\t{FULL}\\n")
    virginia = "arn:aws:cloudfront::111:distribution/E123\\tProject,Environment\\n"
    code, _, out = run_check(tmp_path, seoul, virginia)
    assert code == 1
    assert "빠짐 [ap-northeast-2] Environment Component Owner ManagedBy" in out
    assert "추천 Component=api" in out
    assert "빠짐 [us-east-1] Component Owner ManagedBy" in out
    assert "추천 Component=frontend" in out
    assert "자원 3개 중 태그가 빠진 자원 2개" in out


def test_resource_with_no_tags_lists_all_five(tmp_path):
    code, _, out = run_check(tmp_path, "arn:aws:s3:::labbridge-backup-apne2\\t\\n")
    assert code == 1
    assert "Project Environment Component Owner ManagedBy" in out
    assert "추천 Component=backup" in out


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
