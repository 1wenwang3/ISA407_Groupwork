import type { VideoState } from './contextTypes';

// Confirmed in docs/bilibili-dom-notes.md for the current bangumi test case.
const VIDEO_SELECTOR = '.bpx-player-video-wrap > video';

export function findBilibiliVideo(): HTMLVideoElement | null {
  return document.querySelector<HTMLVideoElement>(VIDEO_SELECTOR);
}

export function readVideoState(video: HTMLVideoElement): VideoState {
  const currentTimeMs = Number.isFinite(video.currentTime)
    ? Math.max(0, Math.round(video.currentTime * 1000))
    : 0;
  const durationMs = Number.isFinite(video.duration)
    ? Math.max(0, Math.round(video.duration * 1000))
    : null;
  const readyState = video.readyState;

  return {
    currentTimeMs,
    durationMs,
    paused: video.paused,
    readyState,
    progressReadable: readyState >= 2 && durationMs !== null,
  };
}

function throttle<T extends (...args: never[]) => void>(fn: T, waitMs: number): T {
  let lastRun = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let lastArgs: Parameters<T> | null = null;

  return ((...args: Parameters<T>) => {
    const now = Date.now();
    lastArgs = args;
    const remaining = waitMs - (now - lastRun);
    if (remaining <= 0) {
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
      lastRun = now;
      fn(...args);
      return;
    }
    if (timer === null) {
      timer = setTimeout(() => {
        timer = null;
        lastRun = Date.now();
        if (lastArgs) {
          fn(...lastArgs);
        }
      }, remaining);
    }
  }) as T;
}

export function bindVideoEvents(
  video: HTMLVideoElement,
  onUpdate: () => void,
): () => void {
  const throttledUpdate = throttle(onUpdate, 200);
  const onTimeUpdate = () => throttledUpdate();
  const immediateEvents: Array<keyof HTMLMediaElementEventMap> = [
    'seeked',
    'play',
    'pause',
    'loadedmetadata',
    'durationchange',
    'emptied',
    'ratechange',
  ];

  video.addEventListener('timeupdate', onTimeUpdate);
  for (const eventName of immediateEvents) {
    video.addEventListener(eventName, onUpdate);
  }

  return () => {
    video.removeEventListener('timeupdate', onTimeUpdate);
    for (const eventName of immediateEvents) {
      video.removeEventListener(eventName, onUpdate);
    }
  };
}

export function observeVideoReplacement(onVideoChanged: (video: HTMLVideoElement | null) => void): () => void {
  let lastVideo = findBilibiliVideo();

  const check = throttle(() => {
    const currentVideo = findBilibiliVideo();
    if (currentVideo !== lastVideo) {
      lastVideo = currentVideo;
      onVideoChanged(currentVideo);
    }
  }, 100);

  const observer = new MutationObserver(check);
  observer.observe(document.documentElement, {
    childList: true,
    subtree: true,
  });

  return () => observer.disconnect();
}
