"""Reorder planning from the demand forecast: an (s, S) inventory policy.

Policy: the (s, S) "min-max" policy with continuous review, as described in
Silver, Pyke & Thomas, "Inventory and Production Management in Supply
Chains" (4th ed., CRC Press, 2017), ch. 7. When stock falls to or below
the reorder point s, order enough to bring it back up to the order-up-to
level S; otherwise order nothing.

Formulas (L = the part's lead time in days, a month is taken as 30 days):

    safety_stock  = 1.65 x std(monthly demand, last 24 months) x sqrt(L / 30)
    s = reorder_point = ceil(avg forecast monthly demand / 30 x L + safety_stock)
    Q = max(1, ceil(3-month forecast total))     review-period quantity
    S = s + Q                                    order-up-to level
    suggested_order_qty = S - qty_in_stock   if qty_in_stock <= s
                          0                  otherwise

Why:
    - avg forecast / 30 x L is the demand expected while a new order is on its way.
    - Safety stock covers demand being higher than forecast during that wait.
      1.65 is the normal z-value for a 95% service level (stock runs out in
      about 1 lead time in 20). Demand varies more over a longer wait, but
      not in proportion: the spread grows with the square root of time,
      hence sqrt(L / 30) to turn a monthly std into a lead-time std.
    - Q is what the next 3 months should use; at least 1, so a part that
      triggers an alert always gets an order. S = s + Q means that after
      the order arrives there is a full reorder point's worth of stock plus
      3 months of expected demand.
    - The alert and the order use the same test (stock <= s), so every part
      on the low-stock page gets an order of at least 1 and a healthy part
      gets 0. (stock <= s and S = s + Q with Q >= 1 give S - stock >= 1.)

The std is the sample standard deviation (ddof=1, the pandas default) and
includes zero-demand months, because those are part of the variation.
"""
import math

import numpy as np

Z_95 = 1.65            # one-sided 95% service level
DAYS_PER_MONTH = 30
SAFETY_MONTHS = 24     # how much recent history the demand std uses


def _ceil(value):
    """math.ceil that ignores floating-point dust (3.0000000001 -> 3, not 4)."""
    return math.ceil(round(value, 6))


def safety_stock(monthly_demand, lead_time_days):
    """1.65 x std of the last 24 months of demand x sqrt(lead time / 30).

    Args:
        monthly_demand: monthly demand values, oldest first (list or Series).
        lead_time_days: supplier lead time in days.
    """
    recent = np.asarray(monthly_demand, dtype=float)[-SAFETY_MONTHS:]
    if len(recent) < 2:  # a std needs at least two values
        return 0.0
    std = float(np.std(recent, ddof=1))
    return Z_95 * std * math.sqrt(lead_time_days / DAYS_PER_MONTH)


def reorder_point(avg_forecast_monthly, lead_time_days, safety):
    """ceil(expected demand during the lead time + safety stock)."""
    return _ceil(avg_forecast_monthly / DAYS_PER_MONTH * lead_time_days + safety)


def review_quantity(forecast_total):
    """Q = max(1, ceil(forecast demand over the review period of 3 months))."""
    return max(1, _ceil(forecast_total))


def suggested_order_qty(reorder_pt, review_qty, qty_in_stock):
    """(s, S) rule: order up to S = s + Q when stock <= s, otherwise order 0."""
    if qty_in_stock <= reorder_pt:
        return reorder_pt + review_qty - qty_in_stock
    return 0


def reorder_plan(part, monthly_demand, forecast_qtys, reorder_pt=None):
    """All the reorder numbers for one part.

    Args:
        part: a Part (uses lead_time_days and qty_in_stock).
        monthly_demand: the part's monthly demand history, oldest first.
        forecast_qtys: predicted_qty of the forecast months (normally 3).
        reorder_pt: s to decide the order with. Default: the newly
            calculated reorder point (used by the forecast job). Pages pass
            the part's stored reorder_point, the same value the low-stock
            alert uses, so alert and order never disagree.

    Returns:
        dict with avg_forecast, forecast_total, safety_stock, reorder_point
        (calculated s), review_qty (Q), order_up_to (S) and suggested_qty.
    """
    forecast_qtys = [float(q) for q in forecast_qtys]
    total = sum(forecast_qtys)
    avg = total / len(forecast_qtys)
    safety = safety_stock(monthly_demand, part.lead_time_days)
    calculated = reorder_point(avg, part.lead_time_days, safety)
    s = calculated if reorder_pt is None else reorder_pt
    q = review_quantity(total)
    return {
        "avg_forecast": avg,
        "forecast_total": total,
        "safety_stock": safety,
        "reorder_point": calculated,
        "review_qty": q,
        "order_up_to": s + q,
        "suggested_qty": suggested_order_qty(s, q, part.qty_in_stock),
    }


def suggested_orders(parts, today=None):
    """Suggested order qty per part id, for parts that have a stored forecast.

    Parts without a forecast are left out (the alerts page shows a blank).
    Reads the forecasts table and the part's demand history; computes nothing
    heavier than a standard deviation, so it is fine to call from a page.
    """
    # Imported here to avoid a circular import (forecast_job uses this module).
    from app.services.forecast_job import part_demand, stored_forecasts

    result = {}
    for part in parts:
        rows = stored_forecasts(part.id)
        if rows:
            demand = part_demand(part.id, today)
            plan = reorder_plan(part, demand, [r.predicted_qty for r in rows],
                                reorder_pt=part.reorder_point)
            result[part.id] = plan["suggested_qty"]
    return result
