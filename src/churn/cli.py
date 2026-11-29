# Команды для администратора:
#   python -m churn.cli compare                  — только сравнить модели
#   python -m churn.cli train                    — обучить, выбрать лучшую модель, сохранить её и записать в базу
#   python -m churn.cli predict data/файл.csv    — прогноз по файлу (проверка без интерфейса)
#   python -m churn.cli create-user ЛОГИН --role admin   — создать пользователя (роль: analyst, manager, admin;
#                                                  пароль спросит отдельно). Так создаётся первый администратор,
#                                                  остальных удобнее заводить во вкладке «Пользователи»
#   python -m churn.cli list-users               — список пользователей
#   python -m churn.cli list-models              — список обученных моделей
from __future__ import annotations

import argparse
import getpass
from datetime import datetime

from churn.config import load_config, resolve_path
from churn.core.scoring import explain_client, load_bundle, score_clients
from churn.core.train import compare_models, load_training_data, train_final
from churn.db import crud
from churn.db.session import session_scope
from churn.domain.schema import read_table, validate_clients


def cmd_compare(cfg: dict) -> None:
    parts, features, cats = load_training_data(cfg)
    results = compare_models(parts, features, cats, cfg)
    best = results[0]
    print(f"\nЛучшая по {cfg['selection_metric']}: {best['model_name']} ({best['balancing']})")


# Обучение + запись модели в базу: новая модель становится действующей
def cmd_train(cfg: dict) -> None:
    report = train_final(cfg)
    with session_scope() as s:
        m = report["metrics"]
        model = crud.add_model(s, report["model"], report.get("balancing"), report.get("threshold"),
                               m.get("pr_auc"), m.get("roc_auc"), datetime.fromisoformat(report["trained_at"]))
        print(f"Модель № {model.id} записана в базу и стала действующей")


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


def cmd_create_user(username: str, role: str) -> None:
    password = getpass.getpass("Пароль (не короче 8 символов, при вводе не отображается): ")
    if password != getpass.getpass("Повторите пароль: "):
        print("Пароли не совпадают")
        return
    with session_scope() as s:
        user = crud.create_user(s, username, password, role)
        print(f"Создан пользователь {user.username} ({user.role})")


def cmd_set_role(username: str, role: str) -> None:
    with session_scope() as s:
        user = crud.set_role(s, username, role)
        print(f"Пользователь {user.username} теперь {user.role}")


def cmd_list_users() -> None:
    with session_scope() as s:
        for u in crud.list_users(s):
            print(f"{u.id:>3}  {u.username:<20} {u.role:<8} {'активен' if u.is_active else 'отключён'}")


def cmd_list_models() -> None:
    with session_scope() as s:
        for m in crud.list_models(s):
            pr = f"{m.pr_auc:.3f}" if m.pr_auc is not None else "—"
            print(f"{m.id:>3}  {m.trained_at:%d.%m.%Y %H:%M}  {m.algorithm:<20} {m.balancing or '—':<8} "
                  f"PR-AUC {pr}  {'действующая' if m.is_active else ''}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Система прогнозирования оттока клиентов банка")
    parser.add_argument("command", choices=["compare", "train", "predict", "create-user", "set-role", "list-users", "list-models"])
    parser.add_argument("arg", nargs="?", help="файл для predict или логин для create-user и set-role")
    parser.add_argument("--role", default="analyst", choices=crud.ROLES, help="роль для create-user и set-role")
    args = parser.parse_args()
    cfg = load_config()

    if args.command == "compare":
        cmd_compare(cfg)
    elif args.command == "train":
        cmd_train(cfg)
    elif args.command == "predict":
        cmd_predict(cfg, args.arg or "data/new_clients.csv")
    elif args.command == "create-user":
        if not args.arg:
            parser.error("укажите логин: python -m churn.cli create-user ЛОГИН")
        cmd_create_user(args.arg, args.role)
    elif args.command == "set-role":
        if not args.arg:
            parser.error("укажите логин: python -m churn.cli set-role ЛОГИН --role admin")
        cmd_set_role(args.arg, args.role)
    elif args.command == "list-users":
        cmd_list_users()
    else:
        cmd_list_models()


if __name__ == "__main__":
    main()