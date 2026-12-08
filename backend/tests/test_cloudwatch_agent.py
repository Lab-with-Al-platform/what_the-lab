"""infra/monitoring 의 CloudWatch Agent 설정과 설치 스크립트를 확인해요. (실제 서버 없이)

- 경보(create-alarms.sh)는 CWAgent 의 disk_used_percent·mem_used_percent 를 InstanceId 하나로 찾아요.
- 그래서 에이전트가 host 이름을 빼고(omit_hostname), InstanceId 만으로도 묶어(aggregation) 보내야 해요.
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "infra" / "monitoring" / "cloudwatch-agent.json"
INSTALL = ROOT / "infra" / "monitoring" / "install-cloudwatch-agent.sh"


def load_config() -> dict:
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def test_config_sends_memory_swap_and_root_disk():
    collected = load_config()["metrics"]["metrics_collected"]
    assert collected["mem"]["measurement"] == ["mem_used_percent"]
    assert collected["swap"]["measurement"] == ["swap_used_percent"]
    assert collected["disk"]["measurement"] == ["used_percent"]
    assert collected["disk"]["resources"] == ["/"]


def test_metrics_can_be_found_by_instance_id_only():
    config = load_config()
    assert config["agent"]["omit_hostname"] is True
    assert config["metrics"]["namespace"] == "CWAgent"
    assert config["metrics"]["append_dimensions"] == {"InstanceId": "${aws:InstanceId}"}
    assert ["InstanceId"] in config["metrics"]["aggregation_dimensions"]


def test_install_script_is_safe_to_rerun():
    text = INSTALL.read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash\n") and "set -euo pipefail" in text
    assert "dnf install -y amazon-cloudwatch-agent" in text
    assert "-a fetch-config -m ec2 -s" in text
    assert 'id -u' in text  # root 가 아니면 멈춰요
