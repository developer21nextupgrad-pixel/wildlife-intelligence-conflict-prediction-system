import React, { useEffect, useRef, useState } from 'react';
import { getStoredAuthToken } from '../utils/authStorage';
import {
  getApiRateLimitCooldownMs,
  isApiRateLimited,
  recordApiRateLimit,
} from '../services/apiBridge';
import {
  computeRateLimitBackoffSeconds,
  parseRetryAfterSeconds,
} from '../utils/requestCoordinator';
import { CctvConnectionStatus } from '../types';
import { Pause, Play, VideoOff, Wifi, WifiOff } from 'lucide-react';

interface AuthCctvPreviewProps {
  previewUrl: string;
  cameraName: string;
  cameraCode: string;
  isMonitoring: boolean;
  connectionStatus: CctvConnectionStatus;
  pollIntervalMs?: number;
}

/**
 * Authenticated live CCTV preview viewer.
 *
 * Fetches annotated JPEG frames from the WICPS backend preview proxy using the
 * Bearer authorization header (never passing RTSP URLs, credentials, or auth tokens
 * in query parameters) and swaps revocable Blob URLs seamlessly with zero flicker.
 */
export const AuthCctvPreview: React.FC<AuthCctvPreviewProps> = ({
  previewUrl,
  cameraName,
  cameraCode,
  isMonitoring,
  connectionStatus,
  pollIntervalMs = 4000,
}) => {
  const [frameSrc, setFrameSrc] = useState<string | null>(null);
  const [paused, setPaused] = useState<boolean>(false);
  const [lastUpdatedLabel, setLastUpdatedLabel] = useState<string | null>(null);
  const [awaitingFrame, setAwaitingFrame] = useState<boolean>(false);
  const currentObjectUrlRef = useRef<string | null>(null);

  useEffect(() => {
    // Cleanup previous frame when camera stops monitoring
    if (!isMonitoring) {
      setAwaitingFrame(false);
      return;
    }
    if (paused) {
      return;
    }

    let cancelled = false;
    let timerId: ReturnType<typeof setTimeout> | null = null;
    let activeController: AbortController | null = null;
    let rateLimitHits = 0;

    const scheduleNext = (delayMs: number) => {
      if (!cancelled) {
        timerId = setTimeout(fetchFrame, Math.max(2000, delayMs));
      }
    };

    const fetchFrame = async () => {
      if (cancelled) return;
      if (typeof document !== 'undefined' && document.hidden) {
        scheduleNext(Math.max(5000, pollIntervalMs));
        return;
      }
      if (isApiRateLimited()) {
        const cooldownMs = getApiRateLimitCooldownMs();
        scheduleNext(Math.max(pollIntervalMs, cooldownMs + 500));
        return;
      }

      activeController = new AbortController();
      const token = getStoredAuthToken();
      const headers: Record<string, string> = {};
      if (token) {
        headers.Authorization = `Bearer ${token}`;
      }
      let nextDelayMs = Math.max(2000, pollIntervalMs);
      try {
        const res = await fetch(previewUrl, {
          headers,
          cache: 'no-store',
          signal: activeController.signal,
        });
        if (cancelled) return;
        if (res.status === 429) {
          rateLimitHits += 1;
          const retryAfter = parseRetryAfterSeconds(res.headers.get('retry-after'));
          const waitSec = recordApiRateLimit(retryAfter);
          setAwaitingFrame(true);
          if (rateLimitHits > 2) {
            return;
          }
          nextDelayMs = computeRateLimitBackoffSeconds(rateLimitHits, waitSec) * 1000;
        } else if (res.ok) {
          rateLimitHits = 0;
          const blob = await res.blob();
          if (cancelled) return;
          const nextUrl = URL.createObjectURL(blob);
          const prevUrl = currentObjectUrlRef.current;
          currentObjectUrlRef.current = nextUrl;
          setFrameSrc(nextUrl);
          setAwaitingFrame(false);
          setLastUpdatedLabel(
            new Date().toLocaleTimeString('en-IN', {
              hour: '2-digit',
              minute: '2-digit',
              second: '2-digit',
              hour12: false,
            })
          );
          if (prevUrl) {
            URL.revokeObjectURL(prevUrl);
          }
        } else {
          setAwaitingFrame(true);
        }
      } catch (err) {
        if (!cancelled && !(err instanceof DOMException && err.name === 'AbortError')) {
          setAwaitingFrame(true);
        }
      }
      scheduleNext(nextDelayMs);
    };

    fetchFrame();

    return () => {
      cancelled = true;
      if (timerId) clearTimeout(timerId);
      activeController?.abort();
    };
  }, [previewUrl, isMonitoring, paused, pollIntervalMs]);

  useEffect(() => {
    return () => {
      if (currentObjectUrlRef.current) {
        URL.revokeObjectURL(currentObjectUrlRef.current);
        currentObjectUrlRef.current = null;
      }
    };
  }, []);

  return (
    <div className="relative aspect-video w-full bg-slate-950 rounded-xl overflow-hidden border border-slate-800 group">
      {frameSrc && isMonitoring ? (
        <img
          src={frameSrc}
          alt={`Live preview from ${cameraName} (${cameraCode})`}
          className="w-full h-full object-cover"
        />
      ) : (
        <div className="w-full h-full flex flex-col items-center justify-center px-4 text-center bg-gradient-to-br from-slate-950 via-slate-900 to-slate-950">
          {!isMonitoring ? (
            <>
              <VideoOff className="w-8 h-8 text-slate-600 mb-2" />
              <p className="text-xs font-semibold text-slate-400">Live Monitoring Stopped</p>
              <p className="text-[11px] text-slate-500 mt-0.5">
                Start monitoring to connect via secure backend RTSP worker
              </p>
            </>
          ) : connectionStatus === 'error' ? (
            <>
              <WifiOff className="w-8 h-8 text-red-400/80 mb-2" />
              <p className="text-xs font-semibold text-red-300">Stream Disconnected</p>
              <p className="text-[11px] text-slate-400 mt-0.5">
                Background worker is attempting automatic reconnection
              </p>
            </>
          ) : (
            <>
              <Wifi className="w-8 h-8 text-sky-400 animate-pulse mb-2" />
              <p className="text-xs font-semibold text-sky-300">
                {connectionStatus === 'reconnecting'
                  ? 'Reconnecting to CCTV Stream...'
                  : awaitingFrame
                    ? 'Awaiting First Annotated Frame...'
                    : 'Connecting to CCTV Stream...'}
              </p>
              <p className="text-[11px] text-slate-500 mt-0.5">
                Frames are processed & annotated server-side
              </p>
            </>
          )}
        </div>
      )}

      {/* Top-left live indicator pill */}
      <div className="absolute top-2.5 left-2.5 flex items-center gap-1.5 px-2 py-0.5 rounded-md bg-slate-950/80 backdrop-blur-sm border border-slate-700/80 text-[10px] font-mono text-slate-200">
        <span
          className={`w-1.5 h-1.5 rounded-full ${
            isMonitoring && connectionStatus === 'online'
              ? 'bg-emerald-400 animate-pulse'
              : isMonitoring
                ? 'bg-amber-400 animate-pulse'
                : 'bg-slate-500'
          }`}
        />
        <span>{isMonitoring && connectionStatus === 'online' ? 'LIVE' : cameraCode}</span>
        {lastUpdatedLabel && isMonitoring && (
          <span className="text-slate-400 border-l border-slate-700 pl-1.5">
            {lastUpdatedLabel}
          </span>
        )}
      </div>

      {/* Bottom-right preview pause toggle */}
      {isMonitoring && (
        <button
          type="button"
          onClick={() => setPaused((p) => !p)}
          aria-label={paused ? `Resume preview for ${cameraName}` : `Pause preview for ${cameraName}`}
          className="absolute bottom-2.5 right-2.5 inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-slate-950/80 hover:bg-slate-900 border border-slate-700/80 text-[10px] font-semibold text-slate-200 transition"
        >
          {paused ? <Play className="w-3 h-3 text-emerald-400" /> : <Pause className="w-3 h-3 text-amber-400" />}
          <span>{paused ? 'Resume' : 'Pause'}</span>
        </button>
      )}
    </div>
  );
};
