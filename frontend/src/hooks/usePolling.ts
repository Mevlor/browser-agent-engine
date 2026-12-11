import { useEffect, useRef } from 'react';

/**
 * 轮询：页面隐藏时跳过请求，避免后台标签页堆积。
 * fn 通过 ref 保存，调用方无需 useCallback。
 */
export function usePolling(
  fn: () => void | Promise<void>,
  intervalMs: number,
  enabled = true,
  immediate = true,
) {
  const ref = useRef(fn);
  ref.current = fn;

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    let timer: number | undefined;

    const tick = async () => {
      if (document.hidden) {
        timer = window.setTimeout(tick, intervalMs);
        return;
      }
      try {
        await ref.current();
      } catch {
        // 错误由调用方自行提示，这里只保证轮询不中断
      } finally {
        if (!cancelled) timer = window.setTimeout(tick, intervalMs);
      }
    };

    if (immediate) {
      tick();
    } else {
      timer = window.setTimeout(tick, intervalMs);
    }
    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
    };
  }, [intervalMs, enabled, immediate]);
}
