# Операции с базой: пользователи и запуски
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from churn.db.models import Run, User
from churn.db.security import hash_password, verify_password

ROLES = ("analyst", "admin")
MIN_PASSWORD_LEN = 8


# Создаёт пользователя после проверок: логин не пустой, роль допустимая, пароль не короче 8, логин свободен
def create_user(session: Session, username: str, password: str, role: str = "analyst") -> User:
    username = username.strip()
    if not username:
        raise ValueError("Пустой логин")
    if role not in ROLES:
        raise ValueError(f"Роль должна быть одной из: {', '.join(ROLES)}")
    if len(password) < MIN_PASSWORD_LEN:
        raise ValueError(f"Пароль должен быть не короче {MIN_PASSWORD_LEN} символов")
    if get_user(session, username):
        raise ValueError(f"Пользователь «{username}» уже существует")
    user = User(username=username, password_hash=hash_password(password), role=role)
    session.add(user)
    session.flush()
    return user


# Находит пользователя по логину, если его нет, вернёт None
def get_user(session: Session, username: str) -> Optional[User]:
    return session.scalar(select(User).where(User.username == username))


# Проверяет логин и пароль. Вернёт пользователя, если всё верно и он не отключён, иначе None
def authenticate(session: Session, username: str, password: str) -> Optional[User]:
    user = get_user(session, username)
    if user and user.is_active and verify_password(password, user.password_hash):
        return user
    return None


def list_users(session: Session) -> list[User]:
    return list(session.scalars(select(User).order_by(User.id)))


# Записывает запуск в историю. user=None: запуск из консоли (обучение модели)
def add_run(session: Session, user: Optional[User], kind: str, file_name: str, model_name: str,
            n_clients: int = 0, n_high: int = 0, expected_churn: float = 0.0, pr_auc: Optional[float] = None) -> Run:
    run = Run(
        kind=kind, user_id=user.id if user else None, file_name=file_name, model_name=model_name,
        n_clients=n_clients, n_high=n_high, expected_churn=expected_churn, pr_auc=pr_auc,
    )
    session.add(run)
    session.flush()
    return run


# Список запусков, сначала новые. Аналитик видит свои прогнозы и все обучения, администратор всё
def list_runs(session: Session, user: User, limit: int = 50) -> list[Run]:
    query = select(Run).order_by(Run.id.desc()).limit(limit)
    if user.role != "admin":
        query = query.where((Run.user_id == user.id) | (Run.kind == "обучение"))
    return list(session.scalars(query))


def get_run(session: Session, run_id: int) -> Optional[Run]:
    return session.get(Run, run_id)