"""소속 인증 메일 보내기 (SMTP). 받는 주소와 인증번호는 저장하지도 로그에 남기지도 않아요."""

import smtplib
import ssl
from email.message import EmailMessage

from app.config import SMTP_FROM, SMTP_HOST, SMTP_PASSWORD, SMTP_PORT, SMTP_USER

TIMEOUT_SECONDS = 10


def mail_ready() -> bool:
    """메일 서버 설정이 모두 있는지 확인합니다."""
    return bool(SMTP_HOST and SMTP_USER and SMTP_PASSWORD)


def send_verification_code(to_email: str, code: str, valid_minutes: int) -> None:
    """인증번호 한 통을 보냅니다. 실패하면 smtplib.SMTPException 또는 OSError가 납니다."""
    message = EmailMessage()
    message["Subject"] = "[LabBridges] 소속 인증번호"
    message["From"] = SMTP_FROM or SMTP_USER
    message["To"] = to_email
    message.set_content(
        f"LabBridges 소속 인증번호는 {code} 입니다.\n"
        f"{valid_minutes}분 안에 입력해 주세요.\n\n"
        "요청한 적이 없다면 이 메일은 무시해 주세요."
    )
    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=TIMEOUT_SECONDS) as server:
        server.starttls(context=ssl.create_default_context())  # 비밀번호를 보내기 전에 암호화해요
        server.login(SMTP_USER, SMTP_PASSWORD)
        server.send_message(message)
