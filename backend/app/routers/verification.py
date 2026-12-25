"""연구회원 소속 인증: 기관 찾기 → 인증번호 보내기 → 인증번호 확인 → (필요하면) 기관명 입력.

- 기관 목록에 있으면 기관명을 자동으로 채웁니다.
- 목록에 없지만 학교·연구기관 도메인(ac.kr, re.kr, .edu 등)이면 먼저 인증하고,
  인증이 끝난 뒤 기관명을 직접 입력받습니다. (institution_source='manual' → 관리자 확인 대상)

인증번호는 SMTP 설정이 있으면 메일로 보냅니다(app/mailer.py).
APP_ENV=development 일 때는 메일 설정이 없어도 되고, 인증번호를 응답에 담아 화면에 보여 줍니다.
"""
import logging
import re
import secrets
import smtplib
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import institution_store, mailer, user_store
from app.config import APP_ENV
from app.db import get_connection, transaction
from app.security import get_current_user_id

router = APIRouter(prefix="/api/v1/verification", tags=["verification"])

CODE_VALID_SECONDS = 5 * 60
MAX_NAME_LENGTH = 100  # researcher_profile.institution_name 길이와 같게
NOT_ACADEMIC_MESSAGE = "학교·연구기관 이메일(ac.kr, re.kr, edu)만 사용할 수 있어요"

# 메일 남용(폭탄)과 번호 맞히기를 막는 제한
RESEND_WAIT_SECONDS = 60
MAX_SENDS_PER_HOUR = 5
MAX_WRONG_TRIES = 5
# 주소 하나만 받아요. 쉼표·줄바꿈이 섞이면 다른 사람에게도 메일이 갈 수 있어요.
EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")

logger = logging.getLogger(__name__)

# 보낸 인증번호를 잠깐 기억해 둡니다. {user_id: {"code", "institution_name", "source", "expires_at"}}
# 서버를 껐다 켜면 사라지지만, 5분짜리 임시 값이라 괜찮습니다. 이메일 주소는 저장하지 않습니다.
_pending_codes: dict[int, dict] = {}
_send_times: dict[int, list[float]] = {}  # {user_id: 최근 1시간에 보낸 시각}
_send_lock = threading.Lock()


class SendCodeRequest(BaseModel):
    email: str


class ConfirmCodeRequest(BaseModel):
    code: str


class InstitutionNameRequest(BaseModel):
    institution_name: str


@router.get("/institution")
def lookup_institution(email: str) -> dict:
    """① 이메일 칸에서 커서가 나가면 호출.

    - institution_name: 목록에서 찾은 기관명 (없으면 null)
    - manual_allowed: 목록에 없지만 학교·연구기관 도메인이라 인증은 할 수 있는지
    """
    institution_name, source = decide_institution(email)
    return {"institution_name": institution_name, "manual_allowed": source == "manual"}


@router.post("/email/send")
def send_code(body: SendCodeRequest, user_id: int = Depends(get_current_user_id)) -> dict:
    """② [인증번호 받기]·[다시 보내기]. 부를 때마다 새 6자리 번호를 만듭니다."""
    reject_if_expert(user_id)
    email = body.email.strip()
    institution_name, source = decide_institution(email)
    code = f"{secrets.randbelow(1_000_000):06d}"  # 000000~999999, 예측하기 어려운 난수
    deliver_code(user_id, email, code)  # 못 보냈으면 여기서 멈춰서 이전 번호가 그대로 남아요
    _pending_codes[user_id] = {  # 다시 보내면 이전 번호는 덮어써져서 더 이상 쓸 수 없습니다.
        "code": code,
        "institution_name": institution_name,
        "source": source,
        "expires_at": time.time() + CODE_VALID_SECONDS,
    }
    response = {"institution_name": institution_name, "expires_in": CODE_VALID_SECONDS}
    if APP_ENV == "development":
        response["dev_code"] = code  # 개발 중에만 화면에 보여 줄 번호
    return response


@router.post("/email/confirm")
def confirm_code(body: ConfirmCodeRequest, user_id: int = Depends(get_current_user_id)) -> dict:
    """③ [인증하기]. 번호가 맞으면 연구회원 정보를 저장합니다.

    institution_name이 null이면 화면은 기관명 입력 단계를 보여 줍니다.
    """
    pending = _pending_codes.get(user_id)
    if pending is None or time.time() > pending["expires_at"]:
        raise HTTPException(status_code=400, detail="인증 시간이 지났어요. 다시 보내 주세요")
    check_entered_code(_pending_codes, user_id, body.code)

    save_verified_researcher(user_id, pending["institution_name"], pending["source"])
    del _pending_codes[user_id]  # 다 쓴 번호는 바로 지웁니다.
    return {"institution_name": pending["institution_name"], "next": "/signup/researcher/info"}


@router.post("/institution-name")
def save_institution_name(body: InstitutionNameRequest, user_id: int = Depends(get_current_user_id)) -> dict:
    """④ 인증은 끝났는데 목록에 없던 기관일 때, 기관명을 직접 저장합니다."""
    name = body.institution_name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="학교·기관 이름을 입력해 주세요")
    if len(name) > MAX_NAME_LENGTH:
        raise HTTPException(status_code=400, detail=f"기관 이름은 {MAX_NAME_LENGTH}자 이내로 입력해 주세요")
    with get_connection() as conn, conn.cursor() as cursor:
        # 목록에서 자동으로 정해진 기관명(source='list')은 바꿀 수 없게, manual인 경우만 고칩니다.
        cursor.execute(
            """
            SELECT 1 FROM researcher_profile
            WHERE user_id = %s AND is_verified = TRUE AND institution_source = 'manual'
            """,
            (user_id,),
        )
        if cursor.fetchone() is None:
            raise HTTPException(status_code=409, detail="기관명을 직접 입력할 수 없는 상태예요")
        cursor.execute("UPDATE researcher_profile SET institution_name = %s WHERE user_id = %s", (name, user_id))

    return {"institution_name": name, "next": "/signup/researcher/info"}

# ---------- 프로필 설정 > [기관 바꾸기] (이미 가입한 연구회원의 재인증) ----------
# 가입 때와 같은 인증번호 방식이지만, 가입 단계(signup_step)는 건드리지 않아요.
# 인증을 다 마치기 전까지는 지금 기관이 그대로 유지돼요.
_pending_changes: dict[int, dict] = {}  # {user_id: {"code", "institution_name", "source", "expires_at", "confirmed"}}


@router.post("/change/send")
def send_change_code(body: SendCodeRequest, user_id: int = Depends(get_current_user_id)) -> dict:
    """① 새 기관 이메일로 인증번호 보내기 (다시 보내기도 같은 주소)"""
    require_done_researcher(user_id)
    email = body.email.strip()
    institution_name, source = decide_institution(email)
    code = f"{secrets.randbelow(1_000_000):06d}"
    deliver_code(user_id, email, code)
    _pending_changes[user_id] = {
        "code": code,
        "institution_name": institution_name,
        "source": source,
        "expires_at": time.time() + CODE_VALID_SECONDS,
        "confirmed": False,
    }
    response = {"institution_name": institution_name, "expires_in": CODE_VALID_SECONDS}
    if APP_ENV == "development":
        response["dev_code"] = code
    return response


@router.post("/change/confirm")
def confirm_change_code(body: ConfirmCodeRequest, user_id: int = Depends(get_current_user_id)) -> dict:
    """② 인증번호 확인. 목록에 있는 기관이면 바로 바꾸고, 목록에 없으면 기관명 입력(③)으로 넘어가요."""
    pending = _pending_changes.get(user_id)
    if pending is None or time.time() > pending["expires_at"]:
        raise HTTPException(status_code=400, detail="인증 시간이 지났어요. 다시 보내 주세요")
    check_entered_code(_pending_changes, user_id, body.code)
    if pending["institution_name"] is None:  # 목록에 없는 학교·연구기관: 이름을 받아야 해요
        pending["confirmed"] = True
        pending["expires_at"] = time.time() + CODE_VALID_SECONDS  # 이름 입력할 시간을 다시 5분
        return {"institution_name": None, "needs_name": True}
    apply_institution_change(user_id, pending["institution_name"], pending["source"])
    del _pending_changes[user_id]
    return {"institution_name": pending["institution_name"], "needs_name": False}


@router.post("/change/name")
def save_change_name(body: InstitutionNameRequest, user_id: int = Depends(get_current_user_id)) -> dict:
    """③ (목록에 없던 기관만) 인증을 마친 뒤 기관명을 입력하면 그때 바꿔요."""
    pending = _pending_changes.get(user_id)
    if pending is None or not pending["confirmed"] or time.time() > pending["expires_at"]:
        raise HTTPException(status_code=400, detail="인증을 다시 해 주세요")
    name = body.institution_name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="학교·기관 이름을 입력해 주세요")
    if len(name) > MAX_NAME_LENGTH:
        raise HTTPException(status_code=400, detail=f"기관 이름은 {MAX_NAME_LENGTH}자 이내로 입력해 주세요")
    apply_institution_change(user_id, name, pending["source"])
    del _pending_changes[user_id]
    return {"institution_name": name, "needs_name": False}


def deliver_code(user_id: int, email: str, code: str) -> None:
    """인증번호를 메일로 보냅니다. 보낼 수 없으면 이유를 알려 주고 멈춰요."""
    if not EMAIL_PATTERN.fullmatch(email):
        raise HTTPException(status_code=400, detail="이메일 주소를 확인해 주세요")
    can_mail = mailer.mail_ready()
    if not can_mail and APP_ENV != "development":
        raise HTTPException(status_code=503, detail="지금은 인증 메일을 보낼 수 없어요")

    sent_at = reserve_send(user_id)
    if not can_mail:
        return  # 개발 환경: 화면에 보여 주는 번호를 써요
    try:
        mailer.send_verification_code(email, code, CODE_VALID_SECONDS // 60)
    except (smtplib.SMTPException, OSError) as error:
        _send_times[user_id].remove(sent_at)  # 못 보낸 것은 횟수에서 빼요
        logger.warning("인증 메일 발송 실패: %s", type(error).__name__)  # 주소는 남기지 않아요
        raise HTTPException(status_code=502, detail="메일을 보내지 못했어요. 잠시 후 다시 시도해 주세요") from None


def reserve_send(user_id: int) -> float:
    """보내도 되는지 확인하고 보낸 시각을 남깁니다. 동시에 눌러도 한 번만 통과해요."""
    with _send_lock:
        now = time.time()
        recent = [at for at in _send_times.get(user_id, []) if now - at < 3600]
        if recent and now - recent[-1] < RESEND_WAIT_SECONDS:
            raise HTTPException(status_code=429, detail="방금 보냈어요. 1분 뒤에 다시 시도해 주세요")
        if len(recent) >= MAX_SENDS_PER_HOUR:
            raise HTTPException(status_code=429, detail="인증 메일은 한 시간에 5번까지 보낼 수 있어요")
        _send_times[user_id] = [*recent, now]
    return now


def check_entered_code(pending_codes: dict[int, dict], user_id: int, entered: str) -> None:
    """입력한 번호가 맞는지 확인합니다. 여러 번 틀리면 그 번호는 버려요."""
    pending = pending_codes[user_id]
    if secrets.compare_digest(entered.encode(), pending["code"].encode()):
        return
    pending["wrong_tries"] = pending.get("wrong_tries", 0) + 1
    if pending["wrong_tries"] >= MAX_WRONG_TRIES:
        del pending_codes[user_id]
        raise HTTPException(status_code=400, detail="여러 번 틀렸어요. 인증번호를 다시 받아 주세요")
    raise HTTPException(status_code=400, detail="인증번호가 맞지 않아요")


def require_done_researcher(user_id: int) -> None:
    """가입을 마친 연구회원만 기관을 바꿀 수 있어요."""
    user = user_store.find_by_id(user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="로그인이 필요합니다")
    if user["user_role"] != "researcher" or user["signup_step"] != "done":
        raise HTTPException(status_code=409, detail="가입을 마친 연구회원만 바꿀 수 있어요")


def apply_institution_change(user_id: int, institution_name: str, source: str) -> None:
    """새 기관으로 바꾸고 인증 시각을 새로 남겨요. 학과·직위와 가입 단계는 그대로예요."""
    with get_connection() as conn, conn.cursor() as cursor:
        cursor.execute(
            "UPDATE researcher_profile SET institution_name = %s, institution_source = %s,"
            " is_verified = TRUE, verified_at = now() WHERE user_id = %s",
            (institution_name, source, user_id),
        )


def decide_institution(email: str) -> tuple[str | None, str]:
    """(기관명, 출처). 목록에 있으면 (이름, 'list'), 목록에 없는 학교 도메인이면 (None, 'manual')."""
    if institution_store.is_personal_email(email):
        raise HTTPException(status_code=400, detail="개인 메일로는 인증할 수 없어요")
    listed_name = institution_store.find_institution_name(email)
    if listed_name:
        return listed_name, "list"
    if institution_store.is_academic_email(email):
        return None, "manual"
    raise HTTPException(status_code=400, detail=NOT_ACADEMIC_MESSAGE)


def reject_if_expert(user_id: int) -> None:
    """이미 AI 전문가로 가입한 사람은 연구회원 인증을 할 수 없습니다."""
    user = user_store.find_by_id(user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="로그인이 필요합니다")
    if user["user_role"] == "expert":
        raise HTTPException(status_code=409, detail="AI 전문가로 가입한 계정이에요")


def save_verified_researcher(user_id: int, institution_name: str | None, source: str) -> None:
    """연구회원 정보 저장 + 회원 유형 확정. 둘 중 하나만 저장되면 안 되므로 한 묶음(트랜잭션)으로 처리합니다."""
    with transaction() as cursor:  # 하나라도 실패하면 둘 다 취소
        # 이미 있으면(ON CONFLICT) 새 값(EXCLUDED)으로 바꿉니다.
        cursor.execute(
            """
            INSERT INTO researcher_profile
              (user_id, institution_name, institution_source, is_verified, verified_at)
            VALUES (%s, %s, %s, TRUE, now())
            ON CONFLICT (user_id) DO UPDATE SET
              institution_name = EXCLUDED.institution_name,
              institution_source = EXCLUDED.institution_source,
              is_verified = TRUE,
              verified_at = now()
            """,
            (user_id, institution_name, source),
        )
        cursor.execute(
            "UPDATE users SET user_role = 'researcher', signup_step = 'info' WHERE user_id = %s",
            (user_id,),
        )