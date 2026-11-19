# Сервер FastAPI: вход, прогноз, клиенты, объяснения, «О модели», история
# Запуск: uvicorn churn.api.main:app --reload
# Интерфейс: http://127.0.0.1:8000   Проверка API: http://127.0.0.1:8000/docs
import json
from functools import lru_cache

import pandas as pd
from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from churn.api.deps import create_access_token, get_current_user, get_db
from churn.config import ROOT, load_config, resolve_path
from churn.core.scoring import explain_client, load_bundle
from churn.core.service import display_table, load_run, run_forecast
from churn.db import crud
from churn.db.models import Run, User
from churn.domain.schema import SchemaError, read_table

app = FastAPI(title="Прогноз оттока клиентов банка")
cfg = load_config()


# Обученная модель читается с диска один раз, поэтому после переобучения сервер нужно перезапустить
@lru_cache
def get_bundle() -> dict:
    try:
        return load_bundle(cfg)
    except FileNotFoundError as e:
        raise HTTPException(503, str(e))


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


# Данные для страницы «О модели» (их сохранила команда train)
@app.get("/model")
def model_info(user: User = Depends(get_current_user)):
    path = resolve_path(cfg, "models") / "report.json"
    if not path.exists():
        raise HTTPException(503, "Модель ещё не обучена: выполните python -m churn.cli train")
    report = json.loads(path.read_text(encoding="utf-8"))
    report["feature_names"] = cfg["feature_names"]
    return report


# Новый прогноз: файл -> проверка -> прогноз -> сохранение -> запись в историю
@app.post("/runs")
def create_run(file: UploadFile = File(...), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        raw = read_table(file.file, file.filename)
        result = run_forecast(raw, file.filename, get_bundle(), cfg, db, user)
    except (SchemaError, ValueError) as e:
        raise HTTPException(422, str(e))
    db.commit()  # запись в историю сохраняем сразу, до ответа
    return result


@app.get("/runs")
def history(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return [
        {"id": r.id, "created_at": r.created_at.strftime("%d.%m.%Y %H:%M"), "kind": r.kind,
         "username": r.user.username if r.user else "консоль", "file_name": r.file_name,
         "model_name": r.model_name, "n_clients": r.n_clients, "n_high": r.n_high,
         "expected_churn": r.expected_churn, "pr_auc": r.pr_auc, "can_open": r.kind == "прогноз"}
        for r in crud.list_runs(db, user)
    ]


# Запуск по номеру. Чужой прогноз может открыть только администратор
def own_run(db: Session, run_id: int, user: User) -> Run:
    run = crud.get_run(db, run_id)
    if run is None or run.kind != "прогноз" or not run.result_dir:
        raise HTTPException(404, "Запуск не найден")
    if user.role != "admin" and run.user_id != user.id:
        raise HTTPException(403, "Это запуск другого пользователя")
    return run


# Данные запуска держим в памяти (несколько последних), чтобы фильтры и страницы работали быстро
@lru_cache(maxsize=4)
def run_data(result_dir: str) -> dict:
    return load_run(result_dir)[1]


@app.get("/runs/{run_id}")
def open_run(run_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    payload, _ = load_run(own_run(db, run_id, user).result_dir)
    return payload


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


@app.get("/runs/{run_id}/clients")
def clients(run_id: int, risk_group: str | None = None, factor: str | None = None, q: str | None = None,
            sort: str = "priority", page: int = 1, page_size: int = 10,
            user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    scored = run_data(own_run(db, run_id, user).result_dir)["scored"]
    part = filter_clients(scored, risk_group, factor, q, sort)
    page, page_size = max(page, 1), min(max(page_size, 1), 100)
    rows = part.iloc[(page - 1) * page_size: page * page_size]
    return {
        "total": len(part),
        "factors": sorted(f for f in scored["main_factor"].unique() if f != "—"),  # варианты для фильтра
        "rows": [{"client_id": i, "probability": float(r["probability"]), "risk_group": r["risk_group"],
                  "value": r["value"], "main_factor": r["main_factor"]} for i, r in rows.iterrows()],
    }


@app.get("/runs/{run_id}/clients/{client_id}")
def explain(run_id: int, client_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    data = run_data(own_run(db, run_id, user).result_dir)
    if client_id not in data["scored"].index:
        raise HTTPException(404, "Клиент не найден в этом запуске")
    return explain_client(client_id, data["scored"], data["sv"], data["df"], get_bundle(), cfg)


# Скачать список клиентов (с теми же фильтрами, что в таблице)
@app.get("/runs/{run_id}/download")
def download(run_id: int, risk_group: str | None = None, factor: str | None = None, q: str | None = None,
             sort: str = "priority", user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    run = own_run(db, run_id, user)
    part = filter_clients(run_data(run.result_dir)["scored"], risk_group, factor, q, sort)
    csv = display_table(part).to_csv(encoding="utf-8-sig").encode("utf-8-sig")
    return Response(csv, media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="clients_run_{run.id}.csv"'})


# Интерфейс (папка frontend). Подключается последним, чтобы не перекрывать адреса API выше
app.mount("/", StaticFiles(directory=ROOT / "frontend", html=True), name="frontend")