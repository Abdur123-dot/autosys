# MASE per part (rolling origin, last 12 months)

Lower is better; below 1 beats the in-sample naive forecast. Part names are illustrative.

| Part | Naive | Croston | ARIMA | Prophet | Prophet + Croston fallback | pct_zero_months | demand_class | best |
|---|---|---|---|---|---|---|---|---|
| BRK-2001 | 0.581 | 0.453 | 0.445 | 0.500 | 0.500 | 29.412 | intermittent | ARIMA |
| BRK-2002 | 0.447 | 0.685 | 0.135 | 0.153 | 0.359 | 39.216 | intermittent | ARIMA |
| BRK-2003 | 3.760 | 4.092 | 4.609 | 4.116 | 4.116 | 58.824 | intermittent | Naive |
| BRK-2004 | 0.938 | 1.029 | 1.152 | 1.089 | 1.089 | 25.490 | intermittent | Naive |
| BRK-2006 | 0.739 | 0.626 | 0.599 | 0.498 | 0.498 | 33.333 | intermittent | Prophet |
| COO-6002 | 0.704 | 0.747 | 0.783 | 0.472 | 0.610 | 64.706 | lumpy | Prophet |
| COO-6003 | 1.022 | 0.685 | 0.686 | 0.565 | 0.565 | 25.490 | lumpy | Prophet |
| COO-6004 | 0.966 | 0.571 | 0.575 | 0.573 | 0.511 | 31.372 | intermittent | Prophet + Croston fallback |
| COO-6005 | 0.931 | 0.690 | 0.740 | 0.808 | 0.808 | 29.412 | intermittent | Croston |
| ELE-3001 | 0.557 | 0.432 | 0.452 | 0.412 | 0.461 | 43.137 | lumpy | Prophet |
| ELE-3004 | 0.352 | 0.566 | 0.482 | 0.351 | 0.351 | 33.333 | intermittent | Prophet |
| ELE-3005 | 0.736 | 0.577 | 0.668 | 0.498 | 0.498 | 35.294 | lumpy | Prophet |
| ENG-1001 | 1.340 | 0.987 | 0.886 | 1.174 | 1.174 | 29.412 | intermittent | ARIMA |
| ENG-1002 | 0.699 | 0.587 | 0.611 | 0.705 | 0.705 | 29.412 | intermittent | Croston |
| ENG-1003 | 0.500 | 0.560 | 0.451 | 0.364 | 0.364 | 50.980 | lumpy | Prophet |
| ENG-1004 | 0.912 | 0.923 | 0.423 | 0.255 | 0.437 | 31.372 | intermittent | Prophet |
| ENG-1006 | 1.023 | 0.585 | 0.611 | 0.499 | 0.499 | 27.451 | lumpy | Prophet |
| EXH-8001 | 0.710 | 0.793 | 0.982 | 0.862 | 0.921 | 37.255 | lumpy | Naive |
| EXH-8003 | 0.591 | 0.375 | 0.348 | 0.394 | 0.422 | 29.412 | intermittent | ARIMA |
| FUE-7002 | 0.726 | 0.757 | 0.560 | 0.350 | 0.371 | 27.451 | intermittent | Prophet |
| FUE-7003 | 0.581 | 0.757 | 0.288 | 0.241 | 0.635 | 41.176 | lumpy | Prophet |
| SUS-5001 | 0.698 | 0.721 | 0.714 | 0.763 | 0.763 | 31.372 | intermittent | Naive |
| SUS-5002 | 0.685 | 0.545 | 0.506 | 0.488 | 0.488 | 31.372 | intermittent | Prophet |
| SUS-5003 | 0.891 | 0.526 | 0.533 | 0.642 | 0.642 | 25.490 | intermittent | Croston |
| SUS-5004 | 0.600 | 0.579 | 0.701 | 0.493 | 0.429 | 54.902 | lumpy | Prophet + Croston fallback |
| SUS-5005 | 0.803 | 0.774 | 0.775 | 0.614 | 0.681 | 37.255 | intermittent | Prophet |
| SUS-5006 | 0.536 | 0.912 | 0.809 | 0.785 | 0.785 | 39.216 | intermittent | Naive |
| TRN-4001 | 0.876 | 0.911 | 0.760 | 0.566 | 0.830 | 39.216 | intermittent | Prophet |
| TRN-4002 | 1.140 | 1.040 | 1.059 | 1.181 | 1.181 | 60.784 | intermittent | Croston |
| TRN-4005 | 0.792 | 0.404 | 0.359 | 0.351 | 0.351 | 25.490 | intermittent | Prophet |
