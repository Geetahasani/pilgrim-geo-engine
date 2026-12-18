"""Config loading: YAML files in config/ plus secrets from .env / environment."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / "config"
OUTPUT_DIR = ROOT / "output"
DATA_DIR = ROOT / "data"

load_dotenv(ROOT / ".env")


@lru_cache(maxsize=None)
def load(name: str) -> dict:
    """Load config/<name>.yaml as a dict."""
    with open(CONFIG_DIR / f"{name}.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def env(key: str | None) -> str | None:
    """Return a secret from the environment, or None if unset/empty."""
    if not key:
        return None
    value = os.environ.get(key, "").strip()
    return value or None


def models() -> dict:
    return load("models")


def brands() -> list[dict]:
    return load("brands")["brands"]


def buyer_questions(active_only: bool = True) -> list[dict]:
    qs = load("buyer_questions")["questions"]
    return [q for q in qs if q.get("active", True)] if active_only else qs


def prompt_template() -> str:
    return load("buyer_questions")["prompt_template"]


def sources() -> dict:
    return load("sources")


def pilgrim_pages() -> list[dict]:
    return load("pilgrim_pages")["pages"]
