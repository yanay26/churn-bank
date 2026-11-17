# Таблицы базы данных: пользователи и история запусков
from datetime import datetime
from typing import Optional

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


# Общий родитель для всех таблиц
class Base(DeclarativeBase):
    pass


# Пользователи. Пароль хранится только в виде хеша
class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default="analyst")  # analyst или admin
    is_active: Mapped[bool] = mapped_column(default=True)  # False = доступ отключён
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)

    runs: Mapped[list["Run"]] = relationship(back_populates="user")


# История запусков: прогнозы из интерфейса и обучения из консоли.
# Полный список клиентов лежит в папке runs/run_00001 и т.д.
class Run(Base):
    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)
    kind: Mapped[str] = mapped_column(String(16), default="прогноз")  # прогноз или обучение
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))  # пусто = запуск из консоли
    file_name: Mapped[Optional[str]] = mapped_column(String(255))
    model_name: Mapped[Optional[str]] = mapped_column(String(64))
    n_clients: Mapped[int] = mapped_column(default=0)
    n_high: Mapped[int] = mapped_column(default=0)      # клиентов высокого риска
    expected_churn: Mapped[float] = mapped_column(default=0.0)  # ожидаемое число ушедших
    pr_auc: Mapped[Optional[float]] = mapped_column()   # только для обучения
    result_dir: Mapped[Optional[str]] = mapped_column(String(500))

    user: Mapped[Optional["User"]] = relationship(back_populates="runs")