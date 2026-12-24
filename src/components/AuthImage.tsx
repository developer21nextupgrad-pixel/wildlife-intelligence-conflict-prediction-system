import React, { useEffect, useState } from 'react';
import { getStoredAuthToken, isProtectedApiUrl } from '../utils/authStorage';
import { isApiRateLimited, recordApiRateLimit } from '../services/apiBridge';
import { parseRetryAfterSeconds } from '../utils/requestCoordinator';

interface AuthImageProps extends React.ImgHTMLAttributes<HTMLImageElement> {
  src?: string;
}

const MAX_PROTECTED_IMAGE_CACHE = 120;
const protectedImageBlobCache = new Map<string, Blob>();
const protectedImageInFlight = new Map<string, Promise<Blob>>();

function cacheProtectedBlob(key: string, blob: Blob): void {
  if (protectedImageBlobCache.size >= MAX_PROTECTED_IMAGE_CACHE && !protectedImageBlobCache.has(key)) {
    const oldestKey = protectedImageBlobCache.keys().next().value;
    if (oldestKey !== undefined) {
      protectedImageBlobCache.delete(oldestKey);
    }
  }
  protectedImageBlobCache.set(key, blob);
}

function fetchProtectedBlob(url: string, token: string | null): Promise<Blob> {
  const cacheKey = `${url}::${token ? 'auth' : 'anon'}`;
  const cached = protectedImageBlobCache.get(cacheKey);
  if (cached) {
    return Promise.resolve(cached);
  }
  const existing = protectedImageInFlight.get(cacheKey);
  if (existing) {
    return existing;
  }
  if (isApiRateLimited()) {
    return Promise.reject(new Error('HTTP 429'));
  }

  const headers: Record<string, string> = {};
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  let promise!: Promise<Blob>;
  promise = (async () => {
    try {
      const res = await fetch(url, { headers });
      if (res.status === 429) {
        const retryAfter = parseRetryAfterSeconds(res.headers.get('retry-after'));
        recordApiRateLimit(retryAfter);
        throw new Error('HTTP 429');
      }
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const blob = await res.blob();
      cacheProtectedBlob(cacheKey, blob);
      return blob;
    } finally {
      if (protectedImageInFlight.get(cacheKey) === promise) {
        protectedImageInFlight.delete(cacheKey);
      }
    }
  })();

  protectedImageInFlight.set(cacheKey, promise);
  return promise;
}

function mapAuthImageFailureLabel(statusCode: number | null): string {
  switch (statusCode) {
    case 401:
    case 403:
      return 'Sign-in required';
    case 404:
      return 'Image not found';
    case 429:
      return 'Rate limited';
    case 502:
    case 503:
    case 504:
      return 'Storage unavailable';
    default:
      return 'Image unavailable';
  }
}

export const AuthImage: React.FC<AuthImageProps> = ({ src, alt = '', className = '', onError, ...rest }) => {
  const needsAuth = isProtectedApiUrl(src);
  const [resolvedSrc, setResolvedSrc] = useState<string | undefined>(() =>
    needsAuth ? undefined : src
  );
  const [failed, setFailed] = useState(false);
  const [failureStatus, setFailureStatus] = useState<number | null>(null);

  useEffect(() => {
    setFailed(false);
    setFailureStatus(null);
    if (!src) {
      setResolvedSrc(undefined);
      return;
    }
    if (!isProtectedApiUrl(src)) {
      setResolvedSrc(src);
      return;
    }

    let cancelled = false;
    let objectUrl: string | null = null;

    async function loadProtectedImage() {
      const token = getStoredAuthToken();
      try {
        const blob = await fetchProtectedBlob(src as string, token);
        if (cancelled) return;
        objectUrl = URL.createObjectURL(blob);
        setResolvedSrc(objectUrl);
      } catch (err) {
        if (!cancelled) {
          const msg = err instanceof Error ? err.message : '';
          const match = /^HTTP\s+(\d{3})/.exec(msg);
          setFailureStatus(match ? Number(match[1]) : null);
          setFailed(true);
          setResolvedSrc(undefined);
        }
      }
    }

    loadProtectedImage();

    return () => {
      cancelled = true;
      if (objectUrl) {
        URL.revokeObjectURL(objectUrl);
      }
    };
  }, [src]);

  if (failed || (needsAuth && !resolvedSrc)) {
    const label = failed ? mapAuthImageFailureLabel(failureStatus) : 'Loading secure image...';
    return (
      <div
        role="img"
        aria-label={alt ? `${alt} (${label})` : label}
        className={`flex items-center justify-center text-center px-2 bg-slate-950/90 text-slate-500 text-[11px] font-mono ${className}`}
      >
        {label}
      </div>
    );
  }

  return (
    <img
      src={resolvedSrc}
      alt={alt}
      className={className}
      onError={(e) => {
        setFailed(true);
        onError?.(e);
      }}
      {...rest}
    />
  );
};
