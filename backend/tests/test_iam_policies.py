"""infra/iam 의 사람용 IAM 정책 JSON 이 의도대로 막는지 확인해요. (AWS 없이 파일만 읽어요)"""

import json
import re
from pathlib import Path

IAM_DIR = Path(__file__).resolve().parents[2] / "infra" / "iam"


def load_policy(name: str) -> dict:
    """정책 파일을 읽어요. JSON 문법이 틀리면 여기서 실패해요."""
    return json.loads((IAM_DIR / name).read_text(encoding="utf-8"))


def statement(policy: dict, sid: str) -> dict:
    """Sid 로 문장 하나를 찾아요."""
    for item in policy["Statement"]:
        if item["Sid"] == sid:
            return item
    raise AssertionError(f"{sid} 문장이 없어요")


def test_policies_have_no_account_id():
    """공개 저장소라 계정 번호(12자리)를 쓰지 않아요."""
    for path in IAM_DIR.glob("*.json"):
        assert not re.search(r"\d{12}", path.read_text(encoding="utf-8")), path.name


def test_mfa_policy_denies_everything_without_mfa_except_setup():
    deny = statement(load_policy("labbridge-require-mfa.json"), "DenyAllExceptListedIfNoMFA")
    assert deny["Effect"] == "Deny"
    assert deny["Condition"] == {"BoolIfExists": {"aws:MultiFactorAuthPresent": "false"}}
    # MFA 등록과 첫 암호 변경은 MFA 없이도 돼야 해요
    assert {"iam:EnableMFADevice", "iam:CreateVirtualMFADevice", "iam:ChangePassword"} <= set(deny["NotAction"])


def test_developers_cannot_read_parameter_values_or_history():
    deny = statement(load_policy("labbridge-developer-guardrails.json"), "DenyReadingLabbridgeParameterValues")
    assert deny["Effect"] == "Deny"
    assert {"ssm:GetParameter", "ssm:GetParameters", "ssm:GetParametersByPath",
            "ssm:GetParameterHistory"} <= set(deny["Action"])
    assert "arn:aws:ssm:*:*:parameter/labbridge/*" in deny["Resource"]


def test_developers_cannot_download_member_files_or_open_shell():
    policy = load_policy("labbridge-developer-guardrails.json")
    backup = statement(policy, "DenyReadingMemberUploadBackups")
    assert backup["Resource"] == "arn:aws:s3:::labbridge-backup-apne2/*"
    shell = statement(policy, "DenyShellOnServers")
    assert {"ssm:StartSession", "ssm:SendCommand"} <= set(shell["Action"])


def test_developers_cannot_download_visitor_access_logs():
    """CloudFront 접근 기록에는 방문자 IP 가 있어요. 개발자는 목록만 보고 내용은 못 받아요."""
    policy = load_policy("labbridge-developer-guardrails.json")
    logs = statement(policy, "DenyReadingVisitorAccessLogs")
    assert logs["Effect"] == "Deny"
    assert logs["Resource"] == "arn:aws:s3:::labbridge-logs-apne2/*"
    assert "s3:GetObject" in logs["Action"]
