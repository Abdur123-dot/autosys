# Forecast model comparison

Rolling-origin evaluation: 30 parts, last 12 months, 1-step ahead, refit at each origin. MASE is scaled by the in-sample one-step naive MAE (MASE < 1 beats it). coverage_95 = share of actuals inside the 95% interval; parts_won = parts where the model had the lowest MASE.

Base winner: simplest of Naive, Croston, ARIMA, Prophet within 0.02 of the best median MASE (tied: Prophet).

Hybrid (Prophet + Croston fallback): Croston replaces Prophet when Prophet's 3-month forecast sums to 0 although the part sold in the last 12 months. It triggered in 53 of 360 forecasts (12 parts); not shipped: median MASE 0.538 is 0.038 worse than Prophet's 0.500 (more than the 0.02 tolerance).

Shipped model: **Prophet**.

| Model | MAE_mean | MAE_median | RMSE_mean | RMSE_median | MASE_mean | MASE_median | coverage_95 | parts_won |
|---|---|---|---|---|---|---|---|---|
| Naive | 1.381 | 1.333 | 1.932 | 1.779 | 0.861 | 0.731 | 0.958 | 5.000 |
| Croston | 1.259 | 1.161 | 1.460 | 1.291 | 0.796 | 0.685 | 0.969 | 4.000 |
| ARIMA | 1.181 | 1.087 | 1.426 | 1.282 | 0.757 | 0.611 | 0.969 | 4.000 |
| Prophet | 1.077 | 0.937 | 1.458 | 1.336 | 0.692 | 0.500 | 0.931 | 15.000 |
| Prophet + Croston fallback | 1.146 | 1.049 | 1.463 | 1.328 | 0.735 | 0.538 | 0.944 | 2.000 |
