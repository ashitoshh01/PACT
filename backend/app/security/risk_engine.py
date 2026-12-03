from app.security.contracts import RiskFactor


def compute_risk_score(factors: list[RiskFactor]) -> int:
    """Compute a deterministic bounded 0-100 risk score from explicit risk factors."""
    total = sum(max(0, factor.weight) for factor in factors)
    return max(0, min(100, total))
