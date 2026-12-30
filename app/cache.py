"""隔离数据库和运行模式的 JSON 缓存，聚合结果按代失效。"""
import hashlib
import json
import threading
import time
from collections import Counter, OrderedDict

from . import monitoring
from .config import settings


class Cache:
    def __init__(self, redis_url: str, default_ttl: int = 120, *, capacity=5000, namespace=None):
        self._default_ttl = default_ttl
        self._capacity = capacity
        self._memory = OrderedDict()
        self._lock = threading.Lock()
        # 总览内还会加载诊断，两层分开加锁，避免哈希碰撞导致嵌套死锁。
        self._stripes = [[threading.Lock() for _ in range(128)] for _ in range(2)]
        self._counts = Counter()
        self._versions = Counter()
        self._redis = None
        self._configured = bool(redis_url)
        self.backend = "memory"
        self._redis_error = ""
        db = hashlib.sha256(settings.resolved_database_url.encode()).hexdigest()[:16]
        self._prefix = f"{namespace or settings.cache_namespace}:{db}:{int(settings.auth_enabled)}:"
        if redis_url:
            try:
                import redis
                pool = redis.BlockingConnectionPool.from_url(
                    redis_url, decode_responses=True, timeout=1,
                    max_connections=settings.redis_max_connections,
                    socket_connect_timeout=1, socket_timeout=1)
                client = redis.Redis(connection_pool=pool)
                client.ping()
                self._redis = client
                self.backend = "redis"
            except Exception as exc:
                self._fallback(exc)

    def _fallback(self, exc):
        monitoring.cache_failure(exc)
        # 断线后本进程保持本地模式，重启后重新连接，避免反复读取旧值。
        with self._lock:
            self._redis_error = type(exc).__name__
            self._redis = None
            self.backend = "memory"
            self._counts["errors"] += 1

    def aggregate_key(self, prefix, *parts):
        generation = None
        client = self._redis
        if client is not None:
            try:
                generation = int(client.get(self._prefix + "version:" + prefix) or 0)
            except Exception as exc:
                self._fallback(exc)
        if generation is None:
            with self._lock:
                generation = self._versions[prefix]
        return f"{prefix}{generation}:" + json.dumps(parts, ensure_ascii=False)

    def _read(self, key):
        client = self._redis
        if client is not None:
            try:
                return client.get(self._prefix + key)
            except Exception as exc:
                self._fallback(exc)
        with self._lock:
            item = self._memory.get(key)
            if item and item[0] > time.monotonic():
                self._memory.move_to_end(key)
                return item[1]
            self._memory.pop(key, None)
        return None

    def get_json(self, key):
        return self._lookup(key, count_miss=True)

    def _lookup(self, key, *, count_miss):
        backend = self.backend
        raw = self._read(key)
        try:
            value = json.loads(raw) if raw is not None else None
        except json.JSONDecodeError:
            value = None
        if value is not None or count_miss:
            if self.backend == backend:
                monitoring.cache_read(backend, value is not None)
            with self._lock:
                self._counts["hits" if value is not None else "misses"] += 1
        return value

    def set_json(self, key, value, ttl=None):
        ttl = self._default_ttl if ttl is None else ttl
        if ttl <= 0:
            return self.delete(key)
        raw = json.dumps(value, ensure_ascii=False, default=str)
        client = self._redis
        if client is not None:
            try:
                client.set(self._prefix + key, raw, ex=ttl)
                return
            except Exception as exc:
                self._fallback(exc)
        with self._lock:
            self._memory[key] = (time.monotonic() + ttl, raw)
            self._memory.move_to_end(key)
            if len(self._memory) > self._capacity:
                self._memory.popitem(last=False)
                self._counts["evictions"] += 1

    def remember(self, key, loader, ttl):
        # 热读直接返回。首次未命中仅在锁内复查时计数，避免重复统计。
        result = self._lookup(key, count_miss=False)
        if result is not None:
            return result
        stripes = self._stripes[int(key.startswith("diag:"))]
        with stripes[hash(key) % len(stripes)]:
            result = self.get_json(key)
            if result is None:
                result = loader()
                self.set_json(key, result, ttl)
            return result

    def delete(self, key):
        client = self._redis
        if client is not None:
            try:
                client.delete(self._prefix + key)
            except Exception as exc:
                self._fallback(exc)
        with self._lock:
            self._memory.pop(key, None)

    def invalidate_prefix(self, prefix):
        count = 0
        client = self._redis
        if client is not None:
            try:
                if prefix in ("overview:", "diag:", "qa-stats:"):
                    client.incr(self._prefix + "version:" + prefix)
                else:
                    for key in client.scan_iter(match=self._prefix + prefix + "*", count=200):
                        count += client.delete(key)
            except Exception as exc:
                self._fallback(exc)
        with self._lock:
            self._versions[prefix] += 1
            # 问答统计仅作为管理员总览的版本号，没有独立的数据键。
            if prefix == "qa-stats:":
                return count
            for key in [k for k in self._memory if k.startswith(prefix)]:
                del self._memory[key]
                count += 1
        return count

    @property
    def degraded(self):
        return self._configured and self._redis is None

    def ready(self):
        """显式配置 Redis 时，内存降级不能通过部署就绪检查。"""
        if not self._configured:
            return True
        client = self._redis
        try:
            return client is not None and bool(client.ping())
        except Exception:
            return False

    def info(self):
        with self._lock:
            return dict(backend=self.backend, redis_configured=self._configured,
                        redis_error=self._redis_error, memory_keys=len(self._memory),
                        **{k: self._counts[k] for k in ("hits", "misses", "errors", "evictions")})


cache = Cache(settings.redis_url, settings.cache_ttl_seconds)
