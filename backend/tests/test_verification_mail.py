"""소속 인증 메일: 실제 메일·DB 없이 발송 여부와 남용 방지 규칙을 확인해요."""

import smtplib

import pytest
from fastapi.testclient import TestClient

from app import institution_store, mailer, user_store
from app.main import app
from app.routers import verification
from app.security import get_current_user_id

SEND = "/api/v1/verification/email/send"
CONFIRM = "/api/v1/verification/email/confirm"
EMAIL = {"email": "minseo@snu.ac.kr"}


@pytest.fixture
def sent(monkeypatch) -> list[tuple[str, str]]:
    """보낸 메일을 (받는 주소, 인증번호) 목록으로 모아요."""
    outbox: list[tuple[str, str]] = []
    monkeypatch.setattr(mailer, "mail_ready", lambda: True)
    monkeypatch.setattr(mailer, "send_verification_code", lambda to, code, minutes: outbox.append((to, code)))
    monkeypatch.setattr(institution_store, "find_institution_name", lambda email: "서울대학교")
    monkeypatch.setattr(user_store, "find_by_id", lambda user_id: {"user_role": None})
    verification._pending_codes.clear()
    verification._send_times.clear()
    return outbox


@pytest.fixture
def client():
    app.dependency_overrides[get_current_user_id] = lambda: 1
    yield TestClient(app)
    app.dependency_overrides.pop(get_current_user_id, None)


def test_send_mails_the_code_without_showing_it(client, sent):
    response = client.post(SEND, json=EMAIL)

    assert response.status_code == 200
    assert "dev_code" not in response.json()
    assert sent == [("minseo@snu.ac.kr", verification._pending_codes[1]["code"])]


def test_production_without_mail_setting_says_so(client, sent, monkeypatch):
    monkeypatch.setattr(mailer, "mail_ready", lambda: False)

    response = client.post(SEND, json=EMAIL)

    assert response.status_code == 503
    assert 1 not in verification._pending_codes


def test_mail_server_failure_keeps_no_code_and_allows_retry(client, sent, monkeypatch):
    def fail(to, code, minutes):
        raise smtplib.SMTPException("boom")

    monkeypatch.setattr(mailer, "send_verification_code", fail)
    assert client.post(SEND, json=EMAIL).status_code == 502
    assert 1 not in verification._pending_codes

    monkeypatch.setattr(mailer, "send_verification_code", lambda to, code, minutes: None)
    assert client.post(SEND, json=EMAIL).status_code == 200


@pytest.mark.parametrize("address", [
    "victim@gmail.com,x@snu.ac.kr",
    "x@snu.ac.kr\r\nBcc: victim@gmail.com",
    "Name <victim@gmail.com> x@snu.ac.kr",
])
def test_send_accepts_only_one_plain_address(client, sent, address):
    assert client.post(SEND, json={"email": address}).status_code == 400
    assert sent == []


def test_resend_waits_and_hourly_limit(client, sent, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(verification.time, "time", lambda: clock[0])
    assert client.post(SEND, json=EMAIL).status_code == 200
    assert client.post(SEND, json=EMAIL).status_code == 429

    for _ in range(verification.MAX_SENDS_PER_HOUR - 1):
        clock[0] += verification.RESEND_WAIT_SECONDS
        assert client.post(SEND, json=EMAIL).status_code == 200
    clock[0] += verification.RESEND_WAIT_SECONDS
    assert client.post(SEND, json=EMAIL).status_code == 429
    assert len(sent) == verification.MAX_SENDS_PER_HOUR


def test_code_is_dropped_after_too_many_wrong_tries(client, sent, monkeypatch):
    monkeypatch.setattr(verification, "save_verified_researcher", lambda *args: None)
    client.post(SEND, json=EMAIL)
    code = verification._pending_codes[1]["code"]
    wrong = "000000" if code != "000000" else "111111"

    for _ in range(verification.MAX_WRONG_TRIES):
        assert client.post(CONFIRM, json={"code": wrong}).status_code == 400

    assert client.post(CONFIRM, json={"code": code}).status_code == 400


def test_mailer_encrypts_before_login(monkeypatch):
    calls: list = []

    class FakeServer:
        def __init__(self, host, port, timeout):
            calls.append("connect")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context):
            calls.append("starttls")

        def login(self, user, password):
            calls.append("login")

        def send_message(self, message):
            calls.append((message["To"], "123456" in message.get_content()))

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeServer)
    monkeypatch.setattr(mailer, "SMTP_USER", "team@example.com")

    mailer.send_verification_code("minseo@snu.ac.kr", "123456", 5)

    assert calls == ["connect", "starttls", "login", ("minseo@snu.ac.kr", True)]
