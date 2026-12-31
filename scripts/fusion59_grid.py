"""Daily Fusion59 selections. Rank aggregation only, no probability estimates."""
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import lightgbm as lgb
from catboost import CatBoostClassifier, CatBoostRanker
from scripts.benter59_cohort import (
    BASE, LOCK, active, calculate, context, digest, features, greedy, logits,
    prior, read, residuals, stamp, validate,
)

ROOT = Path('models/fusion59')
TASKS = ('4O', '4D', '5O', '5D')


class DailyFusion59:
    def __init__(self, day):
        self.day = day
        self.history = None
        files = read(ROOT / 'manifest.json')
        if set(files) != {k + ext for k in TASKS for ext in ('.txt', '.cbm')}:
            raise ValueError('Incomplete tree manifest')
        for folder, hashes in [(BASE, read(BASE / 'manifest.json')), (ROOT, files)]:
            for name, expected in hashes.items():
                if digest(folder / name) != expected:
                    raise ValueError('Changed model ' + name)
        self.models = {}
        for task in TASKS:
            cat = CatBoostRanker() if task.endswith('O') else CatBoostClassifier()
            cat.load_model(str(ROOT / (task + '.cbm')))
            light = lgb.Booster(model_file=str(ROOT / (task + '.txt')))
            self.models[task] = (light, cat)

    def select(self, numbers, x):
        n = len(numbers)
        if n < 5 or len(set(numbers)) != n or x.shape != (n, 59) or np.isinf(x).any():
            raise ValueError('Invalid Fusion59 field')
        z = logits(x, 'rank').T
        if z.shape != (5, n) or not np.isfinite(z).all():
            raise ValueError('Invalid position scores')
        seq = list(greedy(np.exp(z - z.max(axis=1, keepdims=True)), 5))
        seq.extend(j for j in np.argsort(-z[-1]) if j not in seq)
        result = {}
        for task, (light, cat) in self.models.items():
            l = light.predict(x, raw_score=True, num_threads=2)
            c = cat.predict(x, thread_count=2, **({} if task.endswith('O')
                            else {'prediction_type': 'RawFormulaVal'}))
            if not np.isfinite(l).all() or not np.isfinite(c).all():
                raise ValueError('Invalid tree scores')
            ranks = np.stack([seq, np.argsort(-l, kind='stable'), np.argsort(-c, kind='stable')])
            score = (1 / (3 + np.argsort(ranks, axis=1))).mean(axis=0)
            choice = [numbers[j] for j in np.argsort(-score, kind='stable')[:int(task[0])]]
            result[task] = choice if task.endswith('O') else sorted(choice)
        return result

    def get(self, source, field, benter=None):
        path = Path(source)
        s = read(path)
        start = stamp(s['scheduled_start'])
        if s['race_id'][:10] != self.day or datetime.now(timezone.utc) >= start:
            raise ValueError('Not a current pre-start source')
        validate(path, s, LOCK)
        _, _, r, _ = calculate(Path(s['source']), s['extras'])
        numbers = [h['number'] for h in active(r)]
        if set(numbers) != field:
            raise ValueError('Changed starters')
        if self.history is None:
            self.history = getattr(benter, 'history', None)
            if self.history is None:
                self.history, _ = prior(self.day)
        x = np.c_[features(r), [residuals(self.history.get(k, []) if k else [], ctx)
                                 for k, ctx in context(r)]]
        grid = self.select(numbers, x)
        if datetime.now(timezone.utc) >= start:
            raise ValueError('Late Fusion59 calculation')
        return grid
