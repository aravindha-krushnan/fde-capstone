"""Which frozen inputs a scoring run uses: split, rules, model, and the seed the split is bound to.

V2 is the original 1,000-row seed (split_v1, rules_v2, model_v2). Its defaults are the values the
scoring modules used before this module existed, so existing callers behave the same.

V3 is the 5,000-row seed `seed-small-evidence-v3-5000` (split_v2, rules_v3, model_v3), pre-registered
in ADR-014. Its test split is not allowed to be read: `allow_test_split` is False, and the evaluation
code refuses the test split for any version where it is False.

Each function takes an optional `version` and falls back to V2 for any path it is not given.
"""

from dataclasses import dataclass
from pathlib import Path

from ..build import REPO_ROOT, SEED_RUN
from .split import SPLIT_DIR

SEED_RUN_V3 = REPO_ROOT / "seed_data" / "seed-small-evidence-v3-5000"


@dataclass(frozen=True)
class ScoringVersion:
    split_version: str
    rules_version: str
    model_version: str
    seed_run: Path
    allow_test_split: bool

    @property
    def split_path(self) -> Path:
        return SPLIT_DIR / f"{self.split_version}.json"

    @property
    def split_hash_path(self) -> Path:
        return SPLIT_DIR / f"{self.split_version}.sha256"

    @property
    def rules_path(self) -> Path:
        return SPLIT_DIR / f"{self.rules_version}.json"

    @property
    def rules_hash_path(self) -> Path:
        return SPLIT_DIR / f"{self.rules_version}.sha256"

    @property
    def model_path(self) -> Path:
        return SPLIT_DIR / f"{self.model_version}.json"

    @property
    def model_hash_path(self) -> Path:
        return SPLIT_DIR / f"{self.model_version}.sha256"


V2 = ScoringVersion(
    split_version="split_v1",
    rules_version="rules_v2",
    model_version="model_v2",
    seed_run=SEED_RUN,
    allow_test_split=True,
)

V3 = ScoringVersion(
    split_version="split_v2",
    rules_version="rules_v3",
    model_version="model_v3",
    seed_run=SEED_RUN_V3,
    allow_test_split=False,
)

BY_NAME = {"v2": V2, "v3": V3}
