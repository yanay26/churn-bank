# Прогноз по файлу: проверка файла -> прогноз -> сохранение -> запись в историю
from __future__ import annotations

import json
from pathlib import Path

import joblib
import pandas as pd
from sqlalchemy.orm import Session

from churn.config import resolve_path
from churn.core.scoring import explain_client, score_clients
from churn.db import crud
from churn.db.models import User
from churn.domain.schema import validate_clients


# Таблица для выгрузки в CSV: русские названия колонок
def display_table(scored: pd.DataFrame) -> pd.DataFrame:
    out = scored[["probability", "risk_group", "value", "main_factor"]].copy()
    out["probability"] = (out["probability"] * 100).round(1)
    out.index.name = "ID клиента"
    return out.rename(columns={
        "probability": "Вероятность ухода, %", "risk_group": "Группа риска",
        "value": "Ценность", "main_factor": "Главный фактор риска",
    })


# Папка с результатами прогноза: runs/run_00001 и т.д.
def forecast_dir(cfg: dict, forecast_id: int) -> Path:
    return resolve_path(cfg, "runs") / f"run_{forecast_id:05d}"


def run_forecast(raw: pd.DataFrame, file_name: str, bundle: dict, cfg: dict, session: Session, user: User) -> dict:
    df, report = validate_clients(raw, cfg)
    scored, sv, summary = score_clients(df, bundle, cfg)

    # сначала запись в историю (она даёт номер прогноза), потом файлы прогноза
    forecast = crud.add_forecast(
        session, user, file_name, n_clients=summary["clients"],
        n_high=summary["groups"]["высокий"]["count"], expected_churn=summary["expected_churn"],
    )
    out_dir = forecast_dir(cfg, forecast.id)
    out_dir.mkdir(parents=True, exist_ok=True)
    display_table(scored).to_csv(out_dir / "clients.csv", encoding="utf-8-sig")  # utf-8-sig: Excel откроет русский текст
    joblib.dump({"scored": scored, "sv": sv, "df": df}, out_dir / "scored.joblib")  # для таблицы и объяснений

    # что показываем на главной: итоги проверки файла и итоги прогноза (сам список клиентов отдаётся отдельно)
    payload = {
        "forecast_id": forecast.id,
        "file_name": file_name,
        "check": {
            "rows_in": report["rows_in"], "rows_out": report["rows_out"],
            "dropped_columns": report["dropped_columns"], "groups": report["groups"],
        },
        "summary": summary,
    }
    (out_dir / "result.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return payload


# Открыть сохранённый прогноз: итоги и рабочие таблицы
def load_forecast(result_dir: str) -> tuple[dict, dict]:
    folder = Path(result_dir)
    payload = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    return payload, joblib.load(folder / "scored.joblib")


# Объяснение по клиенту из сохранённого прогноза
def explain_from_forecast(result_dir: str, client_id: str, bundle: dict, cfg: dict) -> dict:
    _, data = load_forecast(result_dir)
    if client_id not in data["scored"].index:
        raise KeyError(f"Клиента {client_id} нет в этом прогнозе")
    return explain_client(client_id, data["scored"], data["sv"], data["df"], bundle, cfg)