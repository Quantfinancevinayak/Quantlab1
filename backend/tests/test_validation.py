import numpy as np
import pandas as pd
import pytest

from app.research.validation import (
    cpcv_path_groups,
    deflated_sharpe_ratio,
    probability_of_backtest_overfitting,
    purged_cpcv_splits,
    purged_kfold_splits,
    summarize_returns,
    walk_forward_select,
    walk_forward_splits,
)


def test_walk_forward_splits_are_chronological_and_respect_gap():
    folds = walk_forward_splits(40, train_size=20, test_size=5, step_size=5, gap=2)

    assert len(folds) == 3
    assert folds[0].train[-1] == 19
    assert folds[0].test[0] == 22
    assert folds[1].train[-1] == 24
    assert folds[1].test[0] == 27
    assert max(folds[0].test) < min(folds[1].test)


def test_walk_forward_rejects_overlapping_oos_folds():
    with pytest.raises(ValueError, match="cannot be smaller than test_size"):
        walk_forward_splits(100, train_size=30, test_size=10, step_size=5)


def test_purged_kfold_removes_training_labels_that_overlap_test():
    folds = purged_kfold_splits(
        12,
        n_splits=3,
        label_start=np.arange(12),
        label_end=np.minimum(np.arange(12) + 2, 11),
    )
    middle = folds[1]

    assert middle.test.tolist() == [4, 5, 6, 7]
    assert not ({2, 3, 8, 9} & set(middle.train))


def test_cpcv_reconstructs_each_two_group_split_once():
    paths = cpcv_path_groups(6, 2)
    all_path_splits = [tuple(sorted(split)) for path in paths for split in path]
    splits = purged_cpcv_splits(60, n_groups=6, n_test_groups=2, embargo=1)

    assert len(paths) == 5
    assert len(splits) == 15
    assert len(all_path_splits) == len(set(all_path_splits)) == 15
    assert {split.test_groups for split in splits} == set(all_path_splits)


def test_walk_forward_select_uses_train_winner_for_only_following_oos_window():
    dates = pd.date_range("2025-01-01", periods=8, freq="D")
    candidates = pd.DataFrame(
        {"strong_train": [0.01, 0.03, 0.02, 0.04, -0.01, -0.01, -0.01, -0.01],
         "strong_test": [-0.01, 0.015, -0.005, 0.01, 0.03, 0.03, 0.03, 0.03]},
        index=dates,
    )

    result = walk_forward_select(candidates, train_size=4, test_size=4)

    assert result["folds"][0]["selected_candidate"] == "strong_train"
    assert result["combined_oos"]["returns"] == [-0.01] * 4


def test_pbo_and_dsr_return_finite_probabilities():
    scores = pd.DataFrame(
        [[1.0, 0.9, -0.5, -0.4], [0.3, 0.2, 0.4, 0.5]],
        index=["overfit", "stable"],
    )
    pbo = probability_of_backtest_overfitting(scores)
    dsr = deflated_sharpe_ratio([0.01, 0.02, -0.01, 0.015, 0.005, 0.012], trials=10)

    assert 0 <= pbo["pbo"] <= 1
    assert 0 <= dsr["dsr"] <= 1
    assert summarize_returns([0.01, -0.005])["observations"] == 2
