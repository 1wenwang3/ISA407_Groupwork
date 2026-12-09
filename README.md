# Spoiler Guard 课程项目

本项目分析中文弹幕中的剧透，结合剧情揭晓时间与观众进度决定是否遮盖内容。MacBERT 用于离线分类评估，归一化实验使用字符级 TF-IDF 分类器。

## 检查入口

- [AI 使用提示词记录（英文）](prompts.md)
- [课程报告](report_2685764.pdf)
- [静态分类对比与鲁棒性分析报告](静态分类对比与鲁棒性分析报告.md)（TF-IDF / 冻结 BERT / 微调 MacBERT 对照、机制对比、鲁棒性与归一化挽回）
- [C 线进度感知实验小结](C线_进度感知实验小结.md)
- [B 组对齐说明与官方口径](B组对齐包/对齐说明.md)
- [项目代码架构](项目代码架构说明.md)
- [后端运行说明](spoiler-guard/backend/README.md)
- [浏览器扩展运行说明](spoiler-guard/extension/README.md)
- [MacBERT 测试指标及分数](spoiler-guard/backend/data/ml_models/macbert-run-01/)
- [归一化实验结果](鲁棒性测试交付/normalization_recovery_result.json)

## GitHub Release 附件（大文件，不进入 git）

| 附件 | 放置位置 |
| --- | --- |
| `model.safetensors` | `spoiler-guard/backend/data/ml_models/macbert-run-01/best/`（与 config.json 同目录） |
| `encoder.onnx` | `.models/bert-base-chinese/`（冻结 BERT 实验复现需要） |

## 复现归一化实验

以下命令从仓库根目录执行，使用 Python 3.12。实验读取同目录的测试集与已训练的 TF-IDF 模型。输出另存为本地文件，方便与提交结果对照。

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install scikit-learn==1.9.1 joblib==1.6.0 pypinyin==0.55.0
python 鲁棒性测试交付/normalization_recovery.py --out normalization_run.local
```

## 验证 MacBERT 推理

从课程项目的 GitHub Release 下载 `model.safetensors`，放入 `spoiler-guard/backend/data/ml_models/macbert-run-01/best/`，与 `config.json` 同目录。在上述虚拟环境中执行以下命令。

```bash
python -m pip install torch==2.15.0 transformers==5.27.0
cd spoiler-guard/backend
python -m pip install -e .
python -c 'from app.ml.models.macbert import MacBertConfig, MacBertSpoilerModel; m = MacBertSpoilerModel(MacBertConfig(model_path="data/ml_models/macbert-run-01/best")); print(m.predict_proba("六郎真实除了医术什么都会啊"))'
```

这条测试样本在保存的测试分数中，剧透概率约为 0.00460。运行进度检测时保留仓库顶层的 `episode_events_stage.csv`，后端从该表读取揭晓阶段和时间。
