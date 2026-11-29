# Подключение к базе данных
import json
import os
import shutil
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from churn.config import ROOT  # при импорте config читается файл .env
from churn.db.models import Base


# Адрес базы из CHURN_DB_URL в .env, а если он не задан, то файл data/churn.db (SQLite)
def get_db_url() -> str:
    return os.getenv("CHURN_DB_URL") or f"sqlite:///{ROOT / 'data' / 'churn.db'}"


# Подключение к базе, создаётся один раз и дальше переиспользуется
@lru_cache
def get_engine():
    url = get_db_url()
    if url.startswith("sqlite:///") and not url.startswith("sqlite:////"):
        url = f"sqlite:///{ROOT / url.removeprefix('sqlite:///')}"  # относительный путь считаем от корня проекта
    (ROOT / "data").mkdir(exist_ok=True)
    return create_engine(url)


# ---------- Перенос старой базы (таблицы users и runs) на новую структуру ----------
# Выполняется сам один раз, если в базе ещё есть таблица runs. Перед переносом
# файл базы копируется в data/churn_before_migration.db

def _backup_sqlite(engine) -> None:
    path = engine.url.database
    if engine.url.get_backend_name() == "sqlite" and path and os.path.exists(path):
        copy = os.path.join(os.path.dirname(path), "churn_before_migration.db")
        if not os.path.exists(copy):
            shutil.copy2(path, copy)
            print(f"Резервная копия базы: {copy}")


# Сведения о действующей модели из models/report.json (если файл есть)
def _report() -> dict:
    path = ROOT / "models" / "report.json"
    if not path.exists():
        return {}
    r = json.loads(path.read_text(encoding="utf-8"))
    m = r.get("metrics", {})
    return {"balancing": r.get("balancing"), "threshold": r.get("threshold"),
            "pr_auc": m.get("pr_auc"), "roc_auc": m.get("roc_auc")}


def _migrate(engine) -> None:
    from churn.db.crud import ROLE_DESCRIPTIONS

    _backup_sqlite(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP INDEX IF EXISTS ix_users_username"))
        conn.execute(text("ALTER TABLE users RENAME TO users_old"))
        conn.execute(text("ALTER TABLE runs RENAME TO runs_old"))
        Base.metadata.create_all(conn)

        # роли
        for name, description in ROLE_DESCRIPTIONS.items():
            conn.execute(text("INSERT INTO roles (name, description) VALUES (:n, :d)"), {"n": name, "d": description})
        role_id = dict(conn.execute(text("SELECT name, id FROM roles")).all())

        # пользователи: строка роли заменяется ссылкой на роль
        users = conn.execute(text("SELECT * FROM users_old")).mappings().all()
        for u in users:
            conn.execute(text(
                "INSERT INTO users (id, role_id, username, password_hash, is_active, created_at) "
                "VALUES (:id, :role_id, :username, :password_hash, :is_active, :created_at)"),
                {"id": u["id"], "role_id": role_id.get(u["role"], role_id["analyst"]), "username": u["username"],
                 "password_hash": u["password_hash"], "is_active": u["is_active"], "created_at": u["created_at"]})
        admin_id = next((u["id"] for u in users if u["role"] == "admin"), users[0]["id"] if users else None)

        runs = conn.execute(text("SELECT * FROM runs_old ORDER BY id")).mappings().all()

        # записи об обучении становятся моделями, последняя из них действующая
        trainings = [r for r in runs if r["kind"] == "обучение"]
        models = []  # (дата обучения, id модели)
        for i, r in enumerate(trainings):
            last = i == len(trainings) - 1
            extra = _report() if last else {}
            res = conn.execute(text(
                "INSERT INTO models (trained_at, algorithm, balancing, threshold, pr_auc, roc_auc, is_active) "
                "VALUES (:t, :a, :b, :th, :pr, :roc, :act)"),
                {"t": r["created_at"], "a": r["model_name"] or "неизвестно", "b": extra.get("balancing"),
                 "th": extra.get("threshold"), "pr": extra.get("pr_auc", r["pr_auc"]),
                 "roc": extra.get("roc_auc"), "act": last})
            models.append((str(r["created_at"]), res.lastrowid))

        # прогнозы сохраняют свои номера, поэтому папки runs/run_00001 и т.д. остаются на месте.
        # Модель прогноза: последняя обученная до него
        for r in runs:
            if r["kind"] != "прогноз":
                continue
            model_id = None
            for trained_at, mid in models:
                if trained_at <= str(r["created_at"]):
                    model_id = mid
            conn.execute(text(
                "INSERT INTO forecasts (id, user_id, model_id, created_at, file_name, n_clients, n_high, expected_churn) "
                "VALUES (:id, :u, :m, :c, :f, :n, :h, :e)"),
                {"id": r["id"], "u": r["user_id"] or admin_id, "m": model_id, "c": r["created_at"],
                 "f": r["file_name"] or "", "n": r["n_clients"], "h": r["n_high"], "e": r["expected_churn"]})
            if r.get("published"):
                conn.execute(text("INSERT INTO publications (forecast_id, user_id, published_at) VALUES (:f, :u, :t)"),
                             {"f": r["id"], "u": r.get("published_by_id") or r["user_id"] or admin_id,
                              "t": r.get("published_at") or r["created_at"]})

        conn.execute(text("DROP TABLE runs_old"))
        conn.execute(text("DROP TABLE users_old"))
    print(f"База перенесена: пользователей {len(users)}, моделей {len(trainings)}, "
          f"прогнозов {sum(r['kind'] == 'прогноз' for r in runs)}")


# Создаёт таблицы, если их ещё нет, переносит старую базу и записывает роли.
# Выполняется один раз за запуск программы
@lru_cache
def init_db() -> None:
    engine = get_engine()
    tables = set(inspect(engine).get_table_names())
    if "runs" in tables and "forecasts" not in tables:
        _migrate(engine)
    Base.metadata.create_all(engine)
    from churn.db.crud import ensure_roles
    with sessionmaker(bind=engine)() as session:
        ensure_roles(session)
        session.commit()


# Сессия работы с базой: если всё прошло хорошо, изменения сохраняются, при ошибке откатываются
@contextmanager
def session_scope():
    init_db()
    session = sessionmaker(bind=get_engine(), expire_on_commit=False)()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()