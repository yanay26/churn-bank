# Команды для администратора: python -m churn.cli compare
from __future__ import annotations

import argparse

from churn.config import load_config, resolve_path
from churn.core.train import compare_models, split_data
from churn.domain.schema import read_table, validate_clients


# Читает размеченный файл и делит его на части
def load_parts(cfg: dict):
    df, report = validate_clients(read_table(resolve_path(cfg, cfg["train_file"])), cfg, need_target=True)
    features = report["features"]
    cats = [c for c in cfg["categorical"] if c in features]
    print(f"Клиентов: {len(df)}, ушли: {df[cfg['target_column']].mean():.1%}, признаков: {len(features)}")
    return split_data(df, cfg), features, cats


def cmd_compare(cfg: dict) -> None:
    parts, features, cats = load_parts(cfg)
    results = compare_models(parts, features, cats, cfg)
    best = results[0]
    print(f"\nЛучшая по {cfg['selection_metric']}: {best['model_name']} ({best['balancing']})")


def main() -> None:
    parser = argparse.ArgumentParser(description="Обучение моделей прогноза оттока")
    parser.add_argument("command", choices=["compare"])
    args = parser.parse_args()
    cfg = load_config()
    if args.command == "compare":
        cmd_compare(cfg)


if __name__ == "__main__":
    main()