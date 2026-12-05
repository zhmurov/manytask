"""Issue short-lived credentials for one task in one registered run."""

from itsdangerous import BadData, URLSafeTimedSerializer

_TOKEN_SALT = "manytask/submission-report/v1"
_TOKEN_MAX_AGE_SECONDS = 20 * 60


def issue_submission_report_token(secret: str | bytes, course_name: str, run_id: int, task_name: str) -> str:
    if not secret:
        raise ValueError("A signing secret is required")
    serializer = URLSafeTimedSerializer(secret, salt=_TOKEN_SALT)
    return serializer.dumps([course_name, run_id, task_name])


def verify_submission_report_token(
    secret: str | bytes, token: str, course_name: str, run_id: int, task_name: str
) -> bool:
    if not secret or not token:
        return False
    serializer = URLSafeTimedSerializer(secret, salt=_TOKEN_SALT)
    try:
        scope = serializer.loads(token, max_age=_TOKEN_MAX_AGE_SECONDS)
    except BadData:
        return False
    return bool(scope == [course_name, run_id, task_name])
