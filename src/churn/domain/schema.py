# Чтение и проверка файла с клиентами
from __future__ import annotations

from pathlib import Path

import pandas as pd

from churn.config import all_features


# Ошибка, которую увидит пользователь: файл не подходит для расчёта
class SchemaError(ValueError):
    pass


# Читает CSV или Excel. source: путь к файлу или загруженный файл (тогда нужно имя name)
def read_table(source, name: str | None = None) -> pd.DataFrame:
    name = name or str(source)
    suffix = Path(name).suffix.lower()
    try:
        if suffix in (".xlsx", ".xls"):
            return pd.read_excel(source)
        if suffix in (".csv", ".txt"):
            return pd.read_csv(source, sep=None, engine="python")  # запятая или точка с запятой
    except Exception as e:
        raise SchemaError(f"Не удалось прочитать файл «{name}»: {e}") from e
    raise SchemaError(f"Формат {suffix} не поддерживается, нужен CSV или Excel")


# Какие группы признаков есть в файле: полностью, частично или нет
def group_report(columns, cfg: dict) -> dict:
    report = {}
    for group, cols in cfg["feature_groups"].items():
        present = [c for c in cols if c in columns]
        if cols and len(present) == len(cols):
            status = "есть"
        elif present:
            status = "частично"
        else:
            status = "нет"
        report[group] = {"name": cfg["group_names"][group], "status": status, "columns": present}
    return report


# Приводит файл к рабочему виду и возвращает (таблица, отчёт о проверке).
# need_target=True при обучении: тогда обязательна колонка с фактом ухода
def validate_clients(df: pd.DataFrame, cfg: dict, need_target: bool = False) -> tuple[pd.DataFrame, dict]:
    id_col, target = cfg["id_column"], cfg["target_column"]
    if id_col not in df.columns:
        raise SchemaError(f"В файле нет колонки с номером клиента «{id_col}»")
    if need_target and target not in df.columns:
        raise SchemaError(f"Для обучения нужна колонка с фактом ухода «{target}»")

    features = [c for c in all_features(cfg) if c in df.columns]
    if not features:
        raise SchemaError("В файле нет ни одного признака из config/default.yaml")

    report = {
        "rows_in": int(len(df)),
        "dropped_columns": [c for c in cfg["drop_columns"] if c in df.columns],
        "groups": group_report(df.columns, cfg),
    }

    # оставляем только нужные колонки: персональные и служебные данные дальше не идут
    keep = [id_col] + features + ([target] if target in df.columns else [])
    out = df[keep].copy()

    # текстовые колонки приводим к строкам, остальные к числам
    for col in features:
        if col in cfg["categorical"]:
            out[col] = out[col].astype("string").str.strip()
        else:
            out[col] = pd.to_numeric(out[col], errors="coerce")
    out[id_col] = out[id_col].astype("string").str.strip()

    check = [id_col] + features + ([target] if need_target else [])
    bad = out[check].isna().any(axis=1)
    report["dropped_missing"] = int(bad.sum())
    out = out[~bad]

    dup = out[id_col].duplicated()
    report["dropped_duplicates"] = int(dup.sum())
    out = out[~dup]

    if need_target:
        out[target] = pd.to_numeric(out[target], errors="coerce")
        if not out[target].isin([0, 1]).all():
            raise SchemaError(f"В колонке «{target}» должны быть только 0 и 1")
        out[target] = out[target].astype(int)

    if out.empty:
        raise SchemaError("После проверки в файле не осталось ни одного клиента")

    report["rows_out"] = int(len(out))
    report["features"] = features
    return out.set_index(id_col), report