from ..db import redis

# All-or-nothing: a rejected call does not consume any of the other counters.
_LUA = """
for i, k in ipairs(KEYS) do
  if tonumber(redis.call('GET', k) or '0') >= tonumber(ARGV[i]) then
    return math.max(redis.call('TTL', k), 1)
  end
end
for _, k in ipairs(KEYS) do
  if redis.call('INCR', k) == 1 then redis.call('EXPIRE', k, 60) end
end
return 0
"""


async def take(limits: dict[str, int]) -> int:
    """Returns 0 if allowed, else the number of seconds to wait."""
    return int(await redis.eval(_LUA, len(limits), *[f"rl:{k}" for k in limits], *limits.values()))
