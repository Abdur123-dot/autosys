# Logistic Regression: class_weight comparison

Best C per option (by CV macro-F1), evaluated on the test set. CV chose **class_weight=sqrt**.

| class_weight | C | cv_macro_f1 | accuracy | macro_f1 | top3_accuracy | cooling_precision | cooling_recall | exhaust_precision | exhaust_recall |
|---|---|---|---|---|---|---|---|---|---|
| None | 10.000 | 0.549 | 0.644 | 0.566 | 0.866 | 0.394 | 0.140 | 0.446 | 0.256 |
| balanced | 10.000 | 0.556 | 0.592 | 0.546 | 0.850 | 0.201 | 0.581 | 0.132 | 0.651 |
| sqrt | 1.000 | 0.577 | 0.634 | 0.577 | 0.855 | 0.228 | 0.527 | 0.419 | 0.279 |
