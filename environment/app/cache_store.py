"""Redis cache adapter for pipeline results.

When REDIS_HOST is present in the environment this module talks
to a real Redis server over TCP through the redis-py client:
ping, delete, setex, get and sadd all run against that server.
When no cache host is configured, the same operations run
against a small in process store so local unit work can exercise
the same cache contract.  The live path is selected purely by
configuration, never by caller code.
"""

import json
import os
import time

try:
    import redis
except ImportError:
    redis = None

DEFAULT_TTL_SECONDS = 3600
KEY_PREFIX = "commerce:pipeline"


class CacheConfig:
    """Cache connection settings read from a mapping."""

    def __init__(self, host=None, port=6379, db=0, password=None):
        self.host = host
        self.port = int(port)
        self.db = int(db)
        self.password = password

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        return cls(
            host=env.get("REDIS_HOST"),
            port=env.get("REDIS_PORT", "6379"),
            db=env.get("REDIS_DB", "0"),
            password=env.get("REDIS_PASSWORD") or None,
        )

    @property
    def configured(self):
        return bool(self.host)

    def describe(self):
        return {"host": self.host, "port": self.port, "db": self.db,
                "configured": self.configured}


class ResultCache:
    """Caches one pipeline result summary and its order ids.

    Keys are namespaced under a fixed prefix.  The daily summary
    and the full result are stored as JSON strings with a TTL,
    and the order ids are stored as a set with the same TTL, so
    a reader can fetch the summary or test order membership
    without touching the database.
    """

    def __init__(self, client=None, prefix=KEY_PREFIX,
                 ttl_seconds=DEFAULT_TTL_SECONDS):
        self._client = client
        self.prefix = prefix
        self.ttl_seconds = int(ttl_seconds)
        self._memory = {}
        self._memory_sets = {}

    @classmethod
    def from_env(cls, env=None):
        config = CacheConfig.from_env(env)
        if not config.configured:
            return cls()
        if redis is None:
            raise RuntimeError(
                "redis driver is not installed; "
                "install requirements.lock")
        client = redis.Redis(
            host=config.host,
            port=config.port,
            db=config.db,
            password=config.password,
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=5,
        )
        return cls(client=client)

    @property
    def live(self):
        return self._client is not None

    @property
    def summary_key(self):
        return self.prefix + ":daily_summary"

    @property
    def result_key(self):
        return self.prefix + ":result"

    @property
    def orders_key(self):
        return self.prefix + ":order_ids"

    def ping(self):
        """True when the cache answers a ping."""
        if self.live:
            return bool(self._client.ping())
        return True

    def _delete(self, *keys):
        if self.live:
            return int(self._client.delete(*keys))
        removed = 0
        for key in keys:
            if self._memory.pop(key, None) is not None:
                removed += 1
            if self._memory_sets.pop(key, None) is not None:
                removed += 1
        return removed

    def _setex(self, key, value):
        if self.live:
            return bool(self._client.setex(key, self.ttl_seconds, value))
        self._memory[key] = (time.monotonic() + self.ttl_seconds, value)
        return True

    def _get(self, key):
        if self.live:
            return self._client.get(key)
        row = self._memory.get(key)
        if row is None:
            return None
        expires_at, value = row
        if time.monotonic() >= expires_at:
            del self._memory[key]
            return None
        return value

    def _sadd(self, key, members):
        if not members:
            return 0
        if self.live:
            added = int(self._client.sadd(key, *members))
            self._client.expire(key, self.ttl_seconds)
            return added
        bucket = self._memory_sets.setdefault(key, set())
        before = len(bucket)
        bucket.update(members)
        return len(bucket) - before

    def cache_result(self, result):
        """Store a pipeline result, replacing any previous entry.

        Stale keys are deleted first so a smaller later result
        never leaves order ids from an earlier run behind.  The
        summary is read back through get so the caller learns
        whether the round trip preserved it.
        """
        summary_text = json.dumps(result["daily_summary"],
                                  sort_keys=True)
        result_text = json.dumps(result, sort_keys=True)
        order_ids = sorted(result["orders"])
        self._delete(self.summary_key, self.result_key, self.orders_key)
        self._setex(self.summary_key, summary_text)
        self._setex(self.result_key, result_text)
        added = self._sadd(self.orders_key, order_ids)
        roundtrip = self._get(self.summary_key)
        return {
            "live": self.live,
            "summary_key": self.summary_key,
            "result_key": self.result_key,
            "orders_key": self.orders_key,
            "order_ids_cached": added,
            "ttl_seconds": self.ttl_seconds,
            "summary_roundtrip": roundtrip == summary_text,
        }

    def get_summary(self):
        """Cached daily summary rows, or None when absent."""
        text = self._get(self.summary_key)
        if text is None:
            return None
        return json.loads(text)

    def get_result(self):
        """Cached full result dict, or None when absent."""
        text = self._get(self.result_key)
        if text is None:
            return None
        return json.loads(text)

    def order_ids(self):
        """Order ids currently held in the cached set."""
        if self.live:
            return sorted(self._client.smembers(self.orders_key))
        return sorted(self._memory_sets.get(self.orders_key, set()))

    def clear(self):
        """Delete every key this cache owns."""
        return self._delete(self.summary_key, self.result_key,
                            self.orders_key)

    def close(self):
        """Close the live client connection, if there is one."""
        client = self._client
        self._client = None
        if client is not None:
            try:
                client.close()
            finally:
                self._memory.clear()
                self._memory_sets.clear()
