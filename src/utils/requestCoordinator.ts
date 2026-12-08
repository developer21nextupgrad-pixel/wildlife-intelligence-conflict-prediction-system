export type ApiErrorKind = 'rate_limit' | 'connection' | 'other';

export interface ClassifiedApiError {
  kind: ApiErrorKind;
  status: number;
  retryAfterSeconds: number | null;
  userMessage: string;
}

export const RATE_LIMIT_USER_MESSAGE = 'API rate limit reached. Retrying shortly.';
export const BACKEND_UNAVAILABLE_USER_MESSAGE = 'Backend connection unavailable.';

export interface RateLimitedErrorLike {
  status?: number;
  retryAfterSeconds?: number | null;
  message?: string;
}

/**
 * Parse an HTTP Retry-After header (delta-seconds or HTTP-date) into clamped seconds.
 */
export function parseRetryAfterSeconds(
  headerValue: string | null | undefined,
  nowMs: number = Date.now(),
  maxSeconds: number = 120
): number | null {
  if (!headerValue) return null;
  const trimmed = headerValue.trim();
  if (!trimmed) return null;

  if (/^\d+(\.\d+)?$/.test(trimmed)) {
    const parsed = Math.ceil(Number(trimmed));
    if (!Number.isFinite(parsed) || parsed <= 0) return 1;
    return Math.min(maxSeconds, parsed);
  }

  const targetMs = Date.parse(trimmed);
  if (Number.isFinite(targetMs)) {
    const deltaSec = Math.ceil((targetMs - nowMs) / 1000);
    return Math.min(maxSeconds, Math.max(1, deltaSec));
  }

  return null;
}

/**
 * Compute retry delay in seconds for HTTP 429:
 * - Respects Retry-After when provided.
 * - Otherwise applies bounded exponential backoff (2s, 4s, 8s, 16s, capped at maxSeconds).
 */
export function computeRateLimitBackoffSeconds(
  attempt: number,
  retryAfterSeconds?: number | null,
  maxSeconds: number = 60,
  baseSeconds: number = 2
): number {
  if (
    typeof retryAfterSeconds === 'number' &&
    Number.isFinite(retryAfterSeconds) &&
    retryAfterSeconds > 0
  ) {
    return Math.min(Math.max(maxSeconds, retryAfterSeconds), Math.ceil(retryAfterSeconds));
  }
  const safeAttempt = Math.max(1, Math.floor(attempt));
  const raw = baseSeconds * Math.pow(2, safeAttempt - 1);
  return Math.min(maxSeconds, Math.max(1, Math.ceil(raw)));
}

/**
 * Classify an error thrown by apiBridge into an accurate user-facing category.
 */
export function classifyApiError(error: unknown): ClassifiedApiError {
  const errObj = error as RateLimitedErrorLike | null | undefined;
  const status = typeof errObj?.status === 'number' ? errObj.status : 0;
  const rawMessage =
    error instanceof Error
      ? error.message
      : typeof errObj?.message === 'string'
        ? errObj.message
        : 'Request failed.';
  const retryAfterSeconds =
    typeof errObj?.retryAfterSeconds === 'number' && Number.isFinite(errObj.retryAfterSeconds)
      ? errObj.retryAfterSeconds
      : null;

  if (status === 429 || /\bHTTP\s*429\b|rate limit/i.test(rawMessage)) {
    return {
      kind: 'rate_limit',
      status: 429,
      retryAfterSeconds,
      userMessage: RATE_LIMIT_USER_MESSAGE,
    };
  }

  if (
    status === 0 ||
    status === 502 ||
    status === 503 ||
    status === 504 ||
    /unable to reach|failed to fetch|network\s*error|backend connection unavailable/i.test(
      rawMessage
    )
  ) {
    return {
      kind: 'connection',
      status,
      retryAfterSeconds: null,
      userMessage: BACKEND_UNAVAILABLE_USER_MESSAGE,
    };
  }

  return {
    kind: 'other',
    status,
    retryAfterSeconds: null,
    userMessage: rawMessage,
  };
}

interface CacheEntry {
  value: unknown;
  expiresAt: number;
}

export interface RequestCoordinatorOptions {
  defaultTtlMs?: number;
  maxCacheEntries?: number;
  now?: () => number;
}

export interface CoordinatedGetOptions {
  ttlMs?: number;
  forceRefresh?: boolean;
  allowDuringCooldown?: boolean;
}

/**
 * Coordinates frontend GET requests to eliminate duplicate simultaneous fetches,
 * reuse short-lived responses across tab switches, invalidate on mutations,
 * and enforce a shared HTTP 429 cooldown window.
 */
export class RequestCoordinator {
  private readonly defaultTtlMs: number;
  private readonly maxCacheEntries: number;
  private readonly now: () => number;
  private readonly cache = new Map<string, CacheEntry>();
  private readonly inFlight = new Map<string, Promise<unknown>>();
  private cooldownUntilMs = 0;
  private consecutiveRateLimits = 0;

  constructor(options: RequestCoordinatorOptions = {}) {
    this.defaultTtlMs = options.defaultTtlMs ?? 15_000;
    this.maxCacheEntries = options.maxCacheEntries ?? 200;
    this.now = options.now ?? (() => Date.now());
  }

  getRemainingCooldownMs(): number {
    return Math.max(0, this.cooldownUntilMs - this.now());
  }

  getRemainingCooldownSeconds(): number {
    const remainingMs = this.getRemainingCooldownMs();
    return remainingMs > 0 ? Math.ceil(remainingMs / 1000) : 0;
  }

  isRateLimited(): boolean {
    return this.getRemainingCooldownMs() > 0;
  }

  getConsecutiveRateLimits(): number {
    return this.consecutiveRateLimits;
  }

  recordRateLimit(retryAfterSeconds?: number | null): number {
    this.consecutiveRateLimits += 1;
    const waitSeconds = computeRateLimitBackoffSeconds(
      this.consecutiveRateLimits,
      retryAfterSeconds
    );
    const nextUntil = this.now() + waitSeconds * 1000;
    if (nextUntil > this.cooldownUntilMs) {
      this.cooldownUntilMs = nextUntil;
    }
    return waitSeconds;
  }

  recordSuccess(): void {
    this.consecutiveRateLimits = 0;
    if (this.now() >= this.cooldownUntilMs) {
      this.cooldownUntilMs = 0;
    }
  }

  invalidateAll(): void {
    this.cache.clear();
  }

  invalidateMatching(predicate: (key: string) => boolean): void {
    for (const key of Array.from(this.cache.keys())) {
      if (predicate(key)) {
        this.cache.delete(key);
      }
    }
  }

  reset(): void {
    this.cache.clear();
    this.inFlight.clear();
    this.cooldownUntilMs = 0;
    this.consecutiveRateLimits = 0;
  }

  private setCache(key: string, value: unknown, ttlMs: number): void {
    if (ttlMs <= 0) return;
    if (this.cache.size >= this.maxCacheEntries && !this.cache.has(key)) {
      const oldestKey = this.cache.keys().next().value;
      if (oldestKey !== undefined) {
        this.cache.delete(oldestKey);
      }
    }
    this.cache.set(key, {
      value,
      expiresAt: this.now() + ttlMs,
    });
  }

  async executeGet<T>(
    key: string,
    fetcher: () => Promise<T>,
    options: CoordinatedGetOptions = {},
    createCooldownError?: (retryAfterSeconds: number) => Error
  ): Promise<T> {
    const ttlMs = options.ttlMs ?? this.defaultTtlMs;
    const forceRefresh = Boolean(options.forceRefresh);
    const allowDuringCooldown = Boolean(options.allowDuringCooldown ?? forceRefresh);
    const nowMs = this.now();

    if (!forceRefresh) {
      const cached = this.cache.get(key);
      if (cached && cached.expiresAt > nowMs) {
        return cached.value as T;
      }
      if (cached) {
        this.cache.delete(key);
      }
    }

    const existing = this.inFlight.get(key);
    if (existing && !forceRefresh) {
      return existing as Promise<T>;
    }

    if (!allowDuringCooldown && this.isRateLimited()) {
      const waitSec = this.getRemainingCooldownSeconds();
      throw (
        createCooldownError?.(waitSec) ??
        new Error(`${RATE_LIMIT_USER_MESSAGE} (retry in ${waitSec}s)`)
      );
    }

    let promise!: Promise<T>;
    promise = (async () => {
      try {
        const result = await fetcher();
        this.recordSuccess();
        this.setCache(key, result, ttlMs);
        return result;
      } finally {
        if (this.inFlight.get(key) === promise) {
          this.inFlight.delete(key);
        }
      }
    })();

    this.inFlight.set(key, promise);
    return promise;
  }
}
