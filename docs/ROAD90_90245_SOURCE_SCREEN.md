# Command 90245 source screen

This supplements the earlier 125 recorded source references. These entries were screened at citation, publisher metadata, or catalogue level. Availability of a title or abstract is not equivalent to full-text review or successful replication. Do not treat author or provider return claims as evidence for this bot.

The directly checked datasets for this run were [PolyReplay's public sample and data schema](https://github.com/G0BLINDEV/polymarket-backtester-realistic/tree/6a2940e74f951cbd7d2099170b0d82de95855862/data), [Marketlens](https://github.com/marketlenstrade/polymarket-historical-data), and [the Bitstamp archive](https://github.com/ff137/bitstamp-btcusd-minute-data). The [OutcomeTick December 9 sample](https://github.com/Ligengxin96/polymarket-data-samples) was identified from public metadata and rejected by the protected-cohort check before its payload was downloaded. The [public Kalshi book sample](https://github.com/prieslei/kalshi-crypto-orderbook-dataset) still overlaps prior October research windows and was not used here.

### Translation into experiments

- Competing time horizons and quote survival motivated separately predicting onset, sufficient lead, and delayed quote availability. The staged result is compared with a direct classifier and the event-only baseline, on the same eligible observations.
- Quote and liquidity papers motivated testing top/depth imbalance and depth changes against momentum, exhaustion, cross-venue price context and the joint stack. Signed flow could not be transferred across these two book providers because the external sample has no matched executed-print feed.
- Regime and calibration research motivated fitting a past-only volatility gate and then calibrating it on a separate period. The closing model was compared against the same underlying price baseline on identical opportunities. Distance bands were inspected after assessment as a descriptive explanation.

## Execution latency and asynchronous lead–lag

- [Towards Generalizable Reinforcement Learning for Trade Execution](https://arxiv.org/abs/2307.11685)
- [TradeR: Practical Deep Hierarchical Reinforcement Learning for Trade Execution](https://arxiv.org/abs/2104.00620)
- [Universal Trading for Order Execution with Oracle Policy Distillation](https://arxiv.org/abs/2103.10860)
- [On Parametric Optimal Execution and Machine Learning Surrogates](https://arxiv.org/abs/2204.08581)
- [NAPLES;Mining the lead-lag Relationship from Non-synchronous and High-frequency Data](https://arxiv.org/abs/2002.00724)
- [A Cloud-Native Globally Distributed Financial Exchange Simulator for Studying Real-World Trading-Latency Issues at Planetary Scale](https://arxiv.org/abs/1909.12926)
- [C++ Design Patterns for Low-latency Applications Including High-frequency Trading](https://arxiv.org/abs/2309.04259)
- [Packets, Transactions and Queues: Design Principles for HFT Systems from a Measurement Study of CME Market Data](https://arxiv.org/abs/2609.32848)
- [Latency and Liquidity Risk](https://arxiv.org/abs/1908.03281)
- [Market Making with Stochastic Liquidity Demand: Simultaneous Order Arrival and Price Change Forecasts](https://arxiv.org/abs/2101.03086)
- [Interpretable ML for High-Frequency Execution](https://arxiv.org/abs/2307.04863)
- [Optimal Cross-Correlation Estimates from Asynchronous Tick-by-Tick Trading Data](https://arxiv.org/abs/2303.16153)
- [A Deterministic Limit Order Book Simulator with Hawkes-Driven Order Flow](https://arxiv.org/abs/2510.08085)
- [Exponential Kernels with Latency in Hawkes Processes: Applications in Finance](https://arxiv.org/abs/2101.06348)
- [Quantifying Price Improvement in Order Flow Auctions](https://arxiv.org/abs/2405.00537)
- [KineticSim: A Lightweight, High-Performance Execution Engine for Real-Time Market Simulators](https://arxiv.org/abs/2606.21784)
- [Fast Agent-Based Simulation Framework with Applications to Reinforcement Learning and the Study of Trading Latency Effects](https://arxiv.org/abs/2008.07871)
- [Optimal market making with persistent order flow](https://arxiv.org/abs/2003.05958)
- [CoinTossX: An open-source low-latency high-throughput matching engine](https://arxiv.org/abs/2102.10925)
- [Optimal Execution among $N$ Traders with Transient Price Impact](https://arxiv.org/abs/2501.09638)
- [No Tick-Size Too Small: A General Method for Modelling Small Tick Limit Order Books](https://arxiv.org/abs/2410.08744)
- [Mechanics of good trade execution in the framework of linear temporary market impact](https://arxiv.org/abs/1909.10464)
- [Order Book Queue Hawkes-Markovian Modeling](https://arxiv.org/abs/2107.09629)
- [Explicit Signal-Adaptive Sequential Optimal Execution Quotes](https://arxiv.org/abs/2605.24242)

## Order-book and price-response modeling

- [Deep Learning for Digital Asset Limit Order Books](https://arxiv.org/abs/2010.01241)
- [The Short-Term Predictability of Returns in Order Book Markets: a Deep Learning Perspective](https://arxiv.org/abs/2211.13777)
- [Estimation of an Order Book Dependent Hawkes Process for Large Datasets](https://arxiv.org/abs/2307.09077)
- [JAX-LOB: A GPU-Accelerated limit order book simulator to unlock large scale reinforcement learning for trading](https://arxiv.org/abs/2308.13289)
- [A Multi-Venue Solana/DeFi Microstructure Data Corpus: The RED-2400 Family v2](https://arxiv.org/abs/2610.00005)
- [Nonparametric Estimation of Self- and Cross-Impact](https://arxiv.org/abs/2510.06879)
- [Generative AI for End-to-End Limit Order Book Modelling: A Token-Level Autoregressive Generative Model of Message Flow Using a Deep State Space Network](https://arxiv.org/abs/2309.00638)
- [Decentralised Finance and Automated Market Making: Predictable Loss and Optimal Liquidity Provision](https://arxiv.org/abs/2309.08431)
- [Deep Limit Order Book Forecasting](https://arxiv.org/abs/2403.09267)
- [How to build a cross-impact model from first principles: Theoretical requirements and empirical results](https://arxiv.org/abs/2004.01624)
- [Pump and Dumps in the Bitcoin Era: Real Time Detection of Cryptocurrency Market Manipulations](https://arxiv.org/abs/2005.06610)
- [Measuring Arbitrage Losses and Profitability of AMM Liquidity](https://arxiv.org/abs/2404.05803)
- [When is cross impact relevant?](https://arxiv.org/abs/2305.16915)
- [The Cost of Misspecifying Price Impact](https://arxiv.org/abs/2306.00599)
- [Deep Attentive Survival Analysis in Limit Order Books: Estimating Fill Probabilities with Convolutional-Transformers](https://arxiv.org/abs/2306.05479)
- [Get Real: Realism Metrics for Robust Limit Order Book Market Simulations](https://arxiv.org/abs/1912.04941)
- [Optimal Fees for Liquidity Provision in Automated Market Makers](https://arxiv.org/abs/2508.08152)
- [The Anatomy of a Decentralized Prediction Market: Microstructure Evidence from the Polymarket Order Book](https://arxiv.org/abs/2604.24366)
- [Learning to simulate realistic limit order book markets from data as a World Agent](https://arxiv.org/abs/2210.09897)
- [Limit Order Book Simulation and Trade Evaluation with $K$-Nearest-Neighbor Resampling](https://arxiv.org/abs/2409.06514)
- [Asymptotic Normality for the Fourier spot volatility estimator in the presence of microstructure noise](https://arxiv.org/abs/2209.08967)
- [Optimal liquidation with temporary and permanent price impact, an application to cryptocurrencies](https://arxiv.org/abs/2303.10043)
- [The "double" square-root law: Evidence for the mechanical origin of market impact using Tokyo Stock Exchange data](https://arxiv.org/abs/2502.16246)
- [Adaptive trading strategies across liquidity pools](https://arxiv.org/abs/2008.07807)
- [Multi-Agent Reinforcement Learning in a Realistic Limit Order Book Market Simulation](https://arxiv.org/abs/2006.05574)
- [Bridging the Reality Gap in Limit Order Book Simulation](https://arxiv.org/abs/2603.24137)
- [Hawkes-Driven OTC Market Making: Volterra-Riccati Approximation](https://arxiv.org/abs/2608.02002)
- [Do price trajectory data increase the efficiency of market impact estimation?](https://arxiv.org/abs/2205.13423)
- [The Negative Drift of a Limit Order Fill](https://arxiv.org/abs/2407.16527)
- [FLAIR: A Metric for Liquidity Provider Competitiveness in Automated Market Makers](https://arxiv.org/abs/2306.09421)

## Volatility, forecasting and regimes

- [Forecasting day-ahead electricity prices: A review of state-of-the-art algorithms, best practices and an open-access benchmark](https://arxiv.org/abs/2008.08004)
- [Volatility has to be rough](https://arxiv.org/abs/2002.09215)
- [Continuous Hidden Markov Models for Equity Returns: Heavy-Tail Emission Families and Regime-Conditional Value-at-Risk](https://arxiv.org/abs/2606.23492)
- [Deep Smoothing of the Implied Volatility Surface](https://arxiv.org/abs/1906.05065)
- [Marginals Versus Copulas: Which Account For More Model Risk In Multivariate Risk Forecasting?](https://arxiv.org/abs/2109.10946)
- [Multi-regime Markov-switching models with time-varying transition probabilities: An application to U.S. Treasury yields](https://arxiv.org/abs/2605.14976)
- [(In)Efficient Market States and Rough Volatility Detected via Grunwald-Letnikov Fractional Derivative](https://arxiv.org/abs/2606.27932)
- [Option pricing under non-Markovian stochastic volatility models: A deep signature approach](https://arxiv.org/abs/2508.15237)
- [VOLatility Archive for Realized Estimates (VOLARE)](https://arxiv.org/abs/2602.19732)
- [Stealing Accuracy: Predicting Day-ahead Electricity Prices with Temporal Hierarchy Forecasting (THieF)](https://arxiv.org/abs/2508.11372)
- [Rough multifactor volatility for SPX and VIX options](https://arxiv.org/abs/2112.14310)
- [Fear and Volatility in Digital Assets](https://arxiv.org/abs/2010.15611)
- [Calibration of Local-Stochastic Volatility Models by Optimal Transport](https://arxiv.org/abs/1906.06478)
- [Inversion of Convex Ordering: Local Volatility Does Not Maximize the Price of VIX Futures](https://arxiv.org/abs/1910.05750)
- [tsbootstrap: Distribution-Free Uncertainty Quantification and Conformal Prediction for Time Series](https://arxiv.org/abs/2607.06690)
- [2T-POT Hawkes model for left- and right-tail conditional quantile forecasts of financial log-returns: out-of-sample comparison of conditional EVT models](https://arxiv.org/abs/2202.01043)
- [Implied Volatility Expansions for VIX Options in Forward Variance Models](https://arxiv.org/abs/2604.25123)
- [Multivariate Stochastic Volatility Models and Large Deviation Principles](https://arxiv.org/abs/2203.09015)

## Backtest controls and research data

- [López de Prado (2018), *Advances in Financial Machine Learning*](https://www.wiley.com/en-us/Advances+in+Financial+Machine+Learning-p-9781119482086)
- [Bailey & López de Prado (2014), "The Deflated Sharpe Ratio"](https://www.davidhbailey.com/dhbpapers/deflated-sharpe.pdf)
- [Harvey & Liu (2015), "Backtesting"](https://people.duke.edu/~charvey/Research/Published_Papers/P120_Backtesting.PDF)
- [Harvey, Liu & Zhu (2016), "…and the Cross-Section of Expected Returns"](https://people.duke.edu/~charvey/Research/Published_Papers/P118_and_the_cross.PDF)
- [Harvey & Liu (2018), "Detecting Repeatable Performance"](https://people.duke.edu/~charvey/Research/Published_Papers/P132_Detecting_repeatable_performance.pdf)
- [Bailey, Borwein, López de Prado & Zhu (2017), "The Probability of Backtest Overfitting"](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf)
- [Arnott, Harvey & Markowitz (2019), "A Backtesting Protocol in the Era of Machine Learning"](https://people.duke.edu/~charvey/Research/Published_Papers/P138_A_backtesting_protocol.pdf)
- [Bergmeir & Benítez (2012), "On the use of cross-validation for time series predictor evaluation"](https://doi.org/10.1016/j.ins.2011.12.028)
- [Nasdaq Data Link](https://data.nasdaq.com)
- [ECB Data Portal](https://data.ecb.europa.eu)

## International microstructure, timing and statistics
