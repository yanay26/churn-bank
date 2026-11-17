# Команды для администратора:
#   python -m churn.cli compare  — только сравнить модели
#   python -m churn.cli train    — сравнить, выбрать лучшую, отобрать признаки и сохранить модель
#   python -m churn.cli predict data/файл.csv  — прогноз по файлу (проверка без интерфейса)
from __future__ import annotations

import argparse

from churn.config import load_config, resolve_path
from churn.core.scoring import explain_client, load_bundle, score_clients
from churn.core.train import compare_models, load_training_data, train_final
from churn.domain.schema import read_table, validate_clients


def cmd_compare(cfg: dict) -> None:
    parts, features, cats = load_training_data(cfg)
    results = compare_models(parts, features, cats, cfg)
    best = results[0]
    print(f"\nЛучшая по {cfg['selection_metric']}: {best['model_name']} ({best['balancing']})")


def cmd_predict(cfg: dict, path: str) -> None:
    df, report = validate_clients(read_table(resolve_path(cfg, path)), cfg)
    print(f"Файл принят: {report['rows_out']} клиентов, исключены колонки: {', '.join(report['dropped_columns']) or 'нет'}")
    bundle = load_bundle(cfg)
    scored, sv, s = score_clients(df, bundle, cfg)

    print(f"\nОжидаемый отток: {s['expected_churn']:.0f} клиентов ({s['expected_share']:.1%})")
    for g, v in s["groups"].items():
        print(f"  {g:<8} {v['count']:>6}  {v['share']:.1%}")
    if s["balance_at_risk"] is not None:
        print(f"Остатки под риском: {s['balance_at_risk']:,.0f}".replace(",", " "))
    print("\nЧто сильнее всего влияет на отток:")
    for it in s["importance"]:
        print(f"  {it['name']:<20} {it['share']:.1%}  ({it['group']})")

    print("\nПервые 10 клиентов по приоритету:")
    print(scored.head(10)[["probability", "risk_group", "value", "main_factor"]].round(3).to_string())

    first = scored.index[0]
    e = explain_client(first, scored, sv, df, bundle, cfg)
    print(f"\nПочему клиент {first} в группе риска ({e['probability']:.0%}, в среднем по банку {e['base']:.0%}):")
    for it in e["contributions"]:
        print(f"  {it['text']:<32} {it['pp']:+.1f} п.п.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Обучение моделей прогноза оттока")
    parser.add_argument("command", choices=["compare", "train", "predict"])
    parser.add_argument("file", nargs="?", help="файл с клиентами для команды predict")
    args = parser.parse_args()
    cfg = load_config()
    if args.command == "compare":
        cmd_compare(cfg)
    elif args.command == "train":
        train_final(cfg)
    else:
        cmd_predict(cfg, args.file or cfg["train_file"])


if __name__ == "__main__":
    main()