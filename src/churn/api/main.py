# Сервер FastAPI: вход, прогноз, клиенты, объяснения, «О модели», история прогнозов, публикация, пользователи
# Запуск: uvicorn churn.api.main:app --reload
# Интерфейс: http://127.0.0.1:8000   Проверка API: http://127.0.0.1:8000/docs
import json
from functools import lru_cache
from typing import Optional

import pandas as pd
from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy.orm import Session

from churn.api.deps import create_access_token, get_current_user, get_db, require_roles
from churn.config import ROOT, load_config, resolve_path
from churn.core.scoring import explain_client, load_bundle
from churn.core.service import display_table, forecast_dir, load_forecast, run_forecast
from churn.db import crud
from churn.db.models import Forecast, User
from churn.domain.schema import SchemaError, read_table

app = FastAPI(title="Прогноз оттока клиентов банка")
cfg = load_config()

# Кто что может делать (подробно в главе 2 ВКР, матрица прав)
analyst_or_admin = require_roles("analyst", "admin")
admin_only = require_roles("admin")


# Обученная модель читается с диска один раз, поэтому после переобучения сервер нужно перезапустить
@lru_cache
def get_bundle() -> dict:
    try:
        return load_bundle(cfg)
    except FileNotFoundError as e:
        raise HTTPException(503, str(e))


def fmt_time(dt) -> Optional[str]:
    return dt.strftime("%d.%m.%Y %H:%M") if dt else None


# ---------- Вход ----------

@app.post("/auth/login")
def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = crud.authenticate(db, form.username, form.password)
    if not user:
        raise HTTPException(401, "Неверный логин или пароль")
    return {"access_token": create_access_token(user.username), "token_type": "bearer",
            "username": user.username, "role": user.role}


@app.get("/auth/me")
def me(user: User = Depends(get_current_user)):
    return {"username": user.username, "role": user.role}


# ---------- О модели (менеджеру недоступно) ----------

# Данные для страницы «О модели» (их сохранила команда train)
@app.get("/model")
def model_info(user: User = Depends(analyst_or_admin)):
    path = resolve_path(cfg, "models") / "report.json"
    if not path.exists():
        raise HTTPException(503, "Модель ещё не обучена: выполните python -m churn.cli train")
    report = json.loads(path.read_text(encoding="utf-8"))
    report["feature_names"] = cfg["feature_names"]
    return report


# Список обученных моделей (их записывает команда train), сначала новые
@app.get("/models")
def models(user: User = Depends(analyst_or_admin), db: Session = Depends(get_db)):
    return [{"id": m.id, "trained_at": fmt_time(m.trained_at), "algorithm": m.algorithm, "balancing": m.balancing,
             "threshold": m.threshold, "pr_auc": m.pr_auc, "roc_auc": m.roc_auc, "is_active": m.is_active}
            for m in crud.list_models(db)]


# ---------- Прогноз и история ----------

# Новый прогноз: файл -> проверка -> прогноз -> сохранение -> запись в историю
@app.post("/forecasts")
def create_forecast(file: UploadFile = File(...), user: User = Depends(analyst_or_admin), db: Session = Depends(get_db)):
    try:
        raw = read_table(file.file, file.filename)
        result = run_forecast(raw, file.filename, get_bundle(), cfg, db, user)
    except (SchemaError, ValueError) as e:
        raise HTTPException(422, str(e))
    db.commit()  # запись в историю сохраняем сразу, до ответа
    return result


# Строка истории: что показываем в таблице
def forecast_row(f: Forecast, user: User) -> dict:
    pub = f.publication
    return {
        "id": f.id, "created_at": fmt_time(f.created_at),
        "username": f.user.username, "file_name": f.file_name,
        "model_name": f.model.algorithm if f.model else None,
        "n_clients": f.n_clients, "n_high": f.n_high, "expected_churn": f.expected_churn,
        "can_open": forecast_dir(cfg, f.id).exists(),
        "published": pub is not None, "published_at": fmt_time(pub.published_at) if pub else None,
        "published_by": pub.user.username if pub else None,
        "can_publish": crud.can_publish(user, f),
    }


@app.get("/forecasts")
def history(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return [forecast_row(f, user) for f in crud.list_forecasts(db, user)]


# Прогноз по номеру с проверкой прав: администратор видит все, аналитик свои, менеджер опубликованные
def allowed_forecast(db: Session, forecast_id: int, user: User) -> Forecast:
    forecast = crud.get_forecast(db, forecast_id)
    if forecast is None or not forecast_dir(cfg, forecast_id).exists():
        raise HTTPException(404, "Прогноз не найден")
    if not crud.can_view(user, forecast):
        raise HTTPException(403, "Нет доступа к этому прогнозу")
    return forecast


# Данные прогноза держим в памяти (несколько последних), чтобы фильтры и страницы работали быстро
@lru_cache(maxsize=4)
def forecast_data(forecast_id: int) -> dict:
    return load_forecast(str(forecast_dir(cfg, forecast_id)))[1]


@app.get("/forecasts/{forecast_id}")
def open_forecast(forecast_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    forecast = allowed_forecast(db, forecast_id, user)
    payload, _ = load_forecast(str(forecast_dir(cfg, forecast_id)))
    payload["info"] = forecast_row(forecast, user)  # дата, автор, кто опубликовал
    return payload


# Публикация для менеджеров и снятие с публикации
@app.post("/forecasts/{forecast_id}/publish")
def publish(forecast_id: int, user: User = Depends(analyst_or_admin), db: Session = Depends(get_db)):
    return change_publication(db, forecast_id, user, True)


@app.post("/forecasts/{forecast_id}/unpublish")
def unpublish(forecast_id: int, user: User = Depends(analyst_or_admin), db: Session = Depends(get_db)):
    return change_publication(db, forecast_id, user, False)


def change_publication(db: Session, forecast_id: int, user: User, publish: bool) -> dict:
    forecast = allowed_forecast(db, forecast_id, user)
    try:
        crud.set_published(db, user, forecast, publish)
    except crud.AccessError as e:
        raise HTTPException(403, str(e))
    return forecast_row(forecast, user)


# Фильтры таблицы клиентов: группа риска, главный фактор, поиск по номеру клиента.
# sort: priority (как посчитано, вероятность × ценность) или probability (по вероятности ухода)
def filter_clients(scored: pd.DataFrame, risk_group=None, factor=None, q=None, sort="priority") -> pd.DataFrame:
    mask = pd.Series(True, index=scored.index)
    if risk_group:
        mask &= scored["risk_group"] == risk_group
    if factor:
        mask &= scored["main_factor"] == factor
    if q:
        mask &= scored.index.astype(str).str.contains(q.strip(), regex=False)
    part = scored[mask]
    if sort == "probability":
        part = part.sort_values("probability", ascending=False)
    return part


@app.get("/forecasts/{forecast_id}/clients")
def clients(forecast_id: int, risk_group: str | None = None, factor: str | None = None, q: str | None = None,
            sort: str = "priority", page: int = 1, page_size: int = 10,
            user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    allowed_forecast(db, forecast_id, user)
    scored = forecast_data(forecast_id)["scored"]
    part = filter_clients(scored, risk_group, factor, q, sort)
    page, page_size = max(page, 1), min(max(page_size, 1), 100)
    rows = part.iloc[(page - 1) * page_size: page * page_size]
    return {
        "total": len(part),
        "factors": sorted(f for f in scored["main_factor"].unique() if f != "—"),  # варианты для фильтра
        "rows": [{"client_id": i, "probability": float(r["probability"]), "risk_group": r["risk_group"],
                  "value": r["value"], "main_factor": r["main_factor"]} for i, r in rows.iterrows()],
    }


@app.get("/forecasts/{forecast_id}/clients/{client_id}")
def explain(forecast_id: int, client_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    allowed_forecast(db, forecast_id, user)
    data = forecast_data(forecast_id)
    if client_id not in data["scored"].index:
        raise HTTPException(404, "Клиент не найден в этом прогнозе")
    return explain_client(client_id, data["scored"], data["sv"], data["df"], get_bundle(), cfg)


# Скачать список клиентов (с теми же фильтрами, что в таблице)
@app.get("/forecasts/{forecast_id}/download")
def download(forecast_id: int, risk_group: str | None = None, factor: str | None = None, q: str | None = None,
             sort: str = "priority", user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    allowed_forecast(db, forecast_id, user)
    part = filter_clients(forecast_data(forecast_id)["scored"], risk_group, factor, q, sort)
    csv = display_table(part).to_csv(encoding="utf-8-sig").encode("utf-8-sig")
    return Response(csv, media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="clients_forecast_{forecast_id}.csv"'})


# ---------- Пользователи (только администратор) ----------

class NewUser(BaseModel):
    username: str
    password: str
    role: str = "analyst"


class UserChange(BaseModel):
    role: Optional[str] = None
    is_active: Optional[bool] = None
    password: Optional[str] = None


def user_row(u: User) -> dict:
    return {"id": u.id, "username": u.username, "role": u.role, "is_active": u.is_active,
            "created_at": fmt_time(u.created_at)}


# Роли и их описания (из таблицы roles) для вкладки «Пользователи»
@app.get("/roles")
def roles(admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    return [{"name": r.name, "description": r.description} for r in crud.list_roles(db)]


@app.get("/users")
def users(admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    return [user_row(u) for u in crud.list_users(db)]


@app.post("/users")
def add_user(data: NewUser, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    if data.role == "admin":
        raise HTTPException(403, "Роль администратора назначается только на сервере")
    try:
        return user_row(crud.create_user(db, data.username, data.password, data.role))
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.patch("/users/{user_id}")
def change_user(user_id: int, data: UserChange, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    user = crud.get_user_by_id(db, user_id)
    if user is None:
        raise HTTPException(404, "Пользователь не найден")
    try:
        return user_row(crud.update_user(db, admin, user, data.role, data.is_active, data.password))
    except crud.AccessError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


# Интерфейс (папка frontend). Подключается последним, чтобы не перекрывать адреса API выше
app.mount("/", StaticFiles(directory=ROOT / "frontend", html=True), name="frontend")