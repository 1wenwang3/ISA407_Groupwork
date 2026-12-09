import { BilibiliBangumiContextTracker } from '../src/adapters/bilibili/contextTracker';
import { BilibiliCommentCollector } from '../src/adapters/bilibili/commentObserver';
import { BilibiliDanmakuCollector } from '../src/adapters/bilibili/danmakuObserver';
import { DetectionCoordinator } from '../src/core/detectionCoordinator';
import { ensureMaskStyle } from '../src/core/maskStyle';
import { STORAGE_KEYS } from '../src/shared/settings';

let tracker: BilibiliBangumiContextTracker | null = null;
let commentCollector: BilibiliCommentCollector | null = null;
let danmakuCollector: BilibiliDanmakuCollector | null = null;
let detectionCoordinator: DetectionCoordinator | null = null;
let unwatchSettings: (() => void) | null = null;

export default defineContentScript({
  matches: ['*://*.bilibili.com/*'],
  runAt: 'document_idle',
  main() {
    unwatchSettings?.();
    unwatchSettings = null;
    tracker?.stop();
    commentCollector?.stop();
    danmakuCollector?.stop();
    detectionCoordinator?.stop();

    // 遮罩样式必须先注入：判定只写属性，视觉靠 CSS，缺了它等于没遮。
    ensureMaskStyle();

    danmakuCollector = new BilibiliDanmakuCollector();
    commentCollector = new BilibiliCommentCollector();
    detectionCoordinator = new DetectionCoordinator(commentCollector, danmakuCollector);
    tracker = new BilibiliBangumiContextTracker();

    let lastEpId: string | null = null;
    tracker.subscribe((context) => {
      if (context.epId !== lastEpId) {
        lastEpId = context.epId;
        // Hard-reset detection context before collector reset/scan can emit
        // new-episode events, otherwise they could be tagged with the old ep.
        detectionCoordinator?.updateContext(context);
        commentCollector?.reset(context.epId);
        danmakuCollector?.reset(context.epId);
        return;
      }
      detectionCoordinator?.updateContext(context);
    });

    // Subscribe before collectors start so initial scan events are not lost.
    detectionCoordinator.start();
    tracker.start();
    commentCollector.start();
    danmakuCollector.start();

    // A token/backend fix must release items left queued by 401/403/config
    // failures instead of permanently holding them (or retry-storming).
    const retryAfterSettingsChange = () => {
      detectionCoordinator?.retryFailed();
    };
    const unwatchToken = storage.watch(STORAGE_KEYS.localToken, retryAfterSettingsChange);
    const unwatchUrl = storage.watch(STORAGE_KEYS.backendUrl, retryAfterSettingsChange);
    unwatchSettings = () => {
      unwatchToken();
      unwatchUrl();
    };

    console.log(
      '[spoiler-guard] T1-A context + comments + danmaku + detection coordinator started',
    );
  },
});
