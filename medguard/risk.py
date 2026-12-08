import random

from sklearn.ensemble import IsolationForest
from sklearn.metrics import confusion_matrix, precision_recall_fscore_support

MODEL_VERSION = "synthetic-iforest-v1"


def fit_demo_models(seed=42):
    """Fit on early routine fixtures. Calibrate and test on later synthetic fixtures."""
    rng = random.Random(seed)
    models, metrics = {}, {}
    for kind, upper in (("staff", 5), ("vendor", 5)):
        def fixture():
            return [rng.randint(1, upper), rng.randint(1, 10), rng.randint(0, 1), 0]

        def labeled_block():
            normal = [fixture() for _ in range(100)]
            unusual = [[rng.randint(8, 16), rng.randint(15, 28), 1, 1] for _ in range(30)]
            return normal + unusual, [0] * len(normal) + [1] * len(unusual)

        model = IsolationForest(random_state=seed, n_estimators=64)
        model.fit([fixture() for _ in range(300)])
        calibration, labels = labeled_block()
        scores = -model.score_samples(calibration)
        threshold = max(
            sorted(set(scores)),
            key=lambda value: precision_recall_fscore_support(
                labels, scores >= value, average="binary", zero_division=0
            )[2],
        )
        test, target = labeled_block()
        predicted = -model.score_samples(test) >= threshold
        precision, recall, f1, _ = precision_recall_fscore_support(
            target, predicted, average="binary", zero_division=0
        )
        models[kind] = (model, float(threshold))
        metrics[kind] = {
            "precision": float(precision), "recall": float(recall), "f1": float(f1),
            "test_events": len(test), "confusion_matrix": confusion_matrix(target, predicted).tolist(),
            "threshold": float(threshold),
        }
    return models, metrics


def score(models, kind, features):
    model, threshold = models[kind]
    risk = float(-model.score_samples([features])[0])
    return risk, risk >= threshold
