# Diagnosis model comparison

Test set: 3,822 complaints. Winner: **Logistic Regression** (simplest model within 0.005 of the best 5-fold CV macro-F1; tied: Logistic Regression, Random Forest, Decision Tree, Random Forest (leaf>=5)). Shipped as: **Logistic Regression (uncalibrated)**.

| Model | cv_macro_f1 | accuracy | macro_precision | macro_recall | macro_f1 | top3_accuracy | best_params |
|---|---|---|---|---|---|---|---|
| Majority baseline | 0.034 | 0.157 | 0.020 | 0.125 | 0.034 | 0.471 | - |
| Logistic Regression | 0.577 | 0.634 | 0.599 | 0.588 | 0.577 | 0.855 | {"C": 1.0, "class_weight": "sqrt"} |
| Decision Tree | 0.574 | 0.634 | 0.597 | 0.589 | 0.576 | 0.850 | {"class_weight": "sqrt", "max_depth": null, "min_samples_leaf": 5} |
| Random Forest | 0.574 | 0.635 | 0.597 | 0.587 | 0.578 | 0.850 | {"class_weight": "sqrt", "max_depth": 20, "min_samples_leaf": 1} |
| Random Forest (leaf>=5) | 0.572 | 0.634 | 0.597 | 0.587 | 0.577 | 0.852 | {"class_weight": "sqrt", "max_depth": null, "min_samples_leaf": 5} |
| KNN | 0.550 | 0.643 | 0.622 | 0.535 | 0.546 | 0.842 | {"metric": "jaccard", "n_neighbors": 31, "weights": "distance"} |
