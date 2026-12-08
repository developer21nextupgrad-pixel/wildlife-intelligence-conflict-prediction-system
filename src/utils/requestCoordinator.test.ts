import test from 'node:test';
import assert from 'node:assert/strict';
import {
  BACKEND_UNAVAILABLE_USER_MESSAGE,
  RATE_LIMIT_USER_MESSAGE,
  RequestCoordinator,
  classifyApiError,
  computeRateLimitBackoffSeconds,
  parseRetryAfterSeconds,
} from './requestCoordinator';

test('parseRetryAfterSeconds parses delta-seconds and HTTP-date headers safely', () => {
  const now = Date.UTC(2026, 11, 8, 10, 0, 0);
  assert.equal(parseRetryAfterSeconds('15', now), 15);
  assert.equal(parseRetryAfterSeconds(' 42 ', now), 42);
  assert.equal(parseRetryAfterSeconds('0', now), 1);
  assert.equal(parseRetryAfterSeconds('999', now, 120), 120);
  assert.equal(parseRetryAfterSeconds('Tue, 08 Dec 2026 10:00:25 GMT', now), 25);
  assert.equal(parseRetryAfterSeconds('invalid-value', now), null);
  assert.equal(parseRetryAfterSeconds(null, now), null);
});

test('computeRateLimitBackoffSeconds respects Retry-After and falls back to bounded exponential backoff', () => {
  assert.equal(computeRateLimitBackoffSeconds(1, 18), 18);
  assert.equal(computeRateLimitBackoffSeconds(3, 7), 7);
  assert.equal(computeRateLimitBackoffSeconds(1, null, 30, 2), 2);
  assert.equal(computeRateLimitBackoffSeconds(2, null, 30, 2), 4);
  assert.equal(computeRateLimitBackoffSeconds(3, null, 30, 2), 8);
  assert.equal(computeRateLimitBackoffSeconds(4, null, 30, 2), 16);
  assert.equal(computeRateLimitBackoffSeconds(5, null, 30, 2), 30);
});

test('classifyApiError distinguishes HTTP 429, backend connection errors, and HTTP 409 conflicts', () => {
  const rateLimit = classifyApiError({
    status: 429,
    retryAfterSeconds: 12,
    message: 'HTTP 429: Rate limit exceeded (120 requests per 60s).',
  });
  assert.equal(rateLimit.kind, 'rate_limit');
  assert.equal(rateLimit.status, 429);
  assert.equal(rateLimit.retryAfterSeconds, 12);
  assert.equal(rateLimit.userMessage, RATE_LIMIT_USER_MESSAGE);

  const offline = classifyApiError({
    status: 0,
    message: 'Unable to reach WICPS FastAPI backend — Failed to fetch',
  });
  assert.equal(offline.kind, 'connection');
  assert.equal(offline.userMessage, BACKEND_UNAVAILABLE_USER_MESSAGE);

  const serviceUnavailable = classifyApiError({
    status: 503,
    message: 'Service Unavailable',
  });
  assert.equal(serviceUnavailable.kind, 'connection');
  assert.equal(serviceUnavailable.userMessage, BACKEND_UNAVAILABLE_USER_MESSAGE);

  const conflict = classifyApiError({
    status: 409,
    message: 'Cannot permanently delete animal identity CAN-001 because it has protected dependencies (5 audit review log(s)).',
  });
  assert.equal(conflict.kind, 'other');
  assert.equal(conflict.status, 409);
  assert.match(conflict.userMessage, /CAN-001/);
});

test('RequestCoordinator deduplicates concurrent identical GETs and caches within TTL', async () => {
  let clock = 1000;
  const coordinator = new RequestCoordinator({ defaultTtlMs: 10_000, now: () => clock });
  let fetchCount = 0;

  let resolveFetch!: (val: { items: string[] }) => void;
  const fetcher = () => {
    fetchCount += 1;
    return new Promise<{ items: string[] }>((resolve) => {
      resolveFetch = resolve;
    });
  };

  const p1 = coordinator.executeGet('GET:/animals', fetcher);
  const p2 = coordinator.executeGet('GET:/animals', fetcher);
  assert.equal(fetchCount, 1);

  resolveFetch({ items: ['LEO-001'] });
  const [r1, r2] = await Promise.all([p1, p2]);
  assert.deepEqual(r1, { items: ['LEO-001'] });
  assert.deepEqual(r2, { items: ['LEO-001'] });

  // Cached hit within TTL
  clock += 5000;
  const r3 = await coordinator.executeGet('GET:/animals', async () => {
    fetchCount += 1;
    return { items: ['SHOULD_NOT_RUN'] };
  });
  assert.equal(fetchCount, 1);
  assert.deepEqual(r3, { items: ['LEO-001'] });

  // Manual forceRefresh bypasses cache and runs fresh fetch
  const r4 = await coordinator.executeGet(
    'GET:/animals',
    async () => {
      fetchCount += 1;
      return { items: ['FRESH'] };
    },
    { forceRefresh: true }
  );
  assert.equal(fetchCount, 2);
  assert.deepEqual(r4, { items: ['FRESH'] });

  // Cache expiration after TTL
  clock += 11_000;
  const r5 = await coordinator.executeGet('GET:/animals', async () => {
    fetchCount += 1;
    return { items: ['EXPIRED_RELOAD'] };
  });
  assert.equal(fetchCount, 3);
  assert.deepEqual(r5, { items: ['EXPIRED_RELOAD'] });
});

test('RequestCoordinator enforces HTTP 429 cooldown for background requests while allowing manual refresh', async () => {
  let clock = 10_000;
  const coordinator = new RequestCoordinator({ defaultTtlMs: 10_000, now: () => clock });
  const waitSec = coordinator.recordRateLimit(15);
  assert.equal(waitSec, 15);
  assert.equal(coordinator.isRateLimited(), true);
  assert.equal(coordinator.getRemainingCooldownSeconds(), 15);

  let fetchCount = 0;
  await assert.rejects(
    () =>
      coordinator.executeGet(
        'GET:/incidents',
        async () => {
          fetchCount += 1;
          return [];
        },
        {},
        (sec) => new Error(`Cooldown active: ${sec}s`)
      ),
    /Cooldown active: 15s/
  );
  assert.equal(fetchCount, 0);

  // Manual forceRefresh is allowed to execute an explicit user refresh
  const manualRes = await coordinator.executeGet(
    'GET:/incidents',
    async () => {
      fetchCount += 1;
      return ['manual-ok'];
    },
    { forceRefresh: true }
  );
  assert.equal(fetchCount, 1);
  assert.deepEqual(manualRes, ['manual-ok']);

  // Once cooldown expires, normal requests resume
  clock += 16_000;
  assert.equal(coordinator.isRateLimited(), false);
});
