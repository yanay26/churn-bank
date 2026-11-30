# Проверка системы для раздела 3.3 ВКР:
# 1) функциональные тесты по ролям и сценариям (через программный интерфейс сервера),
# 2) проверка прогноза на отложенных клиентах data/new_clients.csv, для которых известен факт ухода,
# 3) замер времени основных операций.
# Рабочая база и папка runs не трогаются: тесты используют временную базу и временную папку.
# Запуск из корня проекта: python tests/system_check.py
# Итоги печатаются на экран и сохраняются в tests/results.md
import io
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="churn_test_"))
os.environ["CHURN_DB_URL"] = f"sqlite:///{TMP / 'test.db'}"  # отдельная база только для тестов
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from churn.api import main  # noqa: E402
from churn.db import crud  # noqa: E402
from churn.db.session import session_scope  # noqa: E402

main.cfg["paths"]["runs"] = str(TMP / "runs")  # результаты прогнозов тоже во временную папку
client = TestClient(main.app)
PASSWORD = "testpass123"
results = []  # (номер, проверка, ожидаемый результат, итог)
lines = []


def out(text=""):
    print(text)
    lines.append(text)


def check(name, expected, ok):
    n = f"Т{len(results) + 1:02d}"
    results.append((n, name, expected, "пройден" if ok else "НЕ ПРОЙДЕН"))
    print(f"{n} {'OK ' if ok else 'ОШИБКА'} {name}")


def token(username, password=PASSWORD):
    r = client.post("/auth/login", data={"username": username, "password": password})
    return r.json().get("access_token") if r.status_code == 200 else None


def auth(t):
    return {"Authorization": f"Bearer {t}"}


def upload(t, name, content: bytes):
    return client.post("/forecasts", headers=auth(t), files={"file": (name, content, "text/csv")})


def csv_bytes(df):
    return df.to_csv(index=False).encode("utf-8")


def timed(fn, repeat=3):
    times = []
    for _ in range(repeat):
        start = time.perf_counter()
        r = fn()
        times.append(time.perf_counter() - start)
    return statistics.median(times), r


def run():
    cfg = main.cfg
    # пользователи для тестов
    with session_scope() as s:
        for name, role in [("t_admin", "admin"), ("t_analyst", "analyst"), ("t_analyst2", "analyst"),
                           ("t_manager", "manager"), ("t_blocked", "analyst")]:
            crud.create_user(s, name, PASSWORD, role)
        r = main.get_bundle()
        crud.add_model(s, r["model_name"], None, r.get("threshold"), None, None)
        blocked = crud.get_user(s, "t_blocked")
        blocked.is_active = False

    new_clients = pd.read_csv(ROOT / "data" / "new_clients.csv")
    full = pd.read_csv(ROOT / cfg["train_file"])

    out("## Функциональное тестирование")
    # ---------- Вход ----------
    t_an = token("t_analyst")
    check("Вход с верным логином и паролем", "Выдан токен, роль analyst", t_an is not None)
    r = client.post("/auth/login", data={"username": "t_analyst", "password": "wrongpass"})
    check("Вход с неверным паролем", "Отказ, код 401", r.status_code == 401)
    check("Вход отключённого пользователя", "Отказ, код 401", token("t_blocked") is None)
    r = client.get("/forecasts")
    check("Запрос без токена", "Отказ, код 401", r.status_code == 401)
    r = client.get("/forecasts", headers=auth("abc.def.ghi"))
    check("Запрос с поддельным токеном", "Отказ, код 401", r.status_code == 401)

    t_an2, t_man, t_adm = token("t_analyst2"), token("t_manager"), token("t_admin")

    # ---------- Загрузка файла и прогноз ----------
    r = upload(t_an, "new_clients.csv", csv_bytes(new_clients))
    ok = r.status_code == 200 and r.json()["summary"]["clients"] == len(new_clients)
    check("Прогноз по корректному файлу", f"Прогноз по {len(new_clients)} клиентам, запись в истории", ok)
    fid = r.json()["forecast_id"] if r.status_code == 200 else None

    xlsx = io.BytesIO()
    new_clients.head(50).to_excel(xlsx, index=False)
    r = client.post("/forecasts", headers=auth(t_an),
                    files={"file": ("clients.xlsx", xlsx.getvalue(),
                                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    check("Прогноз по файлу Excel", "Прогноз по 50 клиентам", r.status_code == 200 and r.json()["summary"]["clients"] == 50)

    r = upload(t_an, "no_id.csv", csv_bytes(new_clients.drop(columns=[cfg["id_column"]]).head(20)))
    check("Файл без колонки номера клиента", "Отказ, код 422, сообщение о колонке", r.status_code == 422 and cfg["id_column"] in r.json()["detail"])

    r = client.post("/forecasts", headers=auth(t_an), files={"file": ("doc.pdf", b"%PDF-1.4", "application/pdf")})
    check("Файл неподдерживаемого формата", "Отказ, код 422", r.status_code == 422)

    bad = new_clients.head(100).copy()
    bad.loc[0:4, "Age"] = None                     # 5 строк с пропусками
    bad = pd.concat([bad, bad.iloc[10:13]])        # 3 повтора номера клиента
    bad = bad.assign(Surname="Иванов", RowNumber=range(len(bad)))  # персональные и служебные колонки
    r = upload(t_an, "dirty.csv", csv_bytes(bad))
    ok = r.status_code == 200 and r.json()["check"]["rows_in"] == 103 and r.json()["check"]["rows_out"] == 95 \
        and set(r.json()["check"]["dropped_columns"]) == {"RowNumber", "Surname"}
    check("Файл с пропусками, повторами и персональными колонками", "Отброшено 8 строк, фамилия и номер строки исключены", ok)

    partial = new_clients.drop(columns=["CreditScore"]).head(20)
    r = upload(t_an, "partial.csv", csv_bytes(partial))
    check("Файл без признака, на котором обучена модель", "Отказ, код 422 с названием признака", r.status_code == 422 and "CreditScore" in r.json()["detail"])

    r = upload(t_man, "new_clients.csv", csv_bytes(new_clients.head(20)))
    check("Загрузка файла менеджером", "Отказ, код 403", r.status_code == 403)

    # ---------- Результаты прогноза ----------
    r = client.get(f"/forecasts/{fid}/clients", headers=auth(t_an), params={"risk_group": "высокий", "page_size": 100})
    rows = r.json()["rows"] if r.status_code == 200 else []
    ok = r.status_code == 200 and rows and all(x["risk_group"] == "высокий" and x["probability"] >= 0.5 for x in rows)
    check("Фильтр таблицы по группе риска", "Только клиенты высокого риска, вероятность от 50 %", bool(ok))

    some_id = str(new_clients[cfg["id_column"]].iloc[0])
    r = client.get(f"/forecasts/{fid}/clients", headers=auth(t_an), params={"q": some_id})
    check("Поиск клиента по номеру", "Найден один клиент", r.status_code == 200 and r.json()["total"] == 1)

    top = client.get(f"/forecasts/{fid}/clients", headers=auth(t_an), params={"page_size": 1}).json()["rows"][0]
    r = client.get(f"/forecasts/{fid}/clients/{top['client_id']}", headers=auth(t_an))
    e = r.json() if r.status_code == 200 else {}
    ok = r.status_code == 200 and abs(e["base"] + sum(c["pp"] for c in e["contributions"]) / 100 - e["probability"]) < 1e-3
    check("Объяснение по клиенту", "Средний клиент плюс вклады признаков равны прогнозу клиента", ok)
    check("Рекомендация для клиента высокого риска", "Показано действие из справочника", r.status_code == 200 and bool(e.get("action")))

    r = client.get(f"/forecasts/{fid}/download", headers=auth(t_an), params={"risk_group": "высокий"})
    n_high = client.get(f"/forecasts/{fid}/clients", headers=auth(t_an), params={"risk_group": "высокий"}).json()["total"]
    csv = pd.read_csv(io.BytesIO(r.content), encoding="utf-8-sig") if r.status_code == 200 else pd.DataFrame()
    check("Выгрузка списка в CSV с фильтром", "Файл со всеми клиентами высокого риска", r.status_code == 200 and len(csv) == n_high)

    # ---------- Права доступа к прогнозам ----------
    r = client.get(f"/forecasts/{fid}", headers=auth(t_an2))
    check("Открытие чужого прогноза другим аналитиком", "Отказ, код 403", r.status_code == 403)
    r = client.get(f"/forecasts/{fid}", headers=auth(t_man))
    hist = client.get("/forecasts", headers=auth(t_man)).json()
    check("Менеджер до публикации", "Прогноза нет в списке, открыть нельзя (403)", r.status_code == 403 and all(h["id"] != fid for h in hist))
    r = client.post(f"/forecasts/{fid}/publish", headers=auth(t_an2))
    check("Публикация чужого прогноза", "Отказ, код 403", r.status_code == 403)
    r = client.post(f"/forecasts/{fid}/publish", headers=auth(t_an))
    r2 = client.get(f"/forecasts/{fid}", headers=auth(t_man))
    check("Публикация прогноза автором", "Менеджер видит и открывает прогноз", r.status_code == 200 and r2.status_code == 200)
    r = client.get(f"/forecasts/{fid}/download", headers=auth(t_man))
    check("Выгрузка CSV менеджером", "Файл выгружен", r.status_code == 200)
    client.post(f"/forecasts/{fid}/unpublish", headers=auth(t_an))
    r = client.get(f"/forecasts/{fid}", headers=auth(t_man))
    check("Снятие с публикации", "Менеджер снова не видит прогноз (403)", r.status_code == 403)
    r = client.get(f"/forecasts/{fid}", headers=auth(t_adm))
    check("Просмотр любого прогноза администратором", "Прогноз открыт", r.status_code == 200)
    r = client.get("/model", headers=auth(t_man))
    check("Страница «О модели» для менеджера", "Отказ, код 403", r.status_code == 403)

    # ---------- Пользователи ----------
    r = client.get("/users", headers=auth(t_an))
    check("Раздел «Пользователи» для аналитика", "Отказ, код 403", r.status_code == 403)
    r = client.post("/users", headers=auth(t_adm), json={"username": "t_new", "password": PASSWORD, "role": "manager"})
    check("Добавление пользователя администратором", "Пользователь создан и может войти", r.status_code == 200 and token("t_new") is not None)
    r = client.post("/users", headers=auth(t_adm), json={"username": "t_new2", "password": "123", "role": "manager"})
    check("Пароль короче 8 символов", "Отказ, код 422", r.status_code == 422)
    r = client.post("/users", headers=auth(t_adm), json={"username": "t_new", "password": PASSWORD, "role": "manager"})
    check("Повторный логин", "Отказ, код 422", r.status_code == 422)
    users = {u["username"]: u["id"] for u in client.get("/users", headers=auth(t_adm)).json()}
    r = client.patch(f"/users/{users['t_admin']}", headers=auth(t_adm), json={"is_active": False})
    check("Отключение администратором самого себя", "Отказ, код 422", r.status_code == 422)
    t_new = token("t_new")
    client.patch(f"/users/{users['t_new']}", headers=auth(t_adm), json={"is_active": False})
    r = client.get("/forecasts", headers=auth(t_new))
    check("Работа с токеном после отключения", "Отказ, код 401", r.status_code == 401)
    r = client.patch(f"/users/{users['t_analyst2']}", headers=auth(t_adm), json={"role": "manager"})
    r2 = client.post("/forecasts", headers=auth(t_an2), files={"file": ("a.csv", csv_bytes(new_clients.head(5)), "text/csv")})
    check("Смена роли аналитика на менеджера", "Загрузка файла после смены роли запрещена (403)", r.status_code == 200 and r2.status_code == 403)

    r = client.post("/users", headers=auth(t_adm), json={"username": "t_new3", "password": PASSWORD, "role": "admin"})
    check("Создание администратора через интерфейс", "Отказ, код 403", r.status_code == 403)
    r = client.patch(f"/users/{users['t_analyst']}", headers=auth(t_adm), json={"role": "admin"})
    check("Назначение роли администратора через интерфейс", "Отказ, код 403", r.status_code == 403)
    with session_scope() as s:
        crud.create_user(s, "t_admin2", PASSWORD, "admin")
    users = {u["username"]: u["id"] for u in client.get("/users", headers=auth(t_adm)).json()}
    r = client.patch(f"/users/{users['t_admin2']}", headers=auth(t_adm), json={"role": "analyst"})
    r2 = client.patch(f"/users/{users['t_admin2']}", headers=auth(t_adm), json={"password": "newpass123"})
    check("Изменение другого администратора", "Отказ, код 403 при смене роли и пароля", r.status_code == 403 and r2.status_code == 403)

    passed = sum(1 for x in results if x[3] == "пройден")
    out(f"\nПройдено {passed} из {len(results)} проверок\n")
    out("| № | Проверка | Ожидаемый результат | Итог |")
    out("|---|---|---|---|")
    for row in results:
        out("| " + " | ".join(row) + " |")

    # ---------- Прогноз на отложенных клиентах ----------
    out("\n## Прогноз на отложенных клиентах (факт ухода известен)")
    scored = main.forecast_data(fid)["scored"].copy()
    truth = full.set_index(full[cfg["id_column"]].astype(str))
    scored["fact"] = truth.loc[scored.index, cfg["target_column"]].values
    scored["balance"] = truth.loc[scored.index, "Balance"].values
    n, churned = len(scored), int(scored["fact"].sum())
    out(f"Клиентов: {n}, фактически ушли: {churned} ({churned / n:.1%})")
    out(f"Ожидаемый отток по системе: {scored['probability'].sum():.0f}")
    out("\n| Группа риска | Клиентов | Средняя вероятность | Фактически ушли |")
    out("|---|---|---|---|")
    for g in ["высокий", "средний", "низкий"]:
        part = scored[scored["risk_group"] == g]
        out(f"| {g} | {len(part)} | {part['probability'].mean():.1%} | {int(part['fact'].sum())} ({part['fact'].mean():.1%}) |")
    high = scored[scored["risk_group"] == "высокий"]
    out(f"\nВ группу высокого риска попали {int(high['fact'].sum())} из {churned} ушедших ({high['fact'].sum() / churned:.1%})")
    bal_all = scored.loc[scored["fact"] == 1, "balance"].sum()
    bal_high = high.loc[high["fact"] == 1, "balance"].sum()
    out(f"Остатки ушедших клиентов: {bal_all:,.0f}, из них у клиентов высокого риска {bal_high:,.0f} ({bal_high / bal_all:.1%})".replace(",", " "))

    out("\n| Первые клиенты списка (по приоритету) | Из них ушли | Доля ушедших | Найдено из всех ушедших | Остатки ушедших в списке |")
    out("|---|---|---|---|---|")
    for share in [0.05, 0.10, 0.20, 0.30]:
        k = int(n * share)
        part = scored.head(k)  # список уже отсортирован по приоритету
        hit = int(part["fact"].sum())
        bal = part.loc[part["fact"] == 1, "balance"].sum()
        out(f"| {k} ({share:.0%}) | {hit} | {hit / k:.1%} | {hit / churned:.1%} | {bal / bal_all:.1%} |")
    out(f"\nПри случайном выборе доля ушедших в любом списке около {churned / n:.1%}")

    # те же 20 % списка, но порядок только по вероятности ухода, без учёта остатка
    k = int(n * 0.20)
    out(f"\n| Первые {k} клиентов списка | Из них ушли | Доля ушедших | Найдено из всех ушедших | Остатки ушедших в списке |")
    out("|---|---|---|---|---|")
    for name, part in [("по приоритету (вероятность и остаток)", scored.head(k)),
                       ("только по вероятности ухода", scored.sort_values("probability", ascending=False).head(k))]:
        hit = int(part["fact"].sum())
        bal = part.loc[part["fact"] == 1, "balance"].sum()
        out(f"| {name} | {hit} | {hit / k:.1%} | {hit / churned:.1%} | {bal / bal_all:.1%} |")

    # ---------- Время ----------
    out("\n## Время операций (медиана трёх замеров)")
    big = full.drop(columns=[cfg["target_column"]])
    t1, _ = timed(lambda: upload(t_an, "new_clients.csv", csv_bytes(new_clients)))
    t2, r = timed(lambda: upload(t_an, "all_clients.csv", csv_bytes(big)))
    fid_big = r.json()["forecast_id"]
    client.get(f"/forecasts/{fid_big}/clients", headers=auth(t_an))  # первая загрузка в память
    t3, _ = timed(lambda: client.get(f"/forecasts/{fid_big}/clients", headers=auth(t_an), params={"risk_group": "высокий", "page": 2}))
    cid = client.get(f"/forecasts/{fid_big}/clients", headers=auth(t_an), params={"page_size": 1}).json()["rows"][0]["client_id"]
    t4, _ = timed(lambda: client.get(f"/forecasts/{fid_big}/clients/{cid}", headers=auth(t_an)))
    t5, _ = timed(lambda: client.get(f"/forecasts/{fid_big}/download", headers=auth(t_an)))
    t6, _ = timed(lambda: client.post("/auth/login", data={"username": "t_analyst", "password": PASSWORD}))
    out("| Операция | Время, с |")
    out("|---|---|")
    for name, t in [("Вход в систему", t6), (f"Прогноз по файлу на {len(new_clients)} клиентов", t1),
                    (f"Прогноз по файлу на {len(big)} клиентов", t2), ("Страница таблицы клиентов с фильтром", t3),
                    ("Объяснение по клиенту", t4), (f"Выгрузка CSV на {len(big)} клиентов", t5)]:
        out(f"| {name} | {t:.2f} |")

    import platform
    out(f"\nКомпьютер: {platform.platform()}, {platform.processor() or platform.machine()}, Python {platform.python_version()}")
    (ROOT / "tests" / "results.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"\nИтоги сохранены в {ROOT / 'tests' / 'results.md'}")


if __name__ == "__main__":
    run()