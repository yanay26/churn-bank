# Команды для администратора:
#   python -m churn.cli compare  — только сравнить модели
#   python -m churn.cli train    — сравнить, выбрать лучшую, отобрать признаки и сохранить модель
from __future__ import annotations

import argparse

from churn.config import load_config
from churn.core.train import compare_models, load_training_data, train_final


def cmd_compare(cfg: dict) -> None:
    parts, features, cats = load_training_data(cfg)
    results = compare_models(parts, features, cats, cfg)
    best = results[0]
    print(f"\nЛучшая по {cfg['selection_metric']}: {best['model_name']} ({best['balancing']})")


def main() -> None:
    parser = argparse.ArgumentParser(description="Обучение моделей прогноза оттока")
    parser.add_argument("command", choices=["compare", "train"])
    args = parser.parse_args()
    cfg = load_config()
    if args.command == "compare":
        cmd_compare(cfg)
    else:
        train_final(cfg)


if __name__ == "__main__":
    main()