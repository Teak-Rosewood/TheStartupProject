import { useEffect, useRef, type RefObject } from "react";
import type { ReadingProgress } from "./types.js";

/**
 * Counts what the server's reading receipt needs: seconds the page was visible, how far down the
 * article the reader got, and whether they reached its end. Progress only moves forward; the server
 * caps dwell by real time anyway, so this is honest bookkeeping rather than enforcement.
 */
export class ReadingTracker {
  private visibleSince: number | null;
  private dwellMs = 0;
  private maxScroll = 0;
  private end = false;

  constructor(now: number, visible = true) {
    this.visibleSince = visible ? now : null;
  }

  setVisible(visible: boolean, now: number): void {
    if (visible && this.visibleSince === null) this.visibleSince = now;
    if (!visible && this.visibleSince !== null) {
      this.dwellMs += now - this.visibleSince;
      this.visibleSince = null;
    }
  }

  /** `top` and `height` of the article relative to the viewport, and the viewport height. */
  observe(top: number, height: number, viewport: number): void {
    const seen = height <= 0 ? 1 : (viewport - top) / height;
    const s = Math.min(1, Math.max(0, seen));
    if (s > this.maxScroll) this.maxScroll = s;
    if (s >= 0.98) this.end = true;
  }

  progress(now: number): ReadingProgress {
    const open = this.visibleSince === null ? 0 : now - this.visibleSince;
    return { dwell: (this.dwellMs + open) / 1000, scroll: this.maxScroll, reachedEnd: this.end };
  }
}

export interface ReadingProgressOptions {
  /** How often to report while the page is open (default 15 s). */
  intervalMs?: number;
  /** Set false to stop tracking, e.g. for a paywalled preview, which never counts as read. */
  enabled?: boolean;
  /** What is being read. When it changes, counting starts again from nothing. */
  contentKey?: string;
}

/**
 * Tracks reading of the element in `ref` and calls `onProgress` every `intervalMs`, when the end
 * is first reached and when the page is hidden. Wire `onProgress` to `ReaderApi.ping`.
 */
export function useReadingProgress(
  ref: RefObject<HTMLElement | null>,
  onProgress: ((p: ReadingProgress) => void) | undefined,
  { intervalMs = 15000, enabled = true, contentKey }: ReadingProgressOptions = {},
): void {
  const callback = useRef(onProgress);
  callback.current = onProgress;

  useEffect(() => {
    if (!enabled || typeof window === "undefined") return;
    const tracker = new ReadingTracker(Date.now(), document.visibilityState !== "hidden");
    let reportedEnd = false;
    const report = () => callback.current?.(tracker.progress(Date.now()));
    const measure = () => {
      const el = ref.current;
      if (!el) return;
      const box = el.getBoundingClientRect();
      tracker.observe(box.top, box.height, window.innerHeight);
      if (!reportedEnd && tracker.progress(Date.now()).reachedEnd) {
        reportedEnd = true;
        report();
      }
    };
    const onVisibility = () => {
      const visible = document.visibilityState !== "hidden";
      tracker.setVisible(visible, Date.now());
      if (!visible) report();
    };
    measure();
    window.addEventListener("scroll", measure, { passive: true });
    window.addEventListener("resize", measure);
    document.addEventListener("visibilitychange", onVisibility);
    const timer = window.setInterval(() => {
      measure();
      report();
    }, intervalMs);
    return () => {
      window.removeEventListener("scroll", measure);
      window.removeEventListener("resize", measure);
      document.removeEventListener("visibilitychange", onVisibility);
      window.clearInterval(timer);
    };
  }, [ref, intervalMs, enabled, contentKey]);
}
