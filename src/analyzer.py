"""Conservative, deterministic keyword extraction and gap analysis.

Recognizes common technology aliases, plus all exact master-resume skill names.
Unknown short entries in explicit skill lists are counted as gaps. Longer
unrecognized requirements are surfaced for review, not silently scored.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

from .schemas import GapAnalysis, JobDescription, MasterResume

# Canonical labels deliberately avoid implying equivalence between related skills.
CATALOG: dict[str, tuple[str, ...]] = {
    "Python": ("Python", "Python 3", "Python3"),
    "FastAPI": ("FastAPI",),
    "Django": ("Django",),
    "Flask": ("Flask",),
    "SQL": ("SQL", "Structured Query Language"),
    "SQLite": ("SQLite", "SQLite3"),
    "PostgreSQL": ("PostgreSQL", "Postgres"),
    "MySQL": ("MySQL",), "MongoDB": ("MongoDB",),
    "Pandas": ("Pandas",), "NumPy": ("NumPy",),
    "Git": ("Git",), "GitHub": ("GitHub",),
    "REST APIs": ("REST APIs", "REST API", "RESTful APIs", "RESTful API", "RESTful services", "RESTful API Architecture", "REST API Architecture"),
    "Pytest": ("Pytest", "py.test"),
    "Docker": ("Docker",), "Kubernetes": ("Kubernetes", "K8s"),
    "Redis": ("Redis",), "AWS": ("AWS", "Amazon Web Services"),
    "Azure": ("Azure",), "GCP": ("GCP", "Google Cloud Platform"),
    "Java": ("Java",), "JavaScript": ("JavaScript", "JS"),
    "TypeScript": ("TypeScript", "TS"), "C++": ("C++",), "C#": ("C#",),
    "C": ("C",), "R": ("R",), "Go": ("Go", "Golang"), "Rust": ("Rust",),
    "HTML": ("HTML", "HTML5"), "CSS": ("CSS", "CSS3"), "React": ("React", "React.js"),
    "Node.js": ("Node.js", "NodeJS"), "Vue.js": ("Vue.js", "Vue", "VueJS"),
    "Next.js": ("Next.js", "NextJS"), "Angular": ("Angular",),
    "GraphQL": ("GraphQL",), "gRPC": ("gRPC",),
    "Linux": ("Linux",), "Bash": ("Bash",), "Shell scripting": ("Shell scripting",),
    "CI/CD": ("CI/CD", "CICD", "continuous integration/continuous delivery"),
    "GitHub Actions": ("GitHub Actions",), "Jenkins": ("Jenkins",),
    "Terraform": ("Terraform",), "Ansible": ("Ansible",),
    "Kafka": ("Kafka", "Apache Kafka"), "RabbitMQ": ("RabbitMQ",),
    "Celery": ("Celery",), "Airflow": ("Apache Airflow", "Airflow"),
    "Spark": ("Apache Spark", "Spark"), "Hadoop": ("Hadoop",), "PySpark": ("PySpark",), "SQL Server": ("SQL Server", "Microsoft SQL Server"),
    "Machine learning": ("Machine learning", "ML"),
    "Scikit-learn": ("Scikit-learn", "sklearn"), "PyTorch": ("PyTorch",),
    "TensorFlow": ("TensorFlow",), "Excel": ("Excel", "Microsoft Excel"),
    "Power BI": ("Power BI", "PowerBI"), "Tableau": ("Tableau",),
    "Pydantic": ("Pydantic",), "SQLAlchemy": ("SQLAlchemy",),
    "Unit testing": ("Unit testing", "Unit tests"),
    "Agile": ("Agile",), "Scrum": ("Scrum",),
    "Microservices": ("Microservices", "Microservice"),
    "Object-oriented programming": ("Object-oriented programming", "OOP"),
    "Data structures": ("Data structures",), "Algorithms": ("Algorithms",),
    "Asyncio": ("Asyncio",), "WebSockets": ("WebSockets", "WebSocket"),
    "OAuth": ("OAuth", "OAuth2", "OAuth 2.0"),
    "JWT": ("JWT", "JSON Web Tokens"), "Selenium": ("Selenium",),
    "Playwright": ("Playwright",), "Postman": ("Postman",),
    "OpenAPI": ("OpenAPI",), "Swagger": ("Swagger",),
    "Spring Boot": ("Spring Boot",),
    "Elasticsearch": ("Elasticsearch",), "Snowflake": ("Snowflake",),
    "Jira": ("Jira",), "Databricks": ("Databricks",),
    "Figma": ("Figma",), "MATLAB": ("MATLAB",),
    "Joblib": ("Joblib",), "Logistic regression": ("Logistic regression",),
    "PHP": ("PHP",), "JSON": ("JSON", "JSON Data Processing"),
    "Relational databases": ("Relational databases", "RDBMS"),
    "Schema design": ("Schema design", "database schema design"),
    "Complex queries": ("Complex queries",), "SQL joins": ("SQL joins", "Joins"),
    "VS Code": ("VS Code", "Visual Studio Code"),
    "Command line": ("Command line", "CLI", "Command Line Interface"),
    "Virtual environments": ("Virtual environments", "venv"),
    "Computer networking": ("Computer networking",),
    "SDLC": ("SDLC", "Software Development Life Cycle"),
    "ORM": ("ORM", "Object Relational Mapping"),
    "Authentication": ("Authentication",), "Input validation": ("Input validation",),
    "Probability": ("Probability", "Probability theory"),
    "Statistics": ("Statistics", "Statistical analysis"),
    "Linear algebra": ("Linear algebra",), "Calculus": ("Calculus",),
    "Time series": ("Time series", "Time-series"), "Backtesting": ("Backtesting", "Back-testing"),
    "Market microstructure": ("Market microstructure",),
    "Market data": ("Market data",), "Order book": ("Order book", "order books", "limit order book"),
    "Algorithmic trading": ("Algorithmic trading", "Algo trading"),
    "Execution algorithms": ("Execution algorithms", "algorithmic execution"),
    "Transaction cost analysis": ("Transaction cost analysis", "TCA"),
    "Options pricing": ("Options pricing", "option pricing"),
    "Options Greeks": ("Options Greeks", "option Greeks", "Greeks"),
    "Black-Scholes": ("Black-Scholes", "Black Scholes"),
    "Derivatives": ("Derivatives",), "Market making": ("Market making", "Market-making"),
    "Portfolio optimization": ("Portfolio optimization", "Portfolio optimisation"),
    "Risk management": ("Risk management",), "Monte Carlo simulation": ("Monte Carlo simulation", "Monte Carlo"),
    "Financial modeling": ("Financial modeling", "Financial modelling"),
    "Financial markets": ("Financial markets",),
    "Financial data": ("Financial data",),
    "Fix protocol": ("FIX protocol", "Financial Information eXchange"),
    "Payments": ("Payments", "payment processing"), "KYC": ("KYC", "Know Your Customer"),
    "AML": ("AML", "Anti-money laundering"), "Financial reconciliation": ("Financial reconciliation", "payment reconciliation"),
    "Haskell": ("Haskell",), "Scala": ("Scala",),
}
_ALIAS = {a.casefold(): canonical for canonical, aliases in CATALOG.items() for a in aliases}


def canonical_skill(skill: str) -> str:
    return _ALIAS.get(skill.strip().casefold(), skill.strip())


def skill_key(skill: str) -> str:
    return canonical_skill(skill).casefold()


def matching_keywords(text: str, extra: Iterable[str] = ()) -> list[str]:
    """Match full alias boundaries; suppress nested matches (e.g. Git in GitHub Actions)."""
    vocabulary = {key: list(aliases) for key, aliases in CATALOG.items()}
    for item in extra:
        key = canonical_skill(item)
        vocabulary.setdefault(key, [])
        if item not in vocabulary[key]:
            vocabulary[key].append(item)
    hits: list[tuple[int, int, str]] = []
    for key, aliases in vocabulary.items():
        for alias in aliases:
            # Avoid treating ordinary lowercase words ("go", "r") as programming languages.
            flags = 0 if alias in {"C", "R", "Go", "JS", "TS", "ML"} else re.IGNORECASE
            pattern = r"(?<![\w+#.])" + re.escape(alias) + r"(?![\w+#])"
            hits.extend((m.start(), m.end(), key) for m in re.finditer(pattern, text, flags))
    # Longest matching span wins for overlapping aliases.
    accepted: list[tuple[int, int, str]] = []
    for start, end, key in sorted(hits, key=lambda hit: (-(hit[1] - hit[0]), hit[0], hit[2])):
        if not any(start < e and end > s for s, e, _ in accepted):
            accepted.append((start, end, key))
    return list(dict.fromkeys(key for _, _, key in sorted(accepted)))


_HEADER = re.compile(
    r"^(?P<label>required(?: skills| qualifications| experience)?|requirements|must[- ]haves?|"
    r"minimum qualifications|essential(?: skills)?|preferred(?: skills| qualifications| experience)?|"
    r"nice[- ]to[- ]haves?|desirable(?: skills)?|bonus(?: skills)?|optional(?: skills)?|"
    r"technical skills|skills|qualifications|responsibilities|about us|benefits|what we offer)"
    r"\s*(?::\s*(?P<rest>.*)|$)", re.I
)
_PREFERRED = re.compile(r"\b(preferred|nice[- ]to[- ]have|desirable|bonus|optional|a plus|advantageous)\b", re.I)
_REQUIRED = re.compile(r"\b(required|must[- ]have|essential|mandatory|minimum qualifications)\b", re.I)
_NEGATED = re.compile(r"\b(not required|no (?:prior )?experience (?:with|in|of)|no knowledge of)\b", re.I)
_SIMPLE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .+#/()-]{0,60}$")
_NARRATIVE = re.compile(
    r"\b(experience|knowledge|familiarity|understanding|proficiency|ability|strong|good|excellent|"
    r"year[s]?|working|develop|build|maintain|design|collaborate|degree|candidate|preferred|required|"
    r"we|you|must|should|intern|skills?)\b", re.I
)


def analyze(master: MasterResume, jd: JobDescription) -> GapAnalysis:
    required: dict[str, str] = {}
    preferred: dict[str, str] = {}
    review: list[str] = []
    section = "required"
    explicit = False
    for raw in jd.text.splitlines():
        line = re.sub(r"^\s*(?:[-*•]\s+|\d+[.)]\s+)", "", raw).strip()
        if not line:
            continue
        header = _HEADER.fullmatch(line)
        if header:
            label = header.group("label").casefold()
            if label in {"responsibilities", "about us", "benefits", "what we offer"}:
                section = "ignored" if label != "responsibilities" else "required"
                explicit = False
            else:
                section = "preferred" if _PREFERRED.search(label) else "required"
                explicit = True
            line = (header.group("rest") or "").strip()
            if not line:
                continue
        if section == "ignored" and not (_REQUIRED.search(line) or _PREFERRED.search(line)):
            continue
        if _NEGATED.search(line):
            review.append(line)
            continue
        # Classify mixed lists per clause when a preference qualifier is visible.
        clauses = re.split(r";\s*|(?<=[.!?])\s+|,\s*(?=(?:preferred|nice[- ]to[- ]have|bonus|required|must)\b)", line, flags=re.I)
        for clause in clauses:
            if not clause:
                continue
            category = "preferred" if _PREFERRED.search(clause) else ("required" if _REQUIRED.search(clause) else section)
            if category == "ignored":
                continue
            target = preferred if category == "preferred" else required
            found = matching_keywords(clause, master.skills)
            for skill in found:
                target.setdefault(skill_key(skill), canonical_skill(skill))
            if explicit:
                # Capture novel technologies from clear, short list items.
                for piece in re.split(r"\s*[,;]\s*|\s+(?:and|or)\s+|\s+/\s+", clause, flags=re.I):
                    piece = piece.strip().rstrip(".")
                    if not piece:
                        continue
                    if matching_keywords(piece, master.skills):
                        # Surface residual qualification language for manual review.
                        if _NARRATIVE.search(piece):
                            review.append(piece)
                        continue
                    if _SIMPLE.fullmatch(piece) and len(piece.split()) <= 4 and not _NARRATIVE.search(piece):
                        target.setdefault(skill_key(piece), canonical_skill(piece))
                    else:
                        review.append(piece)
            elif not found and (_REQUIRED.search(clause) or _PREFERRED.search(clause)):
                review.append(clause)
    # A skill listed in both categories counts as required once.
    preferred = {k: v for k, v in preferred.items() if k not in required}
    verified = {skill_key(s) for s in master.skills}
    mr = [v for k, v in required.items() if k in verified]
    mp = [v for k, v in preferred.items() if k in verified]
    total = len(required) + len(preferred)
    return GapAnalysis(
        profile=jd.profile, required=list(required.values()), preferred=list(preferred.values()),
        matched_required=mr, matched_preferred=mp,
        missing_required=[v for k, v in required.items() if k not in verified],
        missing_preferred=[v for k, v in preferred.items() if k not in verified],
        unclassified=list(dict.fromkeys(review)),
        match_score=round(100 * (len(mr) + len(mp)) / total, 2) if total else None,
        required_match_score=round(100 * len(mr) / len(required), 2) if required else None,
    )
