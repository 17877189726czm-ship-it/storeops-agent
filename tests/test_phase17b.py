"""17B 连接参数、缓存计数及诊断隔离。"""
import pytest
from pydantic import ValidationError
from sqlalchemy.engine import make_url
from sqlalchemy.dialects.mysql import dialect

from app.cache import Cache
from app.config import Settings
from app.models import DailyMetric
from app.services import diagnosis


def test_mysql_credentials_round_trip():
    settings = Settings(_env_file=None, database_url="", db_backend="mysql",
                        mysql_user="a +b", mysql_password=" a+b#@:/%")
    url = make_url(settings.resolved_database_url)
    assert url.username == settings.mysql_user and url.password == settings.mysql_password


@pytest.mark.parametrize("name,value", [
    ("mysql_pool_size", 0), ("mysql_max_overflow", -1), ("mysql_io_timeout", 0),
    ("mysql_pool_timeout", 0), ("redis_max_connections", 0)])
def test_bounds(name, value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{name: value})


def test_mysql_money_columns():
    for column in (DailyMetric.revenue, DailyMetric.waste_cost):
        assert column.type.compile(dialect=dialect()) == "DOUBLE"


def test_nested_cache_counters():
    cache = Cache("")
    def load():
        return cache.remember("diag:1", lambda: {"count": 0}, 30)
    for _ in range(3):
        assert cache.remember("overview:1", load, 30) == {"count": 0}
    assert cache.info()["misses"] == 2 and cache.info()["hits"] == 2


def test_summary_subset_bypasses_cache(monkeypatch, db, latest_date, any_store):
    cache = Cache("")
    monkeypatch.setattr(diagnosis, "cache", cache)
    first = diagnosis.get_summary(db, latest_date)
    assert first == diagnosis.get_summary(db, latest_date)
    assert diagnosis.get_summary(db, latest_date, store_ids=[])["scanned_stores"] == 0
    assert diagnosis.get_summary(db, latest_date, store_ids=[any_store["id"]])["scanned_stores"] == 1
    assert cache.info()["hits"] == cache.info()["misses"] == 1
    cache.invalidate_prefix("diag:")
    assert diagnosis.get_summary(db, latest_date) == first
    assert cache.info()["misses"] == 2
