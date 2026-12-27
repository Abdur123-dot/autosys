# Probability calibration (test set)

Lower log loss and Brier score are better. Shipped: **Logistic Regression (uncalibrated)** (the calibrated model ships only if it is better on both log loss and Brier score and does not lower macro-F1).

| Model | log_loss | brier_score | accuracy | macro_f1 | top3_accuracy |
|---|---|---|---|---|---|
| Logistic Regression (uncalibrated) | 1.0767 | 0.4775 | 0.6337 | 0.5770 | 0.8545 |
| Logistic Regression (calibrated) | 1.1064 | 0.4910 | 0.6444 | 0.5344 | 0.8676 |
