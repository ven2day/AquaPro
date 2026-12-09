"use client";

import { useEffect, useRef } from "react";

/**
 * Runs `callback` on an interval (`delayMs`) only while the browser tab is visible.
 * Clears the timer when hidden and fires `callback` once immediately when the tab
 * becomes visible again before resuming the interval.
 */
export function useVisibleInterval(callback: () => void, delayMs: number | null) {
  const savedCallback = useRef(callback);

  useEffect(() => {
    savedCallback.current = callback;
  }, [callback]);

  useEffect(() => {
    if (delayMs === null || delayMs <= 0 || typeof document === "undefined") {
      return;
    }

    let timerId: ReturnType<typeof setInterval> | null = null;

    const start = () => {
      if (timerId !== null) clearInterval(timerId);
      timerId = setInterval(() => {
        savedCallback.current();
      }, delayMs);
    };

    const stop = () => {
      if (timerId !== null) {
        clearInterval(timerId);
        timerId = null;
      }
    };

    const handleVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        savedCallback.current();
        start();
      } else {
        stop();
      }
    };

    if (document.visibilityState === "visible") {
      start();
    }

    document.addEventListener("visibilitychange", handleVisibilityChange);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", handleVisibilityChange);
    };
  }, [delayMs]);
}
