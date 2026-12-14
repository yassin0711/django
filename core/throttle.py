import hashlib

from django.core.cache import cache


def too_many(name, identity, limit, seconds):
    """Count one attempt and tell whether `identity` has gone over the limit."""
    key = _key(name, identity)
    cache.add(key, 0, seconds)
    try:
        return cache.incr(key) > limit
    except ValueError:  # expired between the two calls
        return False


def reset(name, identity):
    cache.delete(_key(name, identity))


def _key(name, identity):
    return f"throttle:{name}:{hashlib.sha256(str(identity).encode()).hexdigest()}"
