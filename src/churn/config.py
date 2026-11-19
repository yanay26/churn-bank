# Загрузка настроек из config/default.yaml и секретов из .env
from __future__ import annotations

from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]  # корень проекта (папка churn-bank)
DEFAULT_CONFIG = ROOT / "config" / "default.yaml"
RECOMMENDATIONS = ROOT / "config" / "recommendations.yaml"

load_dotenv(ROOT / ".env")  # секретный ключ и адрес базы данных


# Читает файл настроек и справочник рекомендаций, возвращает один словарь
def load_config(path=None) -> dict:
    with open(path or DEFAULT_CONFIG, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    if RECOMMENDATIONS.exists():
        with open(RECOMMENDATIONS, encoding="utf-8") as f:
            cfg["recommendations"] = yaml.safe_load(f)["recommendations"]
    return cfg


# Путь к папке или файлу из конфига. Относительные пути считаются от корня проекта
def resolve_path(cfg: dict, value: str) -> Path:
    p = Path(cfg["paths"].get(value, value))
    return p if p.is_absolute() else ROOT / p


# Все признаки из групп одним списком, в порядке групп
def all_features(cfg: dict) -> list:
    return [col for cols in cfg["feature_groups"].values() for col in cols]