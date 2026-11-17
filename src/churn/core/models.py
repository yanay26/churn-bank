# Три модели для сравнения и их обучение
from __future__ import annotations

import time

import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

MODEL_NAMES = ["LogisticRegression", "RandomForest", "CatBoost"]


# Текстовые колонки переводим в обычные строки, иначе CatBoost их не примет
def prepare_X(X: pd.DataFrame, cats: list) -> pd.DataFrame:
    X = X.copy()
    for c in cats:
        X[c] = X[c].astype(str)
    return X


# Создаёт модель. weighted=True: веса классов (ушедших меньше, их ошибки «дороже»)
def build_model(name: str, features: list, cats: list, cfg: dict, weighted: bool):
    seed = cfg["seed"]
    nums = [f for f in features if f not in cats]

    if name == "CatBoost":
        from catboost import CatBoostClassifier
        return CatBoostClassifier(
            iterations=500, depth=6, learning_rate=0.05,
            auto_class_weights="Balanced" if weighted else None,
            cat_features=cats, random_seed=seed, verbose=0, allow_writing_files=False,
        )

    # для LR и RF текстовые колонки превращаем в столбцы 0/1, для LR ещё и масштабируем числа
    scale = StandardScaler() if name == "LogisticRegression" else "passthrough"
    prep = ColumnTransformer([
        ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), cats),
        ("num", scale, nums),
    ])
    if name == "LogisticRegression":
        clf = LogisticRegression(class_weight="balanced" if weighted else None, max_iter=2000, random_state=seed)
    else:
        clf = RandomForestClassifier(
            n_estimators=400, min_samples_leaf=10, n_jobs=-1, random_state=seed,
            class_weight="balanced_subsample" if weighted else None,
        )
    return Pipeline([("prep", prep), ("model", clf)])


# SMOTE: досоздаёт примеры ушедших клиентов. Применяется только к обучающей части
def smote(X: pd.DataFrame, y: pd.Series, cats: list, seed: int):
    from imblearn.over_sampling import SMOTE, SMOTENC
    if cats:
        sampler = SMOTENC(categorical_features=[X.columns.get_loc(c) for c in cats], random_state=seed)
    else:
        sampler = SMOTE(random_state=seed)
    return sampler.fit_resample(X, y)


# Обучает модель и возвращает (модель, время обучения в секундах)
def fit_model(name: str, X: pd.DataFrame, y: pd.Series, cats: list, cfg: dict, balancing: str):
    X = prepare_X(X, cats)
    if balancing == "smote":
        X, y = smote(X, y, cats, cfg["seed"])
    model = build_model(name, list(X.columns), cats, cfg, weighted=balancing == "weights")
    start = time.perf_counter()
    model.fit(X, y)
    return model, time.perf_counter() - start


# Вероятность ухода по модели (до калибровки)
def predict_raw(model, X: pd.DataFrame, cats: list):
    return model.predict_proba(prepare_X(X, cats))[:, 1]