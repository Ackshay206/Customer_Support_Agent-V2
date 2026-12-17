"""Tests for the database helpers that need no database (test_db_live.py has the ones that do)."""
import pytest

from app import config, db


@pytest.mark.parametrize("url", [
    "postgresql://postgres:postgres@localhost:5432/postgres",
    "postgresql://postgres:postgres@db:5432/postgres",
])
def test_stub_models_may_use_a_local_database(monkeypatch, url):
    monkeypatch.setattr(config, "STUB_MODELS", True)
    monkeypatch.setenv("DATABASE_URL", url)
    db.refuse_stub_on_shared_database()


def test_stub_models_refuse_a_shared_database(monkeypatch):
    monkeypatch.setattr(config, "STUB_MODELS", True)
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:secret@aws-0-us-east-1.pooler.supabase.com:6543/postgres")
    with pytest.raises(RuntimeError, match="local database"):
        db.refuse_stub_on_shared_database()


def test_real_models_may_use_any_database(monkeypatch):
    monkeypatch.setattr(config, "STUB_MODELS", False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:secret@aws-0-us-east-1.pooler.supabase.com:6543/postgres")
    db.refuse_stub_on_shared_database()
