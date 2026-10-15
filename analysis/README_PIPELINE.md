#!/usr/bin/env python3
"""京沪房价量化研究 — 方法论主线主控脚本.

正确的量化研究流程(三步走):
  ① 归因(Hedonic)      -> 找房价核心驱动因子(含完整计量检验)
  ② 样本外IC验证        -> 因子是否稳健(分牛熊/分年, 穿越周期)
  ③ ML/RL优化          -> 因子数量精简 + 权重优化

本脚本按此主线组织, 输出结构化报告. 各步的详细实现在:
  analysis/hedonic_attribution.py (①归因)
  analysis/factor_ic_backtest.py + ic_detailed.py (②IC验证)
  analysis/ml_prediction.py (③ML优化)
"""
