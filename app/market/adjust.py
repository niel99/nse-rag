"""Turn NSE corporate-action wording into price adjustment factors.

A factor multiplies every price *before* the ex-date. Cash dividends are not
adjusted for: returns in this app are price returns, like the Nifty indices
they are compared with.
"""

import re
from dataclasses import dataclass

NUM = r"(\d+(?:\.\d+)?)"
MONEY = rf"(?:rs|re)?\.?\s*{NUM}"


@dataclass(frozen=True)
class Action:
    kind: str  # SPLIT, BONUS, RIGHTS, DEMERGER, DIVIDEND, OTHER
    factor: float | None = None  # known from the wording alone
    ratio_new: float | None = None  # RIGHTS: new shares ...
    ratio_held: float | None = None  # ... per shares held
    premium: float | None = None


def parse_subject(subject: str) -> Action:
    s = " ".join(subject.lower().split())
    if "split" in s or "sub-division" in s or "consolidation" in s:
        m = re.search(rf"from\s*{MONEY}.*?to\s*{MONEY}", s)
        if m:
            old, new = float(m[1]), float(m[2])
            if old > 0 and new > 0:
                return Action("SPLIT", new / old)
        return Action("SPLIT")
    if "bonus" in s:
        # Bonus preference shares or debentures do not dilute the equity.
        if re.search(r"ncrps|preference|debenture|ncd", s):
            return Action("OTHER")
        m = re.search(rf"{NUM}\s*:\s*{NUM}", s)
        if m:
            new, held = float(m[1]), float(m[2])
            if new > 0 and held > 0:
                return Action("BONUS", held / (new + held))
        return Action("BONUS")
    if "rights" in s:
        m = re.search(rf"{NUM}\s*:\s*{NUM}", s)
        p = re.search(rf"premium\s*{MONEY}", s)
        if m and float(m[2]) > 0:
            return Action("RIGHTS", None, float(m[1]), float(m[2]), float(p[1]) if p else 0.0)
        return Action("RIGHTS")
    if "demerger" in s or "spin" in s:
        return Action("DEMERGER")
    if "dividend" in s or "distribution" in s:
        return Action("DIVIDEND")
    return Action("OTHER")


def rights_factor(action: Action, prev_close: float, face_value: float) -> float:
    """Theoretical ex-rights price over the last cum-rights price, never above 1."""
    if not action.ratio_new or not action.ratio_held or prev_close <= 0:
        return 1.0
    issue_price = (action.premium or 0.0) + face_value
    value = action.ratio_held * prev_close + action.ratio_new * issue_price
    return min(1.0, value / ((action.ratio_held + action.ratio_new) * prev_close))
