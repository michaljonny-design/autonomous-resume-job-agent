"""Explicit, illustrative career profiles. Targets are never resume evidence."""
from __future__ import annotations

import re
from dataclasses import dataclass

@dataclass(frozen=True)
class RoleProfile:
    title: str
    required: tuple[str, ...]
    preferred: tuple[str, ...]

PROFILES = {
    "generic": RoleProfile("General role", (), ()),
    "python": RoleProfile("Python Backend Developer",
        ("Python", "Django", "REST APIs", "SQL", "Git", "Unit testing"),
        ("FastAPI", "PostgreSQL", "Docker", "Pytest", "CI/CD")),
    "fintech": RoleProfile("FinTech Software Engineer",
        ("Python", "SQL", "REST APIs", "Relational databases", "Authentication", "Git"),
        ("FastAPI", "PostgreSQL", "Payments", "Financial reconciliation", "Docker", "Risk management")),
    "quant-dev": RoleProfile("Quantitative Developer",
        ("Python", "NumPy", "Pandas", "Data structures", "Algorithms", "SQL", "Statistics"),
        ("C++", "Market data", "Order book", "Backtesting", "Asyncio", "WebSockets")),
    "quant-research": RoleProfile("Quantitative Researcher",
        ("Python", "Statistics", "Probability", "Linear algebra", "NumPy", "Pandas", "Backtesting"),
        ("Time series", "Machine learning", "Portfolio optimization", "Monte Carlo simulation", "Financial markets")),
    "execution": RoleProfile("Algorithmic Execution Trader",
        ("Python", "Financial markets", "Market microstructure", "Order book", "Execution algorithms", "Risk management"),
        ("Market data", "Fix protocol", "Transaction cost analysis", "NumPy", "Pandas", "Backtesting")),
    "market-maker": RoleProfile("Options Market Maker",
        ("Options pricing", "Options Greeks", "Derivatives", "Probability", "Risk management", "Financial markets"),
        ("Python", "Black-Scholes", "Market making", "Statistics", "C++")),
    "quant-trader": RoleProfile("Quantitative Trader",
        ("Python", "Probability", "Statistics", "Financial markets", "Backtesting", "Risk management"),
        ("NumPy", "Pandas", "Market microstructure", "Algorithmic trading", "Time series")),
}
PROFILE_CHOICES = ("auto", *PROFILES)
# Context cues rank evidence-bearing projects only. They never create a skill
# match, claim, or score. The role's JD skill set remains the primary evidence.
ROLE_CONTEXT = {
    "generic": (),
    "python": ("backend", "api", "django", "fastapi", "database", "validation", "authentication", "automation", "web app"),
    "fintech": ("fintech", "financial", "trading journal", "trading", "portfolio", "market data", "payments", "risk", "order book"),
    "quant-dev": ("quant", "order book", "market data", "execution", "matching", "numerical", "research", "simulator"),
    "quant-research": ("research", "backtest", "statistical", "signal", "order flow", "classification", "quant"),
    "execution": ("execution", "order routing", "order book", "slippage", "market data", "transaction cost"),
    "market-maker": ("options", "greeks", "market making", "inventory", "quote", "hedg"),
    "quant-trader": ("quant", "trading", "signal", "backtest", "market data", "risk", "paper monitor"),
}

def resolve_profile(value: str, role: str) -> str:
    if value != "auto":
        if value not in PROFILES:
            raise ValueError(f"Unknown profile: {value}")
        return value
    role = role.casefold()
    checks = [
        (r"market mak|options trad|option trader", "market-maker"),
        (r"execution trad|execution algo|algorithmic execution", "execution"),
        (r"quant(?:itative)? research|quant(?:itative)? analyst", "quant-research"),
        (r"quant(?:itative)? trad|algo(?:rithmic)? trad", "quant-trader"),
        (r"quant|low.latency|trading systems", "quant-dev"),
        (r"fintech|fin tech|payments|financial software|banking", "fintech"),
        (r"python|backend|back.end|django|fastapi", "python"),
    ]
    return next((name for pattern, name in checks if re.search(pattern, role)), "generic")

def profile_text(profile: str) -> str:
    spec = PROFILES[profile]
    if profile == "generic":
        raise ValueError("Select a specific role profile for a baseline assessment.")
    return "Required skills:\n" + "\n".join(f"- {s}" for s in spec.required) + "\nPreferred skills:\n" + "\n".join(f"- {s}" for s in spec.preferred)
