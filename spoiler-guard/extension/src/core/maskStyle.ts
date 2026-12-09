/**
 * 遮罩样式注入。
 *
 * 判定结果只写一个属性 data-spoiler-guard-mask="true"，页面本身不会有任何变化；
 * 真正让观众「看不见」的必须是 CSS。这里用 blur 而不是 display:none，
 * 因为弹幕是在高速移动的，直接隐藏会让后排弹幕突然跳位，观感更差。
 *
 * 悬停可临时看清：课程演示和误遮兜底都需要这条路，否则观众没法自救。
 */

const STYLE_ID = 'spoiler-guard-mask-style';

const MASK_CSS = `
[data-spoiler-guard-mask="true"] {
  filter: blur(7px) !important;
  opacity: 0.55 !important;
  transition: filter 120ms ease-out, opacity 120ms ease-out;
}

[data-spoiler-guard-mask="true"]:hover {
  filter: blur(0) !important;
  opacity: 1 !important;
}
`;

export function ensureMaskStyle(): void {
  if (document.getElementById(STYLE_ID)) return;
  try {
    const style = document.createElement('style');
    style.id = STYLE_ID;
    style.textContent = MASK_CSS;
    (document.head ?? document.documentElement).appendChild(style);
  } catch {
    // 样式注入失败不该影响检测本身。
  }
}