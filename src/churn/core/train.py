# Обучение и сравнение моделей
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score, brier_score_loss, confusion_matrix,
                             f1_score, precision_score, recall_score, roc_auc_score)
from sklearn.model_selection import train_test_split

from churn.core.models import MODEL_NAMES, fit_model, predict_raw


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


# Обучает одну модель и оценивает её на тесте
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
        "threshold": threshold, "seconds": seconds, "p_test": p_test,
        "metrics": evaluate(y["test"], p_test, threshold),
    }


# Обучает все модели всеми способами балансировки и сортирует по главной метрике
def compare_models(parts: dict, features: list, cats: list, cfg: dict, log=print) -> list:
    methods = ["weights", "smote"] if cfg["balancing"] == "both" else [cfg["balancing"]]
    results = []
    for balancing in methods:
        for name in cfg.get("models", MODEL_NAMES):
            r = train_one(name, parts, features, cats, cfg, balancing)
            m = r["metrics"]
            log(f"{name:<20} {balancing:<8} PR-AUC {m['pr_auc']:.3f}  ROC-AUC {m['roc_auc']:.3f}  "
                f"F1 {m['f1']:.3f}  {r['seconds']:.1f} с")
            results.append(r)
    key = cfg["selection_metric"]
    return sorted(results, key=lambda r: r["metrics"][key], reverse=True)