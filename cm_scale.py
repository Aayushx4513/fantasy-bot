"""OVR scale: build-time ratings use an old internal scale (50-99); cards show the new 1-100 scale."""
# new rarity bands: Common 1-39, Rare 40-59, Epic 60-79, Legendary 80-89, Mythic 90-100


def to_new(old):
    old = float(old)
    if old < 70: v = 10 + (old - 50) * 1.5
    elif old < 80: v = 40 + (old - 70) * 2
    elif old < 90: v = 60 + (old - 80) * 2
    elif old < 96: v = 80 + (old - 90) * (10 / 6)
    else: v = 90 + (old - 96) * (10 / 3)
    return max(1, min(100, int(round(v - 0.01))))


def power(new):
    """Inverse of to_new: the internal strength used by the match engine."""
    n = float(new)
    if n < 40: return 50 + (n - 10) / 1.5
    if n < 60: return 70 + (n - 40) / 2
    if n < 80: return 80 + (n - 60) / 2
    if n < 90: return 90 + (n - 80) * 0.6
    return 96 + (n - 90) * 0.3
