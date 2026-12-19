# 宏观驱动投资决策看板 v11（美国）

按《REVIEW_宏观驱动投资决策框架_修改意见.md》重建的 v10 后继版本，已删除中国部分。每个美股交易日收盘后由 GitHub Actions 运行 `pipeline.py`，结果发布到 GitHub Pages。

看板：https://zhadogrp.github.io/macro-regime-dashboard/

## 设置

1. 在 https://fred.stlouisfed.org/docs/api/api_key.html 免费申请 FRED API key。
2. 仓库 Settings → Secrets and variables → Actions → New repository secret，名称 `FRED_API_KEY`。
3. Actions → Daily macro regime dashboard → Run workflow。

未设置密钥时，工作流只发布仓库里的快照 `public/data.json`，不更新数据。原因是 FRED 网页 CSV 接口会拦截 GitHub Actions 的请求，只有 API 可以访问。

本地运行（macOS）：

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export FRED_API_KEY=你的key
python pipeline.py && python3 -m http.server 8765 -d public
```

## 与 v10 的差异（对应修改意见）

| 修改意见 | v11 实现 |
|---|---|
| P0 实时数据与发布滞后 | 有 key 时，宏观月度序列取 ALFRED 首发值（`output_type=4`），缺失部分用最新值补齐；所有月度数据在参考月之后 1 个月月末才计入，HLW 估计约 5 个月后计入 |
| P0 验证层 | 2009 年起 walk-forward 月度回测，基准为 1/N、60/40、风险预算 SAA、SAA+风控；扣 10bp 单边成本；用 32 组参数做 CSCV 回测过拟合概率（PBO）检验 |
| P0 模块六 | 风险预算 SAA（Ledoit-Wolf 收缩协方差，60 个月），TAA 在 SAA 上 ±50% 内倾斜，再叠加波动率目标和回撤预算；偏离超过 5% 才再平衡；不再使用两年样本均值做均值-方差优化 |
| P0 现金资产 | 加入 BIL；BTC/ETH 移出宏观排序 |
| 验证关口 | TAA 只有在样本外夏普高于 SAA+风控且 PBO<0.5 时才进入推荐权重，否则只作参考 |
| P1 象限硬切换 | 3 个月平滑、3 个月变化；越过历史 25% 分位死区并连续 2 个月确认才切换；同时输出象限概率；显示 HLW 产出缺口作为水平维度 |
| P1 增长/通胀代理 | 增长 = CFNAI、工业生产、非农、实际收入、失业率改善、OECD 综合领先指标（CLI−100，权重 2，其余 5 项各为 1，即约占 29%；权重为先验设定，看板列出 0/0.5/1/2/3 的回测敏感性，PBO 网格含权重 1 与 2）；另显示 OECD 官方相位（CLI 相对 100 × 月变化方向：扩张/下行/放缓/复苏）；通胀 = CPI、核心 CPI、核心 PCE、核心 CPI 3 个月年化；去掉 PPIACO |
| P1 政策评分 | 泰勒规则缺口（HLW r*、核心 PCE、奥肯法则产出缺口），按 1985 年以来历史分位分五档；资产负债表看 26 周变化 |
| P1 模块三 | 近端远期利差 NTFS ≈ (2×2Y − 1Y) − 3M、EBP、实际利率与美元 3 个月变化，全部用扩展窗口历史分位 |
| P1 利率状态模型 | 统计跳跃模型（K=4，跳跃惩罚），去掉 PMI/EPS 填 0 的做法；前向收益用非重叠 13 周样本 |
| P2 技术分 | 用时间序列动量（12 个月超额收益 ÷ 波动）代替手工技术状态；宏观分与动量分的权重按滚动 IC 分配 |
| P2 股债相关性 | 252 日与 36 个月滚动相关，以及通胀/增长波动 |
| 数据来源 | 新增 OECD SDMX（美国 CLI，振幅调整） |
| 交叉核验 | 10 年美债：FRED 对照美国财政部；CPI：FRED 对照 BLS |
| 删除 | 中国模块（AKShare、LPR/MLF、社融等） |

## 已知限制

- NTFS 用 1 年和 2 年收益率近似 18 个月远期，不是 Engstrom-Sharpe 原始的零息曲线口径。
- Wu-Xia 影子利率当前无法稳定获取，零利率时期的政策缺口会低估宽松程度。
- ETF 历史从 2003–2007 年开始，回测区间约 17 年，象限条件收益样本有限，所以做了收缩。
- 跳跃模型的状态用全样本标准化，属描述性；λ 按“中位持续期 ≥ 8 周”选取。
- OECD CLI 来自 OECD SDMX API，没有历史版本可取；CLI 末端会随新数据大幅修订（含趋势滤波），回测中这一分项存在前视偏差。
- Yahoo Finance 是非官方数据源。
- 本工具用于研究，不构成投资建议。

## 文献

- Greetham & Hartnett (2004), The Investment Clock, Merrill Lynch.
- Ilmanen, Maloney & Ross (2014), Exploring Macroeconomic Sensitivities, JPM.
- Kritzman, Page & Turkington (2012), Regime Shifts, FAJ. https://doi.org/10.2469/faj.v68.n3.3
- Croushore & Stark (2001), A Real-Time Data Set for Macroeconomists, J. Econometrics.
- Engstrom & Sharpe (2019), The Near-Term Forward Yield Spread as a Leading Indicator, FAJ.
- Gilchrist & Zakrajšek (2012), Credit Spreads and Business Cycle Fluctuations, AER. https://dx.doi.org/10.1257/aer.102.4.1692
- Holston, Laubach & Williams (2023), Measuring the Natural Rate of Interest after COVID-19, NY Fed.
- Moskowitz, Ooi & Pedersen (2012), Time Series Momentum, JFE.
- Ledoit & Wolf (2004), Honey, I Shrunk the Sample Covariance Matrix, JPM.
- DeMiguel, Garlappi & Uppal (2009), Optimal Versus Naive Diversification, RFS.
- Shu, Yu & Mulvey (2024), Downside Risk Reduction Using Regime-Switching Signals: A Statistical Jump Model Approach. https://arxiv.org/abs/2402.05272
- Bailey, Borwein, López de Prado & Zhu (2015), The Probability of Backtest Overfitting, J. Computational Finance.
