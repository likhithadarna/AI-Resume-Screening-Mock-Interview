import re
from functools import lru_cache

from skills_database import SKILLS


# ------------------------------------------------------------
# FINANCE / ACCOUNTS SKILLS
# ------------------------------------------------------------
# skills_database.SKILLS is tech-focused, so a finance JD (GST, TDS,
# Tally ...) was recognised as having only "excel". These are added on
# top of SKILLS. Add more here for other fields (HR, sales, ...).
# Only hard skills are listed on purpose: "communication" or
# "attention to detail" appear in almost every JD and resume.
# ------------------------------------------------------------

FINANCE_SKILLS = [
    "accounting", "bookkeeping", "financial reporting",
    "financial statements", "financial analysis",
    "gst", "tds", "income tax", "statutory compliance",
    "tally", "erp", "accounting software", "ms word",
    "reconciliation", "bank reconciliation",
    "budgeting", "budget monitoring", "mis",
    "audit", "accounts payable", "accounts receivable",
    "vendor payments", "neft", "rtgs",
    "provident fund", "payroll", "taxation",
    "utilization certificate", "grant management",
]

# Every skill the matcher looks for (order kept, duplicates removed).
FRONTEND_SKILLS = [
    "html5", "css3",
]

# Every skill the matcher looks for (order kept, duplicates removed).
ALL_SKILLS = list(dict.fromkeys(
    [s for s in SKILLS if s.lower() not in ("html", "css")]
    + FINANCE_SKILLS
    + FRONTEND_SKILLS
))


def _normalize(text):
    """Lowercase and collapse whitespace so multi-word skills match reliably."""
    return re.sub(r"\s+", " ", (text or "").lower())


@lru_cache(maxsize=None)
def _term_pattern(term):
    """Compile each term's regex only once (it is reused for every resume)."""
    return re.compile(r"(?<!\w)" + re.escape(term.lower()) + r"(?!\w)")


def _has_term(normalized_text, term):
    """Whole-word match, so 'java' does not match inside 'javascript'."""
    return _term_pattern(term).search(normalized_text) is not None


# ------------------------------------------------------------
# AMBIGUOUS SKILLS
# ------------------------------------------------------------
# Some skill names are also ordinary English words or parts of other
# phrases ("R&D", "excel in a team", "go-getter", "express interest",
# "spark ideas", "swift decision", "react quickly", "Plan C", and the
# letter C inside "C++").
# These skills are NOT matched with the plain whole-word search.
# They only match the specific forms below.
# ------------------------------------------------------------

def _listed(name, separators=",/|;•·:"):
    """
    Matches a capitalised skill name only when it sits in a skills list,
    e.g. "Python, Go, Rust", "Tools: Excel", "Excel (advanced)".
    """
    sep = re.escape(separators)
    return [
        re.compile(r"(?<![\w.\-])" + name + r"(?=\s*[" + sep + r"(])"),
        re.compile(
            r"(?:(?<=[" + sep + r"]\s)|(?<=[" + sep + r"]))"
            + name + r"(?![\w\-])"
        ),
    ]


AMBIGUOUS_SKILL_PATTERNS = {
    # C language: capital C only (so "C-level", "(c)" are ignored), never
    # the C inside C++ or C#, and not in phrases like "Plan C",
    # "Option C", "Vitamin C", "Grade C", "Type C", "Class C".
    "c": [
        re.compile(
            r"(?<![\w+#\-(])"
            r"(?<![Pp]lan )(?<![Oo]ption )(?<![Vv]itamin )(?<![Gg]rade )"
            r"(?<![Tt]ype )(?<![Cc]lass )(?<![Ss]ection )(?<![Cc]ategory )"
            r"(?<![Pp]art )(?<![Gg]roup )(?<![Pp]oint )"
            r"C(?![\w+#\-)])"
        )
    ],

    # R language: capital R only, never "R&D" / "R & D"
    "r": [re.compile(r"(?<![\w&+#.])R(?![\w&+#.])(?!\s*&)")],

    # React library, but NOT the verb ("react quickly to changes").
    # Matches: "React", "React.js", "ReactJS", "react native",
    # "react hooks", "react developer", and "react" inside a list
    # such as "html, css, react, node".
    "react": [
        re.compile(r"(?<!\w)React(?:\.?js)?(?!\w)"),
        re.compile(
            r"(?<!\w)react\s+(?:js|native|hooks?|developer|framework|"
            r"library|components?|router)(?!\w)",
            re.IGNORECASE,
        ),
        re.compile(r"(?<![\w.\-])react(?=\s*[,/|;•·])", re.IGNORECASE),
    ],

    "go": [
        re.compile(
            r"(?<!\w)(?:golang|go\s+programming|go\s+language)(?!\w)",
            re.IGNORECASE,
        )
    ] + _listed("Go", separators=",/|;•·"),

    "express": [
        re.compile(
            r"(?<!\w)express\.?js(?!\w)|(?<!\w)express\s+(?:framework|server)(?!\w)",
            re.IGNORECASE,
        )
    ] + _listed("Express", separators=",/|;•·"),

    "spark": [
        re.compile(
            r"(?<!\w)(?:apache\s+spark|pyspark|spark\s+(?:sql|streaming|mllib))(?!\w)",
            re.IGNORECASE,
        )
    ] + _listed("Spark"),

    "swift": [
        re.compile(
            r"(?<!\w)(?:swiftui|swift\s+(?:programming|language|ios|developer)|ios\s+swift)(?!\w)",
            re.IGNORECASE,
        )
    ] + _listed("Swift"),

    # Generic "api" / "apis" ONLY when it is not part of a more specific
    # phrase. Without this, "REST API" in a JD gave two skills: "rest api"
    # AND "api".
    "api": [
        re.compile(
            r"(?<![\w\-])(?<!rest )(?<!rest-)(?<!restful )(?<!openai )"
            r"(?<!graphql )apis?(?![\w\-])",
            re.IGNORECASE,
        )
    ],

    "excel": [
        re.compile(
            r"(?<!\w)(?:ms|microsoft|advanced)\s+excel(?!\w)"
            r"|(?<!\w)excel\s+(?:formulas?|spreadsheets?|macros?|pivot\w*|dashboards?)(?!\w)",
            re.IGNORECASE,
        )
    ] + _listed("Excel"),
}


# ------------------------------------------------------------
# SKILL ALIASES
# ------------------------------------------------------------
# Different ways of writing the same skill. They are converted to the
# skill name used in SKILLS, on BOTH the job description and the resume,
# so "ML" in a JD matches "Machine Learning" in a resume (and the other
# way round).
# ------------------------------------------------------------

_DSA = ["data structures", "algorithms"]

SKILL_ALIASES = {
    "html": "html5",
    "html5": "html5",
    "css3": "css3",
    "css": "css3",
    "ml": "machine learning",
    "ai": "artificial intelligence",
    "natural language processing": "nlp",
    "dsa": _DSA,
    "data structures and algorithms": _DSA,
    "data structures & algorithms": _DSA,
    "oop": "object oriented programming",
    "oops": "object oriented programming",
    "object-oriented programming": "object oriented programming",
    "js": "javascript",
    "nodejs": "node.js",
    "node js": "node.js",
    "reactjs": "react",
    "react.js": "react",
    "react js": "react",
    "vuejs": "vue",
    "vue.js": "vue",
    "nextjs": "next.js",
    "next js": "next.js",
    "sklearn": "scikit-learn",
    "scikit learn": "scikit-learn",
    "powerbi": "power bi",
    "cpp": "c++",
    "postgres": "postgresql",
    "mongo": "mongodb",
    "mongo db": "mongodb",
    "k8s": "kubernetes",
    "genai": "generative ai",
    "gen ai": "generative ai",
    "large language model": "llm",
    "large language models": "llm",
    "llms": "llm",
    "restful api": "rest api",
    "restful apis": "rest api",
    "rest apis": "rest api",
    "huggingface": "hugging face",
    "ci-cd": "ci/cd",
    "cicd": "ci/cd",
    "google cloud": "gcp",
    "google cloud platform": "gcp",
    "amazon web services": "aws",
    "tensor flow": "tensorflow",
    "open cv": "opencv",
}

SKILL_ALIASES.update({
    "goods and services tax": "gst",
    "tax deducted at source": "tds",
    "tally erp": "tally",
    "tally erp 9": "tally",
    "tally prime": "tally",
    "tallyprime": "tally",
    "microsoft word": "ms word",
    "management information system": "mis",
    "management information systems": "mis",
    "mis reports": "mis",
    "reconciliations": "reconciliation",
    "bank reconciliations": "bank reconciliation",
    "bank statement reconciliation": "bank reconciliation",
    "financial statement": "financial statements",
    "financial reports": "financial reporting",
    "audits": "audit",
    "auditing": "audit",
    "internal audit": "audit",
    "statutory audit": "audit",
    "budgets": "budgeting",
    "budget preparation": "budgeting",
    "book keeping": "bookkeeping",
    "books of accounts": "bookkeeping",
    "pf": "provident fund",
    "taxes": "taxation",
    "vendor payment": "vendor payments",
    "payables": "accounts payable",
    "receivables": "accounts receivable",
    "statutory compliances": "statutory compliance",
    "statutory requirements": "statutory compliance",
})


def find_skills_in_text(text):
    """
    Return the subset of SKILLS that appear in `text`.

    * normal skills use whole-word matching ('java' != 'javascript')
    * ambiguous skills use the stricter patterns above
    * aliases ('ML', 'JS', 'DSA' ...) are converted to the SKILLS name
    """
    collapsed = re.sub(r"\s+", " ", text or "")
    normalized = collapsed.lower()
    found = set()

    for skill in ALL_SKILLS:
        patterns = AMBIGUOUS_SKILL_PATTERNS.get(skill)

        if patterns is not None:
            if any(pattern.search(collapsed) for pattern in patterns):
                found.add(skill)

        elif _has_term(normalized, skill):
            found.add(skill)

    for alias, canonical in SKILL_ALIASES.items():
        if _has_term(normalized, alias):
            if isinstance(canonical, (list, tuple)):
                found.update(canonical)
            else:
                found.add(canonical)

    return found


# Backward-compatible name used by older code.
_find_skills_in_text = find_skills_in_text


# ------------------------------------------------------------
# SKILL EQUIVALENCES
# ------------------------------------------------------------
# Key   = a skill the JOB DESCRIPTION asks for.
# Value = other terms in the RESUME that also prove that skill.
#
# Example: the JD asks for "sql" and the resume says "MySQL"
#          -> counted as matched.
#
# It is deliberately one-directional where it matters:
#   resume "REST API" satisfies JD "api",
#   but resume "API" alone does NOT satisfy JD "rest api".
#
# NOTE: "mysql": {"sql"} and "postgresql": {"sql"} mean a resume that
# only says "SQL" satisfies a JD asking for MySQL / PostgreSQL. Delete
# those two lines if you want a stricter match.
#
# Spelling variants and abbreviations (ML, JS, NLP, sklearn ...) are
# handled by SKILL_ALIASES above, so they are not repeated here.
#
# Add your own lines here whenever you notice a wrong "missing" skill.
# ------------------------------------------------------------

SATISFIED_BY = {

    # Databases
    "sql": {
        "mysql", "postgresql", "postgres", "sqlite",
        "sql server", "mssql", "oracle sql", "pl/sql",
    },
    "mysql": {"sql"},
    "postgresql": {"sql"},

    # APIs
    "api": {"rest api", "restful api", "rest apis", "restful apis"},
    "rest api": {"restful api", "rest apis", "restful apis"},
}


def _slash_alternative_groups(job_description):
    """
    Find known skill pairs written as A/B in a job description.
    A slash group is one requirement: matching either side satisfies it.
    """
    text = _normalize(job_description)
    terms = set(ALL_SKILLS) | set(SKILL_ALIASES)

    for value in SKILL_ALIASES.values():
        if isinstance(value, (list, tuple)):
            terms.update(value)
        else:
            terms.add(value)

    terms = sorted((term for term in terms if term), key=len, reverse=True)
    term_pattern = "|".join(re.escape(term) for term in terms)

    pair_pattern = re.compile(
        rf"(?<![\w])(?P<left>{term_pattern})\s*/\s*"
        rf"(?P<right>{term_pattern})(?![\w])",
        re.IGNORECASE,
    )

    groups = []
    for match in pair_pattern.finditer(text):
        left_skills = find_skills_in_text(match.group("left"))
        right_skills = find_skills_in_text(match.group("right"))
        group_skills = left_skills | right_skills

        if len(group_skills) >= 2:
            groups.append((match.group(0), group_skills))

    return groups


def get_missing_skills(resume_text, job_description):
    resume_normalized = _normalize(resume_text)
    resume_skills = find_skills_in_text(resume_text)
    job_skills = find_skills_in_text(job_description)

    slash_groups = _slash_alternative_groups(job_description)

    # A slash-separated pair is one requirement, not two.
    grouped_skills = set()
    for _, group_skills in slash_groups:
        grouped_skills.update(group_skills)

    ordinary_job_skills = job_skills - grouped_skills

    def resume_has_skill(skill):
        alternatives = SATISFIED_BY.get(skill.lower(), ())
        return (
            skill in resume_skills
            or _has_term(resume_normalized, skill)
            or any(
                alt in resume_skills or _has_term(resume_normalized, alt)
                for alt in alternatives
            )
        )

    matched = []
    missing = []

    for skill in sorted(ordinary_job_skills):
        if resume_has_skill(skill):
            matched.append(skill)
        else:
            missing.append(skill)

    # Either side of A/B satisfies the single grouped requirement.
    for group_label, group_skills in slash_groups:
        matched_member = next(
            (skill for skill in sorted(group_skills) if resume_has_skill(skill)),
            None,
        )
        if matched_member:
            matched.append(matched_member)
        else:
            missing.append(group_label)

    return sorted(set(matched)), sorted(set(missing))
