import React, { forwardRef, useEffect, useImperativeHandle, useRef, useState } from 'react';
import { Download, Loader2, VideoOff } from 'lucide-react';
import { getStoredAuthToken, isProtectedApiUrl } from '../utils/authStorage';

export interface AuthVideoHandle {
  seekTo: (seconds: number, autoPlay?: boolean) => void;
}

interface AuthVideoProps {
  src?: string | null;
  posterUrl?: string | null;
  className?: string;
  downloadFilename?: string;
  emptyLabel?: string;
  onTimeUpdateSeconds?: (seconds: number) => void;
}

export const AuthVideo = forwardRef<AuthVideoHandle, AuthVideoProps>(
  (
    {
      src,
      posterUrl,
      className = '',
      downloadFilename,
      emptyLabel = 'Video preview unavailable',
      onTimeUpdateSeconds,
    },
    ref
  ) => {
    const videoRef = useRef<HTMLVideoElement | null>(null);
    const needsAuth = isProtectedApiUrl(src || undefined);
    const [resolvedSrc, setResolvedSrc] = useState<string | undefined>(() =>
      needsAuth ? undefined : src || undefined
    );
    const [resolvedPoster, setResolvedPoster] = useState<string | undefined>(undefined);
    const [loading, setLoading] = useState<boolean>(Boolean(src && needsAuth));
    const [failed, setFailed] = useState<boolean>(false);

    useImperativeHandle(ref, () => ({
      seekTo(seconds: number, autoPlay = false) {
        const el = videoRef.current;
        if (!el || !Number.isFinite(seconds)) return;
        const clamped = Math.max(0, seconds);
        try {
          el.currentTime = clamped;
          if (autoPlay) {
            void el.play().catch(() => {
              // Autoplay may be blocked by browser policy; seeking still succeeds.
            });
          }
        } catch {
          // Ignore seek errors before metadata loads
        }
      },
    }));

    // Fetch protected video using Authorization Bearer header -> safe local Blob URL
    useEffect(() => {
      setFailed(false);
      if (!src) {
        setResolvedSrc(undefined);
        setLoading(false);
        return;
      }
      if (!isProtectedApiUrl(src)) {
        setResolvedSrc(src);
        setLoading(false);
        return;
      }

      let cancelled = false;
      let objectUrl: string | null = null;
      const controller = new AbortController();
      setLoading(true);
      setResolvedSrc(undefined);

      async function loadProtectedVideo() {
        const token = getStoredAuthToken();
        const headers: Record<string, string> = {};
        if (token) {
          headers.Authorization = `Bearer ${token}`;
        }
        try {
          const res = await fetch(src as string, {
            headers,
            signal: controller.signal,
          });
          if (!res.ok) {
            throw new Error(`HTTP ${res.status}`);
          }
          const blob = await res.blob();
          if (cancelled) return;
          objectUrl = URL.createObjectURL(blob);
          setResolvedSrc(objectUrl);
          setLoading(false);
        } catch (err) {
          if (!cancelled && !(err instanceof DOMException && err.name === 'AbortError')) {
            setFailed(true);
            setLoading(false);
            setResolvedSrc(undefined);
          }
        }
      }

      loadProtectedVideo();

      return () => {
        cancelled = true;
        controller.abort();
        if (objectUrl) {
          URL.revokeObjectURL(objectUrl);
        }
      };
    }, [src]);

    // Optional protected poster thumbnail fetch
    useEffect(() => {
      if (!posterUrl) {
        setResolvedPoster(undefined);
        return;
      }
      if (!isProtectedApiUrl(posterUrl)) {
        setResolvedPoster(posterUrl);
        return;
      }
      let cancelled = false;
      let posterObjectUrl: string | null = null;
      const controller = new AbortController();

      async function loadPoster() {
        const token = getStoredAuthToken();
        const headers: Record<string, string> = {};
        if (token) {
          headers.Authorization = `Bearer ${token}`;
        }
        try {
          const res = await fetch(posterUrl as string, {
            headers,
            signal: controller.signal,
          });
          if (!res.ok) return;
          const blob = await res.blob();
          if (cancelled) return;
          posterObjectUrl = URL.createObjectURL(blob);
          setResolvedPoster(posterObjectUrl);
        } catch {
          // Poster is optional; silently ignore
        }
      }

      loadPoster();

      return () => {
        cancelled = true;
        controller.abort();
        if (posterObjectUrl) {
          URL.revokeObjectURL(posterObjectUrl);
        }
      };
    }, [posterUrl]);

    if (loading) {
      return (
        <div
          className={`flex flex-col items-center justify-center gap-2 bg-slate-950/90 text-slate-400 text-xs font-mono min-h-[260px] ${className}`}
        >
          <Loader2 className="w-5 h-5 animate-spin text-emerald-400" />
          <span>Loading secure video stream...</span>
        </div>
      );
    }

    if (failed || !resolvedSrc) {
      return (
        <div
          className={`flex flex-col items-center justify-center gap-2.5 bg-slate-950/90 text-slate-400 text-xs font-mono min-h-[260px] px-4 text-center rounded-xl border border-slate-800 ${className}`}
        >
          <VideoOff className="w-6 h-6 text-slate-500" />
          <span>
            {failed && resolvedSrc
              ? 'Browser cannot decode this source video codec directly (H.264 annotated MP4 will play after processing).'
              : failed
              ? 'Unable to load video stream'
              : emptyLabel}
          </span>
          {resolvedSrc && downloadFilename && (
            <a
              href={resolvedSrc}
              download={downloadFilename}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-700 text-[11px] font-semibold text-slate-200 transition"
            >
              <Download className="w-3.5 h-3.5 text-emerald-400" />
              <span>Download Clip</span>
            </a>
          )}
        </div>
      );
    }

    return (
      <div className="relative group">
        <video
          ref={videoRef}
          src={resolvedSrc}
          poster={resolvedPoster}
          controls
          playsInline
          preload="metadata"
          onError={() => setFailed(true)}
          onTimeUpdate={(e) => {
            onTimeUpdateSeconds?.(e.currentTarget.currentTime);
          }}
          className={`w-full rounded-xl bg-black ${className}`}
        />
        {downloadFilename && (
          <a
            href={resolvedSrc}
            download={downloadFilename}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-slate-950/85 hover:bg-slate-900 border border-slate-700/80 text-[11px] font-semibold text-slate-200 transition absolute top-3 right-3 opacity-90 hover:opacity-100"
            title="Download video"
          >
            <Download className="w-3.5 h-3.5 text-emerald-400" />
            <span>Download MP4</span>
          </a>
        )}
      </div>
    );
  }
);

AuthVideo.displayName = 'AuthVideo';
