# Операции с базой: роли, пользователи, модели, прогнозы и публикация
from datetime import datetime
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from churn.db.models import Forecast, Model, Publication, Role, User
from churn.db.security import hash_password, verify_password

# Роли системы и их описания (записываются в таблицу roles при первом запуске)
ROLE_DESCRIPTIONS = {
    "analyst": "Загружает данные, строит прогнозы и публикует их для менеджеров",
    "manager": "Работает с опубликованными прогнозами и выгружает списки клиентов",
    "admin": "Управляет пользователями, видит все прогнозы, обучает модель",
}
ROLES = tuple(ROLE_DESCRIPTIONS)
MIN_PASSWORD_LEN = 8


# Ошибка прав: действие этому пользователю не разрешено
class AccessError(Exception):
    pass


def check_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LEN:
        raise ValueError(f"Пароль должен быть не короче {MIN_PASSWORD_LEN} символов")


# ---------- Роли ----------

# Создаёт недостающие роли. Вызывается при подключении к базе
def ensure_roles(session: Session) -> None:
    have = set(session.scalars(select(Role.name)))
    for name, description in ROLE_DESCRIPTIONS.items():
        if name not in have:
            session.add(Role(name=name, description=description))
    session.flush()


def list_roles(session: Session) -> list[Role]:
    return list(session.scalars(select(Role).order_by(Role.id)))


# Роль по названию. Если такой нет, ошибка с перечнем допустимых
def get_role(session: Session, name: str) -> Role:
    role = session.scalar(select(Role).where(Role.name == name))
    if role is None:
        raise ValueError(f"Роль должна быть одной из: {', '.join(ROLES)}")
    return role


# ---------- Пользователи ----------

# Создаёт пользователя после проверок: логин не пустой, роль допустимая, пароль не короче 8, логин свободен
def create_user(session: Session, username: str, password: str, role: str = "analyst") -> User:
    username = username.strip()
    if not username:
        raise ValueError("Пустой логин")
    role_obj = get_role(session, role)
    check_password(password)
    if get_user(session, username):
        raise ValueError(f"Пользователь «{username}» уже существует")
    user = User(username=username, password_hash=hash_password(password), role_ref=role_obj)
    session.add(user)
    session.flush()
    return user


# Находит пользователя по логину, если его нет, вернёт None
def get_user(session: Session, username: str) -> Optional[User]:
    return session.scalar(select(User).where(User.username == username))


def get_user_by_id(session: Session, user_id: int) -> Optional[User]:
    return session.get(User, user_id)


# Проверяет логин и пароль. Вернёт пользователя, если всё верно и он не отключён, иначе None
def authenticate(session: Session, username: str, password: str) -> Optional[User]:
    user = get_user(session, username)
    if user and user.is_active and verify_password(password, user.password_hash):
        return user
    return None


def list_users(session: Session) -> list[User]:
    return list(session.scalars(select(User).order_by(User.id)))


# Изменение пользователя администратором: роль, доступ, пароль.
# Себя отключить или лишить роли администратора нельзя, чтобы в системе всегда оставался администратор
def update_user(session: Session, admin: User, user: User, role: Optional[str] = None,
                is_active: Optional[bool] = None, password: Optional[str] = None) -> User:
    if user.id == admin.id and ((role and role != "admin") or is_active is False):
        raise ValueError("Нельзя отключить себя или снять с себя роль администратора")
    # администраторов назначают и меняют только на сервере (команда set-role)
    if user.role == "admin" and user.id != admin.id:
        raise AccessError("Учётную запись администратора можно изменить только на сервере")
    if role == "admin" and user.role != "admin":
        raise AccessError("Роль администратора назначается только на сервере")
    if role is not None:
        user.role_ref = get_role(session, role)
    if is_active is not None:
        user.is_active = is_active
    if password is not None:
        check_password(password)
        user.password_hash = hash_password(password)
    session.flush()
    return user


# Смена роли из консоли на сервере, без ограничений интерфейса
def set_role(session: Session, username: str, role: str) -> User:
    user = get_user(session, username)
    if user is None:
        raise ValueError(f"Пользователь «{username}» не найден")
    user.role_ref = get_role(session, role)
    session.flush()
    return user


# ---------- Модели ----------

# Записывает новую обученную модель и делает её действующей, прежняя перестаёт быть действующей
def add_model(session: Session, algorithm: str, balancing: Optional[str], threshold: Optional[float],
              pr_auc: Optional[float], roc_auc: Optional[float], trained_at: Optional[datetime] = None) -> Model:
    session.execute(update(Model).values(is_active=False))
    model = Model(algorithm=algorithm, balancing=balancing, threshold=threshold, pr_auc=pr_auc,
                  roc_auc=roc_auc, trained_at=trained_at or datetime.now(), is_active=True)
    session.add(model)
    session.flush()
    return model


def active_model(session: Session) -> Optional[Model]:
    return session.scalar(select(Model).where(Model.is_active.is_(True)))


def list_models(session: Session) -> list[Model]:
    return list(session.scalars(select(Model).order_by(Model.id.desc())))


# ---------- Прогнозы ----------

# Записывает итоги прогноза. Прогноз строится действующей моделью
def add_forecast(session: Session, user: User, file_name: str, n_clients: int, n_high: int,
                 expected_churn: float) -> Forecast:
    model = active_model(session)
    forecast = Forecast(user_id=user.id, model_id=model.id if model else None, file_name=file_name,
                        n_clients=n_clients, n_high=n_high, expected_churn=expected_churn)
    session.add(forecast)
    session.flush()
    return forecast


# Список прогнозов, сначала новые.
# Администратор видит все, аналитик свои, менеджер только опубликованные
def list_forecasts(session: Session, user: User, limit: int = 50) -> list[Forecast]:
    query = select(Forecast).order_by(Forecast.id.desc()).limit(limit)
    if user.role == "manager":
        query = query.join(Publication)
    elif user.role != "admin":
        query = query.where(Forecast.user_id == user.id)
    return list(session.scalars(query).unique())


def get_forecast(session: Session, forecast_id: int) -> Optional[Forecast]:
    return session.get(Forecast, forecast_id)


# Можно ли пользователю открыть результаты прогноза
def can_view(user: User, forecast: Forecast) -> bool:
    if user.role == "admin":
        return True
    if user.role == "manager":
        return forecast.published
    return forecast.user_id == user.id


# Можно ли пользователю публиковать прогноз и снимать его с публикации
def can_publish(user: User, forecast: Forecast) -> bool:
    return user.role == "admin" or (user.role == "analyst" and forecast.user_id == user.id)


# Публикует прогноз для менеджеров (publish=True) или снимает с публикации (publish=False).
# Публикация хранится отдельной записью: кто и когда опубликовал. Сами результаты прогноза не меняются
def set_published(session: Session, user: User, forecast: Forecast, publish: bool) -> Forecast:
    if not can_publish(user, forecast):
        raise AccessError("Публиковать можно только свои прогнозы")
    if publish and forecast.publication is None:
        forecast.publication = Publication(user=user, published_at=datetime.now())
    elif not publish:
        forecast.publication = None
    session.flush()
    return forecast