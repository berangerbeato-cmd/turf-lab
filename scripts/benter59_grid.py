"""Benter59 columns for the current daily run, independent of cohort scoring."""
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
from scripts.benter59_cohort import (
    BASE, LOCK, MODEL, OUT, archived, digest, forecast, greedy, ordered, prior,
    read, stamp, unordered, validate,
)


def selections(f, active):
    numbers = f["numbers"]
    weights = np.array(f["Benter59"]["weights"], dtype=float)
    if (len(numbers) != len(active) or set(numbers) != active or len(active) < 5
            or weights.shape != (5, len(numbers)) or not np.isfinite(weights).all()
            or np.any(weights <= 0)):
        raise ValueError("Invalid Benter59 field")
    ranking = greedy(weights, 5)
    grid = {}
    for k in (4, 5):
        ix = ranking[:k]
        nums = [numbers[j] for j in ix]
        grid[f"{k}O"] = dict(numbers=nums, p=min(1., ordered(weights, ix)))
        grid[f"{k}D"] = dict(numbers=sorted(nums), p=min(1., unordered(weights, ix)))
    return grid


class DailyBenter:
    def __init__(self, day):
        self.day = day
        self.history = None
        for name, expected in read(BASE / "manifest.json").items():
            if digest(BASE / name) != expected:
                raise ValueError("Changed Benter59 model")

    def get(self, source, active):
        path = Path(source)
        s = read(path)
        validate(path, s, LOCK)
        if s["race_id"][:10] != self.day:
            raise ValueError("Wrong Benter59 date")
        target = OUT / (s["race_id"] + ".json")
        if target.exists():
            f = read(target)
            if f["source"] == str(path):
                if (f["race_id"] != s["race_id"] or f["model"] != MODEL
                        or f["source_hash"] != digest(path) or f["start"] != s["scheduled_start"]
                        or not stamp(f["generated"]).replace(microsecond=0) <= archived(target) < stamp(f["start"])):
                    raise ValueError("Changed or late Benter59 archive")
                return selections(f, active)
        # First daily export normally precedes the independent workflow_run.
        # Never borrow an earlier run's predictions or reconstruct after the start.
        start = stamp(s["scheduled_start"])
        if datetime.now(timezone.utc) >= start:
            raise ValueError("No matching pre-start forecast")
        if self.history is None:
            self.history, _ = prior(self.day)
        f = forecast(s, self.history)
        if datetime.now(timezone.utc) >= start:
            raise ValueError("Late Benter59 calculation")
        return selections(f, active)
