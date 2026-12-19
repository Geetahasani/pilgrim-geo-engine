from datetime import datetime, timezone

from geo.cluster import recency_weights

NOW = datetime(2026, 12, 19, tzinfo=timezone.utc)


def test_recency_weights_half_life_and_old_posts():
    rows = [
        {"id": 1, "published_at": "2026-12-19T00:00:00+00:00", "date_estimated": 0},
        {"id": 2, "published_at": "2026-09-20T00:00:00+00:00", "date_estimated": 0},  # 90 days old
        {"id": 3, "published_at": "2013-07-24T00:00:00+00:00", "date_estimated": 0},
    ]
    w = recency_weights(rows, NOW, 90)
    assert abs(w[1] - 1.0) < 1e-6
    assert abs(w[2] - 0.5) < 1e-6
    assert w[3] < 1e-10  # a 2013 post contributes ~nothing


def test_undated_signals_get_neutral_median_weight():
    rows = [
        {"id": 1, "published_at": "2026-12-19T00:00:00+00:00", "date_estimated": 0},
        {"id": 2, "published_at": "2026-09-20T00:00:00+00:00", "date_estimated": 0},
        {"id": 3, "published_at": "2026-06-22T00:00:00+00:00", "date_estimated": 0},  # 180 days -> 0.25
        {"id": 4, "published_at": "2026-12-19T00:00:00+00:00", "date_estimated": 1},  # first-seen today
    ]
    w = recency_weights(rows, NOW, 90)
    assert abs(w[4] - 0.5) < 1e-6  # median of dated weights, not "brand new"
