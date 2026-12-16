"""Isolated 1R1C thermal model, calibration and warm-up.

Pure standard library, no Home Assistant or pvlib imports and no clock. This
module is intentionally isolated from the rule chain (O4): neither rules.py nor
engine.py imports it, and it imports neither of them. Model temperatures are
never an evaluate() input.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

Series = Sequence[float]

DEFAULT_H_W_PER_K = 70.0
DEFAULT_C_KWH_PER_K = 4.0
SHADED_SOLAR_FACTOR = 0.30

WARMUP_SECONDS = 4 * 3600
MIN_CALIBRATION_SAMPLES = 32
MAX_CALIBRATION_RMSE_C = 1.5
CALIBRATION_H_MIN = 30.0
CALIBRATION_H_MAX = 150.0
CALIBRATION_C_MIN = 1.0
CALIBRATION_C_MAX = 10.0
CALIBRATION_H_COARSE_STEP = 10.0
CALIBRATION_C_COARSE_STEP = 0.5
CALIBRATION_H_FINE_STEP = 1.0
CALIBRATION_C_FINE_STEP = 0.05


@dataclass(frozen=True, slots=True)
class ThermalRun:
    """Simulated open and shaded trajectories.

    Each tuple holds the temperature after each retained step. When warm-up was
    applied, the first warmup_discarded steps are omitted.
    """

    open_c: tuple[float, ...]
    shaded_c: tuple[float, ...]
    warmup_discarded: int


@dataclass(frozen=True, slots=True)
class ThermalCalibration:
    """Result of calibrating H (W/K) and C (kWh/K) for one room.

    Invalid calibrations keep the defaults and carry rmse_c=None.
    """

    h_w_per_k: float
    c_kwh_per_k: float
    rmse_c: float | None
    valid: bool
    n_samples: int

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-safe dictionary representation."""
        return {
            "h_w_per_k": float(self.h_w_per_k),
            "c_kwh_per_k": float(self.c_kwh_per_k),
            "rmse_c": None if self.rmse_c is None else float(self.rmse_c),
            "valid": bool(self.valid),
            "n_samples": int(self.n_samples),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> ThermalCalibration:
        """Build and validate a calibration from a mapping (e.g. JSON data)."""
        if not isinstance(data, Mapping):
            raise ValueError("thermal calibration data must be a mapping")

        required = ("h_w_per_k", "c_kwh_per_k", "rmse_c", "valid", "n_samples")
        missing = [key for key in required if key not in data]
        if missing:
            raise ValueError(f"thermal calibration data is missing fields: {missing}")

        h_w_per_k = _from_dict_float(data["h_w_per_k"], "h_w_per_k")
        c_kwh_per_k = _from_dict_float(data["c_kwh_per_k"], "c_kwh_per_k")
        if h_w_per_k <= 0.0:
            raise ValueError(f"h_w_per_k must be positive, got {h_w_per_k!r}")
        if c_kwh_per_k <= 0.0:
            raise ValueError(f"c_kwh_per_k must be positive, got {c_kwh_per_k!r}")

        raw_rmse = data["rmse_c"]
        if raw_rmse is None:
            rmse_c: float | None = None
        else:
            rmse_c = _from_dict_float(raw_rmse, "rmse_c")
            if rmse_c < 0.0:
                raise ValueError(f"rmse_c must be non-negative, got {rmse_c!r}")

        valid = data["valid"]
        if not isinstance(valid, bool):
            raise ValueError(f"valid must be a boolean, got {valid!r}")

        n_samples = data["n_samples"]
        if not isinstance(n_samples, int) or isinstance(n_samples, bool) or n_samples < 0:
            raise ValueError(f"n_samples must be a non-negative integer, got {n_samples!r}")

        if valid and rmse_c is None:
            raise ValueError("a valid calibration requires rmse_c")

        return cls(
            h_w_per_k=h_w_per_k,
            c_kwh_per_k=c_kwh_per_k,
            rmse_c=rmse_c,
            valid=valid,
            n_samples=n_samples,
        )


def _from_dict_float(raw: object, name: str) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(f"{name} must be a number, got {raw!r}")
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return value


def _finite_series(series: Series, name: str) -> tuple[float, ...]:
    values = tuple(float(value) for value in series)
    if any(not math.isfinite(value) for value in values):
        raise ValueError(f"{name} must contain only finite values")
    return values


def _positive_finite(value: float, name: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} must be finite and positive, got {value!r}")
    return number


def _run_series(
    outdoor: tuple[float, ...],
    solar: tuple[float, ...],
    initial_temp_c: float,
    h_w_per_k: float,
    c_kwh_per_k: float,
    step_seconds: float,
) -> tuple[float, ...]:
    # T += (Q - H * (T - T_out)) * (dt / 3600) / (C * 1000)
    factor = (step_seconds / 3600.0) / (c_kwh_per_k * 1000.0)
    temp = initial_temp_c
    outputs: list[float] = []
    for q_solar, t_outdoor in zip(solar, outdoor, strict=True):
        temp += (q_solar - h_w_per_k * (temp - t_outdoor)) * factor
        outputs.append(temp)
    return tuple(outputs)


def simulate_thermal(
    outdoor: Series,
    solar_open_w: Series,
    solar_shaded_w: Series,
    start_temp_c: float | None,
    h_w_per_k: float,
    c_kwh_per_k: float,
    step_seconds: int = 900,
) -> ThermalRun:
    """Simulate open and shaded 1R1C trajectories from the same start.

    The three input series must have equal non-zero length and finite values.
    Per step the state updates as
    T += (Q - H * (T - T_out)) * (step_seconds / 3600) / (C * 1000);
    each output entry is the temperature after that step. Open and shaded are
    independent trajectories using solar_open_w and solar_shaded_w.

    Without a start temperature the model starts at outdoor[0] and discards
    ceil(4 h / step_seconds) warm-up steps (capped at the series length).
    With a start temperature no warm-up is discarded.
    """
    outdoor_values = _finite_series(outdoor, "outdoor")
    solar_open_values = _finite_series(solar_open_w, "solar_open_w")
    solar_shaded_values = _finite_series(solar_shaded_w, "solar_shaded_w")

    if not (
        len(outdoor_values)
        and len(outdoor_values) == len(solar_open_values) == len(solar_shaded_values)
    ):
        raise ValueError("outdoor, solar_open_w and solar_shaded_w must have equal non-zero length")

    h = _positive_finite(h_w_per_k, "h_w_per_k")
    c = _positive_finite(c_kwh_per_k, "c_kwh_per_k")
    step = _positive_finite(step_seconds, "step_seconds")
    if start_temp_c is None:
        initial_temp = outdoor_values[0]
        warmup_discarded = min(
            math.ceil(WARMUP_SECONDS / step),
            len(outdoor_values),
        )
    else:
        initial_temp = float(start_temp_c)
        if not math.isfinite(initial_temp):
            raise ValueError(f"start_temp_c must be finite, got {start_temp_c!r}")
        warmup_discarded = 0

    open_all = _run_series(outdoor_values, solar_open_values, initial_temp, h, c, step)
    shaded_all = _run_series(outdoor_values, solar_shaded_values, initial_temp, h, c, step)
    return ThermalRun(
        open_c=open_all[warmup_discarded:],
        shaded_c=shaded_all[warmup_discarded:],
        warmup_discarded=warmup_discarded,
    )


def shaded_solar(open_series: Series, factor: float = SHADED_SOLAR_FACTOR) -> tuple[float, ...]:
    """Scale an open solar series by factor to obtain effective shaded watts."""
    values = _finite_series(open_series, "solar_open_w")
    scale = float(factor)
    if not math.isfinite(scale):
        raise ValueError(f"factor must be finite, got {factor!r}")
    return tuple(value * scale for value in values)


def _linear_grid(low: float, high: float, step: float) -> tuple[float, ...]:
    steps = int(round((high - low) / step))
    return tuple(low + index * (high - low) / steps for index in range(steps + 1))


def _rmse_for(
    h_w_per_k: float,
    c_kwh_per_k: float,
    samples: tuple[tuple[float, float, float, float, float], ...],
) -> float:
    squared_error = 0.0
    for temp, next_temp, outdoor, solar, elapsed_seconds in samples:
        factor = (elapsed_seconds / 3600.0) / (c_kwh_per_k * 1000.0)
        predicted = temp + (solar - h_w_per_k * (temp - outdoor)) * factor
        error = predicted - next_temp
        squared_error += error * error
    return math.sqrt(squared_error / len(samples))


def _has_excitation(samples: tuple[tuple[float, float, float, float, float], ...]) -> bool:
    """True when the samples can distinguish H from C at all.

    With a constant indoor-outdoor difference and constant solar gain every
    (H, C) pair predicts the same one-step delta, so the grid search would
    report a parameter corner as "valid". Variation in either regressor is
    what makes the two parameters identifiable.
    """
    indoor_outdoor = {round(temp - outdoor, 9) for temp, _, outdoor, _, _ in samples}
    solar = {round(q_solar, 9) for _, _, _, q_solar, _ in samples}
    return len(indoor_outdoor) > 1 or len(solar) > 1


def _search_grid(
    h_values: tuple[float, ...],
    c_values: tuple[float, ...],
    samples: tuple[tuple[float, float, float, float, float], ...],
) -> tuple[float, float, float]:
    best_h = h_values[0]
    best_c = c_values[0]
    best_rmse = math.inf
    for h in h_values:
        for c in c_values:
            rmse = _rmse_for(h, c, samples)
            if rmse < best_rmse:
                best_h, best_c, best_rmse = h, c, rmse
    return best_h, best_c, best_rmse


def calibrate_thermal(
    room_series: Series,
    outdoor_series: Series,
    solar_series: Series,
    step_seconds: int = 900,
    *,
    elapsed_seconds: Sequence[float | None] | None = None,
) -> ThermalCalibration:
    """Calibrate H and C by deterministic two-stage grid search.

    Method: one-step-ahead prediction for each usable sample t:
    T_pred(t+1) = T_meas(t) + (Q_solar(t) - H * (T_meas(t) - T_out(t)))
    * (dt / 3600) / (C * 1000), compared against measured T(t+1) by RMSE.
    A sample is usable when all four values are finite and its transition is
    valid. By default every transition uses ``step_seconds``; when
    ``elapsed_seconds`` is given (one entry per adjacent pair, length
    ``len(room_series) - 1``), each finite positive entry supplies that pair's
    dt and a ``None``/non-finite/non-positive entry excludes the pair (so a
    gap between non-adjacent samples is never paired across). The search
    minimizes RMSE over H in [30, 150] W/K and C in [1, 10] kWh/K: first a
    coarse grid (H step 10 W/K, C step 0.5 kWh/K), then a local fine grid
    around the coarse optimum (H step 1 W/K, C step 0.05 kWh/K, bounded to the
    same ranges). No randomness is involved.

    The result is valid only with at least 32 usable samples, excitation
    (variation in the indoor-outdoor difference or in solar gain) and a best
    RMSE of at most 1.5 C; otherwise the defaults H=70 W/K, C=4 kWh/K are
    returned with rmse_c=None and valid=False. Mismatched series lengths or an
    ``elapsed_seconds`` length mismatch raise ValueError; non-finite or short
    series do not.
    """
    if not (len(room_series) == len(outdoor_series) == len(solar_series)):
        raise ValueError("room_series, outdoor_series and solar_series must have equal length")

    step = _positive_finite(step_seconds, "step_seconds")
    room = tuple(float(value) for value in room_series)
    outdoor = tuple(float(value) for value in outdoor_series)
    solar = tuple(float(value) for value in solar_series)
    if elapsed_seconds is not None and len(elapsed_seconds) != max(0, len(room) - 1):
        raise ValueError(
            "elapsed_seconds must have len(room_series) - 1 entries, "
            f"got {len(elapsed_seconds)} for {len(room)} samples"
        )

    samples: list[tuple[float, float, float, float, float]] = []
    for index in range(len(room) - 1):
        values = (room[index], room[index + 1], outdoor[index], solar[index])
        if not all(math.isfinite(value) for value in values):
            continue
        if elapsed_seconds is None:
            elapsed = step
        else:
            raw_elapsed = elapsed_seconds[index]
            if raw_elapsed is None or isinstance(raw_elapsed, bool):
                continue
            try:
                elapsed = float(raw_elapsed)
            except TypeError, ValueError:
                continue
            if not math.isfinite(elapsed) or elapsed <= 0.0:
                continue
        samples.append((values[0], values[1], values[2], values[3], elapsed))

    n_samples = len(samples)
    if n_samples < MIN_CALIBRATION_SAMPLES:
        return ThermalCalibration(
            h_w_per_k=DEFAULT_H_W_PER_K,
            c_kwh_per_k=DEFAULT_C_KWH_PER_K,
            rmse_c=None,
            valid=False,
            n_samples=n_samples,
        )

    sample_tuple = tuple(samples)
    if not _has_excitation(sample_tuple):
        return ThermalCalibration(
            h_w_per_k=DEFAULT_H_W_PER_K,
            c_kwh_per_k=DEFAULT_C_KWH_PER_K,
            rmse_c=None,
            valid=False,
            n_samples=n_samples,
        )
    coarse_h = _linear_grid(CALIBRATION_H_MIN, CALIBRATION_H_MAX, CALIBRATION_H_COARSE_STEP)
    coarse_c = _linear_grid(CALIBRATION_C_MIN, CALIBRATION_C_MAX, CALIBRATION_C_COARSE_STEP)
    coarse_best_h, coarse_best_c, _ = _search_grid(coarse_h, coarse_c, sample_tuple)

    refine_h_low = max(CALIBRATION_H_MIN, coarse_best_h - CALIBRATION_H_COARSE_STEP)
    refine_h_high = min(CALIBRATION_H_MAX, coarse_best_h + CALIBRATION_H_COARSE_STEP)
    refine_c_low = max(CALIBRATION_C_MIN, coarse_best_c - CALIBRATION_C_COARSE_STEP)
    refine_c_high = min(CALIBRATION_C_MAX, coarse_best_c + CALIBRATION_C_COARSE_STEP)
    refine_h = _linear_grid(refine_h_low, refine_h_high, CALIBRATION_H_FINE_STEP)
    refine_c = _linear_grid(refine_c_low, refine_c_high, CALIBRATION_C_FINE_STEP)
    best_h, best_c, best_rmse = _search_grid(refine_h, refine_c, sample_tuple)

    if best_rmse <= MAX_CALIBRATION_RMSE_C:
        return ThermalCalibration(
            h_w_per_k=best_h,
            c_kwh_per_k=best_c,
            rmse_c=best_rmse,
            valid=True,
            n_samples=n_samples,
        )
    return ThermalCalibration(
        h_w_per_k=DEFAULT_H_W_PER_K,
        c_kwh_per_k=DEFAULT_C_KWH_PER_K,
        rmse_c=None,
        valid=False,
        n_samples=n_samples,
    )
