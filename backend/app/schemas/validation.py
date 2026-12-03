from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictValidationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WalkForwardRequest(StrictValidationRequest):
    backtest_run_ids: list[int] = Field(min_length=2, max_length=20)
    train_size: int = Field(ge=20)
    test_size: int = Field(ge=1)
    step_size: int | None = Field(default=None, ge=1)
    gap: int = Field(default=0, ge=0)
    max_folds: int = Field(default=20, ge=1, le=50)
    objective: Literal["sharpe", "total_return"] = "sharpe"
    expanding: bool = True


class TimeSeriesCVRequest(StrictValidationRequest):
    backtest_run_id: int = Field(gt=0)
    n_splits: int = Field(default=5, ge=2, le=20)
    test_size: int | None = Field(default=None, ge=1)
    gap: int = Field(default=0, ge=0)
    max_train_size: int | None = Field(default=None, ge=1)


class PurgedCVRequest(StrictValidationRequest):
    backtest_run_id: int = Field(gt=0)
    n_splits: int = Field(default=5, ge=2, le=20)
    label_horizon: int = Field(default=1, ge=0, le=252)
    embargo: int = Field(default=0, ge=0, le=252)


class CPCVRequest(StrictValidationRequest):
    backtest_run_ids: list[int] = Field(min_length=2, max_length=100)
    n_groups: int = Field(default=6, ge=4, le=10)
    n_test_groups: int = Field(default=2, ge=1, le=4)
    label_horizon: int = Field(default=1, ge=0, le=252)
    embargo: int = Field(default=0, ge=0, le=252)

    @model_validator(mode="after")
    def valid_path_dimensions(self):
        if self.n_groups % self.n_test_groups:
            raise ValueError("n_test_groups must divide n_groups for complete path reconstruction")
        if self.n_test_groups >= self.n_groups:
            raise ValueError("n_test_groups must be smaller than n_groups")
        return self


class PBORequest(StrictValidationRequest):
    backtest_run_ids: list[int] = Field(min_length=2, max_length=100)
    n_blocks: int = Field(default=8, ge=4, le=40)

    @model_validator(mode="after")
    def even_blocks(self):
        if self.n_blocks % 2:
            raise ValueError("PBO requires an even number of time blocks")
        return self


class DSRRequest(StrictValidationRequest):
    backtest_run_id: int = Field(gt=0)
    number_of_trials: int = Field(default=1, ge=1, le=1_000_000)


class ParameterSensitivityRequest(StrictValidationRequest):
    backtest_run_ids: list[int] = Field(min_length=2, max_length=100)
    parameter_path: str = Field(min_length=1, max_length=200)
    metric: Literal["cagr", "sharpe", "sortino", "maximum_drawdown", "calmar", "total_return"] = "sharpe"
