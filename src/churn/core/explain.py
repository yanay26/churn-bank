# Вклад каждого признака в прогноз клиента (SHAP)
from __future__ import annotations

import numpy as np
import pandas as pd

from churn.core.models import prepare_X


# Возвращает (таблица вкладов: строка = клиент, столбец = признак; базовое значение модели).
# background: часть обучающих данных, нужна только для логистической регрессии
def shap_values(model, name: str, X: pd.DataFrame, cats: list, background: pd.DataFrame | None = None):
    Xp = prepare_X(X, cats)

    if name == "CatBoost":
        from catboost import Pool
        vals = model.get_feature_importance(Pool(Xp, cat_features=cats), type="ShapValues")
        return pd.DataFrame(vals[:, :-1], index=X.index, columns=X.columns), float(vals[0, -1])

    prep, clf = model.named_steps["prep"], model.named_steps["model"]
    Xt = prep.transform(Xp)
    names = list(prep.get_feature_names_out())

    if name == "LogisticRegression":
        # у линейной модели вклад = коэффициент × отличие от среднего клиента
        mean = prep.transform(prepare_X(background, cats)).mean(axis=0)
        raw = (Xt - mean) * clf.coef_[0]
        base = float(clf.intercept_[0] + mean @ clf.coef_[0])
    else:
        import shap
        explainer = shap.TreeExplainer(clf)
        raw = explainer.shap_values(Xt)
        if isinstance(raw, list):
            raw = raw[1]
        elif np.ndim(raw) == 3:
            raw = raw[:, :, 1]
        ev = explainer.expected_value
        base = float(ev[1] if np.ndim(ev) else ev)

    # столбцы 0/1 одной текстовой колонки (например, Geography_France, Geography_Spain) складываем обратно
    out = pd.DataFrame(index=X.index)
    for f in X.columns:
        idx = [i for i, n in enumerate(names) if n == f"num__{f}" or n.startswith(f"cat__{f}_")]
        out[f] = np.asarray(raw)[:, idx].sum(axis=1)
    return out, base


# Доля каждого признака в общем вкладе: сумма долей = 1
def importance_share(sv: pd.DataFrame) -> pd.Series:
    mean_abs = sv.abs().mean()
    return mean_abs / mean_abs.sum()