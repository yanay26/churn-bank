# Прогноз по загруженному файлу: вероятность, группа риска, ценность, главный фактор
from __future__ import annotations

import joblib
import numpy as np
import pandas as pd

from churn.config import resolve_path
from churn.core.explain import importance_share, shap_values
from churn.core.models import predict_raw
from churn.core.train import calibrate


# Загружает сохранённую модель (её создаёт команда python -m churn.cli train)
def load_bundle(cfg: dict) -> dict:
    path = resolve_path(cfg, "models") / "model.joblib"
    if not path.exists():
        raise FileNotFoundError("Модель ещё не обучена: выполните python -m churn.cli train")
    return joblib.load(path)


# Вероятность ухода с учётом калибровки
def predict_proba(bundle: dict, X: pd.DataFrame):
    return calibrate(predict_raw(bundle["model"], X[bundle["features"]], bundle["cats"]), bundle["calibration"])


def risk_group(p, cfg: dict):
    r = cfg["risk"]
    return np.select([p >= r["high_threshold"], p >= r["medium_threshold"]], ["высокий", "средний"], "низкий")


def value_level(df: pd.DataFrame, cfg: dict):
    v = cfg["value"]
    if v["column"] not in df.columns:
        return np.full(len(df), "—")
    x = df[v["column"]]
    return np.select([x >= v["high_from"], x >= v["medium_from"]], ["высокая", "средняя"], "низкая")


# Значение признака словами: «Неактивный клиент», «Возраст 46–60 лет», «Кредитный рейтинг: 640»
def factor_text(feature: str, value, cfg: dict, binned: bool = False) -> str:
    phrases = cfg.get("factor_phrases", {}).get(feature, {})
    if value in phrases:
        return phrases[value]
    label = cfg["feature_names"].get(feature, feature)
    if binned:
        for text, (lo, hi) in cfg.get("factor_bins", {}).get(feature, {}).items():
            if lo <= value <= hi:
                return text
        return label  # для таблицы без точного числа, иначе у каждого клиента свой «фактор»
    if isinstance(value, (int, float, np.integer, np.floating)):
        return f"{label}: {value:,.0f}".replace(",", " ")
    return f"{label}: {value}"


# Проверка одного условия правила: точное значение или сравнение строкой («>= 125000»)
def _match(actual, cond) -> bool:
    if isinstance(cond, str) and cond[:1] in "<>=":
        op, num = cond.split()
        num = float(num)
        return {">=": actual >= num, ">": actual > num, "<=": actual <= num, "<": actual < num, "==": actual == num}[op]
    return actual == cond


# Рекомендация по первому подходящему правилу из config/recommendations.yaml.
# Текст берётся для группы риска клиента: high (высокий) или medium (средний)
def recommend(x_row: pd.Series, probability: float, value: str, group: str, cfg: dict):
    key = {"высокий": "high", "средний": "medium"}.get(group)
    if key is None:
        return None
    data = {**x_row.to_dict(), "probability": probability, "value": value}
    for rule in cfg.get("recommendations", []):
        if key in rule and all(k in data and _match(data[k], c) for k, c in rule["when"].items()):
            return rule[key]
    return None


# Главный фактор: признак с наибольшим положительным вкладом, кроме тех, на которые банк не влияет
def main_factor(sv_row: pd.Series, x_row: pd.Series, cfg: dict) -> str:
    allowed = sv_row.drop(labels=[f for f in cfg.get("main_factor_skip", []) if f in sv_row.index])
    if allowed.empty or allowed.max() <= 0:
        return "—"
    f = allowed.idxmax()
    return factor_text(f, x_row[f], cfg, binned=True)


# Прогноз по всем клиентам файла. Возвращает (таблица клиентов, вклады SHAP, итоги для главной)
def score_clients(df: pd.DataFrame, bundle: dict, cfg: dict):
    missing = [f for f in bundle["features"] if f not in df.columns]
    if missing:
        raise ValueError("В файле нет признаков, на которых обучена модель: " + ", ".join(missing))

    X = df[bundle["features"]]
    p = predict_proba(bundle, X)
    sv, _ = shap_values(bundle["model"], bundle["model_name"], X, bundle["cats"], bundle["background"])

    scored = pd.DataFrame(index=df.index)
    scored["probability"] = p
    scored["risk_group"] = risk_group(p, cfg)
    scored["value"] = value_level(df, cfg)
    scored["main_factor"] = [
        main_factor(sv.loc[i], X.loc[i], cfg) if g != "низкий" else "—"
        for i, g in zip(scored.index, scored["risk_group"])
    ]
    weights = scored["value"].map(cfg["value_weights"]).fillna(1.0)
    scored["priority"] = scored["probability"] * weights
    scored = scored.sort_values("priority", ascending=False)

    return scored, sv, make_summary(scored, sv, df, cfg)


# Итоги для главной: ожидаемый отток, группы риска, остатки под риском, что влияет на отток
def make_summary(scored: pd.DataFrame, sv: pd.DataFrame, df: pd.DataFrame, cfg: dict) -> dict:
    n = len(scored)
    expected = float(scored["probability"].sum())
    groups = {}
    for g in ["высокий", "средний", "низкий"]:
        cnt = int((scored["risk_group"] == g).sum())
        groups[g] = {"count": cnt, "share": cnt / n}

    col = cfg["value"]["column"]
    high = scored.index[scored["risk_group"] == "высокий"]
    at_risk = float(df.loc[high, col].sum()) if col in df.columns else None

    group_of = {f: g for g, cols in cfg["feature_groups"].items() for f in cols}
    share = importance_share(sv).sort_values(ascending=False)
    importance = [
        {"feature": f, "name": cfg["feature_names"].get(f, f), "group": cfg["group_names"][group_of[f]], "share": float(s)}
        for f, s in share.items()
    ]
    return {
        "clients": n, "expected_churn": expected, "expected_share": expected / n,
        "groups": groups, "balance_at_risk": at_risk, "importance": importance,
        "analysis": analysis(scored, df, cfg),
    }


# «Анализ данных»: средняя вероятность ухода по сегментам и корреляции признаков с ней.
# Факта ухода в новых данных нет, поэтому смотрим на прогноз модели
def analysis(scored: pd.DataFrame, df: pd.DataFrame, cfg: dict) -> dict:
    p = scored["probability"].reindex(df.index)
    segments = []
    for f in cfg.get("analysis_segments", []):
        if f not in df.columns:
            continue
        labels = df[f].map(lambda v: factor_text(f, v, cfg, binned=True))
        g = pd.DataFrame({"label": labels, "p": p, "order": df[f]}).groupby("label")
        table = g.agg(count=("p", "size"), mean_p=("p", "mean"), order=("order", "min")).sort_values("order")
        segments.append({
            "feature": f, "name": cfg["feature_names"].get(f, f),
            "rows": [{"label": k, "count": int(r["count"]), "mean_p": float(r["mean_p"])} for k, r in table.iterrows()],
        })

    nums = [f for f in cfg["feature_names"] if f in df.columns and f not in cfg["categorical"]]
    corr = df[nums].assign(probability=p).corr().fillna(0).round(2)
    names = [cfg["feature_names"][f] for f in nums] + ["Вероятность ухода"]
    return {"segments": segments, "corr": {"names": names, "values": corr.values.tolist()}}


# Объяснение по одному клиенту в процентных пунктах вероятности.
# Вклады SHAP пропорционально переводятся так, чтобы «средний клиент + вклады = прогноз клиента»
def explain_client(client_id: str, scored: pd.DataFrame, sv: pd.DataFrame, df: pd.DataFrame,
                   bundle: dict, cfg: dict) -> dict:
    base = float(np.mean(predict_proba(bundle, bundle["background"])))
    p = float(scored.loc[client_id, "probability"])
    row = sv.loc[client_id]
    total = row.sum()
    scale = (p - base) / total if abs(total) > 1e-9 else 0.0
    items = [
        {"feature": f, "text": factor_text(f, df.loc[client_id, f], cfg), "pp": float(row[f] * scale * 100)}
        for f in row.abs().sort_values(ascending=False).index
    ]
    group = scored.loc[client_id, "risk_group"]
    factor = scored.loc[client_id, "main_factor"]
    value = scored.loc[client_id, "value"]
    action = recommend(df.loc[client_id], p, value, group, cfg)
    return {
        "client_id": client_id, "probability": p, "base": base, "risk_group": group,
        "value": value, "main_factor": factor, "action": action,
        "balance": float(df.loc[client_id, cfg["value"]["column"]]) if cfg["value"]["column"] in df.columns else None,
        "contributions": items,
    }