"""Offline unit tests for Trade Radar Markov arbitrage math and outlier filtering."""

from __future__ import annotations

import unittest

from exile_ai.trade_radar import (
    ARB_BUY_SPREAD,
    ARB_SELL_SPREAD,
    _compute_opportunity_score,
    _outlier_safe_median,
    _solve_markov_keep_sets,
)


class TestTradeRadarMath(unittest.TestCase):
    def test_outlier_safe_median_trims_extremes(self) -> None:
        self.assertEqual(_outlier_safe_median([]), 0.0)
        self.assertEqual(_outlier_safe_median([10.0, 20.0, 30.0]), 20.0)
        # With >= 4 values, single high/low outliers are trimmed before median
        self.assertEqual(_outlier_safe_median([1.0, 100.0, 102.0, 104.0, 9999.0]), 102.0)

    def test_markov_solver_exact_corrupted_essence_1_in_3(self) -> None:
        # 4-item uniform pool: 1 cheap input (10c), 1 jackpot target (20c), 2 mid items (10.5c, 11c)
        cheapest = {"name": "Essence of Insanity", "chaos": 10.0, "volume_chaos": 900.0}
        candidates = [
            {"name": "Essence of Horror", "chaos": 20.0, "volume_chaos": 3000.0},
            {"name": "Essence of Delirium", "chaos": 11.0, "volume_chaos": 1500.0},
            {"name": "Essence of Hysteria", "chaos": 10.5, "volume_chaos": 1200.0},
        ]
        lf_cost = 1.2  # 30 Primal LF per stack of 9
        sols = _solve_markov_keep_sets(
            pool_size=4,
            cheapest=cheapest,
            liquid_candidates=candidates,
            stack_qty=9,
            lf_cost_per_roll=lf_cost,
        )
        self.assertTrue(sols)
        k1 = next(s for s in sols if s["k"] == 1)
        # Exact geometric expectation for k=1 in N=4: E[rolls] = (4 - 1) / 1 = 3.0
        self.assertEqual(k1["avg_rolls"], 3.0)
        expected_in = 9 * 10.0 * ARB_BUY_SPREAD + 3.0 * lf_cost
        expected_sell = 9 * 20.0 * ARB_SELL_SPREAD
        self.assertAlmostEqual(k1["in_cost"], round(expected_in, 1), places=1)
        self.assertAlmostEqual(k1["net_sell"], round(expected_sell, 1), places=1)
        self.assertAlmostEqual(k1["profit"], round(expected_sell - expected_in, 1), places=1)
        self.assertGreater(k1["max_buy_unit"], cheapest["chaos"])

    def test_markov_solver_filters_unprofitable_flat_market(self) -> None:
        # All 20 items priced identically -> 8% Faustus spread + Lifeforce guarantees negative EV
        cheapest = {"name": "Deafening Essence of Dread", "chaos": 10.0, "volume_chaos": 1000.0}
        candidates = [
            {"name": f"Deafening Essence of T{i}", "chaos": 10.0, "volume_chaos": 1000.0}
            for i in range(19)
        ]
        sols = _solve_markov_keep_sets(
            pool_size=20,
            cheapest=cheapest,
            liquid_candidates=candidates,
            stack_qty=9,
            lf_cost_per_roll=1.2,
        )
        self.assertEqual(sols, [])

    def test_consistency_tier_ranks_guaranteed_above_high_rng(self) -> None:
        score_zero_rng = _compute_opportunity_score(100.0, 50.0, "fast", 0.0, "guaranteed")
        score_high_rng = _compute_opportunity_score(100.0, 50.0, "fast", 0.0, "high_var")
        self.assertGreater(score_zero_rng, score_high_rng)


if __name__ == "__main__":
    unittest.main()
