# Обучение и сравнение моделей
from __future__ import annotations

import json
from datetime import datetime

import joblib
import numpy as np
import pandas as pd
from sklearn.calibration import calibration_curve
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score, brier_score_loss, confusion_matrix,
                             f1_score, precision_recall_curve, precision_score, recall_score,
                             roc_auc_score, roc_curve)
from sklearn.model_selection import train_test_split

from churn.config import resolve_path
from churn.core.explain import importance_share, shap_values
from churn.core.models import MODEL_NAMES, fit_model, predict_raw
from churn.domain.schema import read_table, validate_clients

# Делим клиентов на три части: обучение, проверка (порог и калибровка), итоговый тест.
# stratify: доля ушедших во всех частях одинаковая
def split_data(df: pd.DataFrame, cfg: dict) -> dict:
    target, seed = cfg["target_column"], cfg["seed"]
    rest, test = train_test_split(df, test_size=cfg["split"]["test_size"], stratify=df[target], random_state=seed)
    train, val = train_test_split(rest, test_size=cfg["split"]["val_size"], stratify=rest[target], random_state=seed)
    return {"train": train, "val": val, "test": test}


# Калибровка (метод Платта): подгоняет оценки модели под реальную долю ушедших
def fit_calibration(p, y) -> tuple:
    z = np.log(np.clip(p, 1e-6, 1 - 1e-6) / (1 - np.clip(p, 1e-6, 1 - 1e-6))).reshape(-1, 1)
    lr = LogisticRegression(C=1e6).fit(z, y)
    return float(lr.coef_[0, 0]), float(lr.intercept_[0])


def calibrate(p, cal: tuple):
    if cal is None:
        return p
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return 1 / (1 + np.exp(-(cal[0] * np.log(p / (1 - p)) + cal[1])))


# Порог, при котором F1 самый высокий (подбирается на проверочной части)
def best_f1_threshold(y, p) -> float:
    grid = np.arange(0.05, 0.95, 0.01)
    scores = [f1_score(y, p >= t, zero_division=0) for t in grid]
    return float(grid[int(np.argmax(scores))])


# Все метрики качества на одной выборке
def evaluate(y, p, threshold: float) -> dict:
    pred = p >= threshold
    tn, fp, fn, tp = confusion_matrix(y, pred, labels=[0, 1]).ravel()
    return {
        "pr_auc": float(average_precision_score(y, p)),
        "roc_auc": float(roc_auc_score(y, p)),
        "precision": float(precision_score(y, pred, zero_division=0)),
        "recall": float(recall_score(y, pred, zero_division=0)),
        "f1": float(f1_score(y, pred, zero_division=0)),
        "brier": float(brier_score_loss(y, p)),
        "tp": int(tp), "fn": int(fn), "fp": int(fp), "tn": int(tn),
    }


# Обучает одну модель и оценивает её на проверочной и тестовой частях
def train_one(name: str, parts: dict, features: list, cats: list, cfg: dict, balancing: str) -> dict:
    target = cfg["target_column"]
    X = {k: v[features] for k, v in parts.items()}
    y = {k: v[target] for k, v in parts.items()}

    model, seconds = fit_model(name, X["train"], y["train"], cats, cfg, balancing)
    cal = fit_calibration(predict_raw(model, X["val"], cats), y["val"]) if cfg["calibration"] == "sigmoid" else None
    p_val = calibrate(predict_raw(model, X["val"], cats), cal)
    threshold = best_f1_threshold(y["val"], p_val)
    p_test = calibrate(predict_raw(model, X["test"], cats), cal)
    return {
        "model_name": name, "balancing": balancing, "model": model, "calibration": cal,
        "threshold": threshold, "seconds": seconds, "p_val": p_val, "p_test": p_test,
        # по проверочной части сравниваем модели
        "val_metrics": evaluate(y["val"], p_val, threshold),
        # по тестовой части даём итоговую оценку выбранной модели
        "metrics": evaluate(y["test"], p_test, threshold),
    }


# Обучает все модели всеми способами балансировки и сортирует по главной метрике
def compare_models(parts: dict, features: list, cats: list, cfg: dict, log=print) -> list:
    methods = ["weights", "smote"] if cfg["balancing"] == "both" else [cfg["balancing"]]
    results = []
    for balancing in methods:
        for name in cfg.get("models", MODEL_NAMES):
            r = train_one(name, parts, features, cats, cfg, balancing)
            m = r["val_metrics"]
            log(f"{name:<20} {balancing:<8} PR-AUC {m['pr_auc']:.3f}  ROC-AUC {m['roc_auc']:.3f}  "
                f"F1 {m['f1']:.3f}  {r['seconds']:.1f} с")
            results.append(r)
    key = cfg["selection_metric"]
    return sorted(results, key=lambda r: r["val_metrics"][key], reverse=True)


# Финальное обучение

# Читает размеченный файл и делит его на части
def load_training_data(cfg: dict, log=print):
    df, report = validate_clients(read_table(resolve_path(cfg, cfg["train_file"])), cfg, need_target=True)
    features = report["features"]
    cats = [c for c in cfg["categorical"] if c in features]
    log(f"Клиентов: {len(df)}, ушли: {df[cfg['target_column']].mean():.1%}, признаков: {len(features)}")
    return split_data(df, cfg), features, cats


# Отбор признаков: убираем те, чья доля во вкладе по SHAP меньше порога из конфига
def select_features(result: dict, parts: dict, features: list, cats: list, cfg: dict):
    background = parts["train"][features].sample(200, random_state=cfg["seed"])
    sv, _ = shap_values(result["model"], result["model_name"], parts["val"][features], cats, background)
    share = importance_share(sv)
    keep = [f for f in features if share[f] >= cfg["min_feature_importance"]]
    return keep, share


# Точки кривой: не больше n штук, чтобы файл отчёта был небольшим
def _thin(x, y, n=60) -> list:
    idx = np.unique(np.linspace(0, len(x) - 1, min(n, len(x))).astype(int))
    return [[round(float(x[i]), 4), round(float(y[i]), 4)] for i in idx]


# Данные для вкладки «О модели»: кривые, калибровка, вклад признаков
def build_report(results: list, final: dict, parts: dict, features: list, cats: list, cfg: dict, background) -> dict:
    y_test = parts["test"][cfg["target_column"]]
    y_val = parts["val"][cfg["target_column"]]
    curves = {}
    for r in results:
        if r["balancing"] != final["balancing"]:
            continue
        # кривые строим на проверочной части, как и таблицу сравнения
        prec, rec, _ = precision_recall_curve(y_val, r["p_val"])
        fpr, tpr, _ = roc_curve(y_val, r["p_val"])
        curves[r["model_name"]] = {"pr": _thin(rec[::-1], prec[::-1]), "roc": _thin(fpr, tpr)}

    frac, mean_pred = calibration_curve(y_test, final["p_test"], n_bins=10, strategy="quantile")

    # вклад признаков на тестовой части (для графика с точками берём 300 клиентов)
    X_test = parts["test"][features]
    sv, _ = shap_values(final["model"], final["model_name"], X_test, cats, background)
    share = importance_share(sv)
    sample = X_test.sample(min(300, len(X_test)), random_state=cfg["seed"])
    swarm = {}
    for f in features:
        col = sample[f]
        u = col.astype("category").cat.codes if f in cats else col
        u = (u - u.min()) / ((u.max() - u.min()) or 1)  # значение признака от 0 до 1 (для цвета точки)
        swarm[f] = [[round(float(sv.loc[i, f]), 4), round(float(u.loc[i]), 3)] for i in sample.index]

    return {
        "comparison": [
            {"model": r["model_name"], "balancing": r["balancing"], "seconds": round(r["seconds"], 2), **r["val_metrics"]}
            for r in results
        ],
        "curves": curves,
        "calibration": [[round(float(a), 4), round(float(b), 4)] for a, b in zip(mean_pred, frac)],
        "importance": {f: round(float(share[f]), 4) for f in share.sort_values(ascending=False).index},
        "swarm": swarm,
        "test_size": int(len(y_test)),
        "test_churned": int(y_test.sum()),
        "val_size": int(len(y_val)),
        "val_churned": int(y_val.sum()),
    }


# Полный цикл: сравнение, выбор лучшей, отбор признаков, переобучение, сохранение
def train_final(cfg: dict, log=print) -> dict:
    parts, features, cats = load_training_data(cfg, log)
    results = compare_models(parts, features, cats, cfg, log)
    best = results[0]
    log(f"\nЛучшая по {cfg['selection_metric']}: {best['model_name']} ({best['balancing']})")

    keep, share = select_features(best, parts, features, cats, cfg)
    dropped = [f for f in features if f not in keep]
    log("Доля вклада признаков: " + ", ".join(f"{f} {share[f]:.1%}" for f in share.sort_values(ascending=False).index))
    final = best
    if dropped:
        log(f"Исключены признаки: {', '.join(dropped)}. Переобучаем без них")
        cats = [c for c in cats if c in keep]
        final = train_one(best["model_name"], parts, keep, cats, cfg, best["balancing"])
        m = final["metrics"]
        log(f"После отбора: PR-AUC {m['pr_auc']:.3f}  ROC-AUC {m['roc_auc']:.3f}  F1 {m['f1']:.3f}")
    else:
        log("Все признаки оставлены")

    background = parts["train"][keep].sample(200, random_state=cfg["seed"])
    report = build_report(results, final, parts, keep, cats, cfg, background)
    report.update({
        "model": final["model_name"], "balancing": final["balancing"], "threshold": final["threshold"],
        "metrics": final["metrics"], "features": keep, "dropped_features": dropped,
        "clients": int(sum(len(v) for v in parts.values())),
        "trained_at": datetime.now().isoformat(timespec="seconds"),
    })

    bundle = {
        "model": final["model"], "model_name": final["model_name"], "calibration": final["calibration"],
        "threshold": final["threshold"], "features": keep, "cats": cats, "background": background,
        "trained_at": report["trained_at"],
    }
    folder = resolve_path(cfg, "models")
    folder.mkdir(exist_ok=True)
    joblib.dump(bundle, folder / "model.joblib")
    with open(folder / "report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    log(f"Модель сохранена: {folder / 'model.joblib'}")

    # тестовые клиенты без факта ухода: их модель не видела, на них удобно показывать систему
    demo = parts["test"].drop(columns=[cfg["target_column"]])
    demo_path = resolve_path(cfg, "data") / "new_clients.csv"
    demo.to_csv(demo_path)
    log(f"Файл для демонстрации: {demo_path} ({len(demo)} клиентов)")
    return report