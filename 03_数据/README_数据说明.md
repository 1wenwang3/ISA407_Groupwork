# 数据说明

## 本目录

`非自然死亡_事件库_校验整理版v5.xlsx` —— 53 个事件 / 161 个阶段的源工作簿（人工校验后的最终版）。
同一份工作簿在 `02_代码/spoiler-guard/backend/data/subtitles/ep_events/` 留有一份，
因为后端导入脚本按该路径读取，两者内容完全相同。

## 数据集

train / validation / test 三个 CSV、`split_manifest.json`、`dataset_statistics.json` 只有一份：

    02_代码/spoiler-guard/backend/data/ml/datasets/

脚本按 `data/ml/datasets` 读取（工作目录设为 `02_代码/spoiler-guard/backend`），不另存副本。

## 原始弹幕

十集弹幕 XML 在 `02_代码/spoiler-guard/backend/data/danmaku/ep01..ep10.danmaku.xml`，
由 yt-dlp 抓取，格式 `<d p="秒,模式,字号,颜色,时间戳,池,用户哈希,弹幕ID">文字</d>`。
放在原位置是为了 `app/cli/import_danmaku.py` 能直接跑通；导入报告见
`01_文档/技术笔记/danmaku_import_report.md`。

## 剧情原文

`02_代码/spoiler-guard/backend/data/story_sources/unnatural_death_s1.md` —— 十集剧情资料，
事件库的 evidence 与触发点台词都回溯到这里。

## 模型权重

- `02_代码/.models/bge-small-zh-v1.5/model.onnx` —— 零样本实验二使用
- MacBERT 权重 `model.safetensors` 体积 409 MB，作为 GitHub Release 附件单独提供，
  放入 `02_代码/spoiler-guard/backend/data/ml_models/macbert-run-01/best/` 后可复现推理
