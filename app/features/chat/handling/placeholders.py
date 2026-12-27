import random

ATTENDANCE_PLACEHOLDERS = ("[출석일]", "[연속출석일]")


def has_attendance_placeholders(text: str | None) -> bool:
    if not text:
        return False
    return any(token in text for token in ATTENDANCE_PLACEHOLDERS)


def render_placeholders(
    text: str,
    user_name: str | None = None,
    attendance: dict | None = None,
) -> str:
    rendered = text.replace("[닉네임]", user_name or "시청자")

    if attendance is not None:
        rendered = (
            rendered
            .replace("[출석일]", str(attendance.get("total", 0)))
            .replace("[연속출석일]", str(attendance.get("streak", 0)))
        )

    return rendered


def render_response(
    template: str,
    user_name: str | None = None,
    attendance: dict | None = None,
) -> str:
    """등록된 응답에서 구분자(|)로 나눈 항목 하나를 고른 뒤 치환한다.

    치환보다 먼저 골라야 닉네임에 포함된 |가 구분자로 처리되지 않는다.
    """
    options = [part.strip() for part in template.split("|") if part.strip()]
    return render_placeholders(random.choice(options) if options else template, user_name, attendance)
