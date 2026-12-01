
import re

JOB_ROLE_SKILLS = {
    "backend developer": [
        "java", "python", "node.js", "c#", ".net",
        "spring boot", "django", "flask",
        "rest api", "sql", "mysql", "postgresql",
        "hibernate", "microservices"
    ],

    "java developer": [
        "java", "spring boot", "hibernate",
        "jdbc", "maven", "rest api", "sql", "mysql"
    ],

    "frontend developer": [
        "html", "css", "javascript", "typescript",
        "react", "angular", "vue.js", "bootstrap"
    ],

    "full stack developer": [
        "html", "css", "javascript", "react",
        "java", "python", "node.js", "spring boot",
        "rest api", "sql", "mysql", "mongodb"
    ],

    "data analyst": [
        "python", "sql", "excel", "power bi",
        "tableau", "pandas", "numpy", "statistics"
    ],

    "python developer": [
        "python", "django", "flask", "fastapi",
        "rest api", "sql", "mysql", "postgresql"
    ],

    "data scientist": [
        "python", "sql", "machine learning",
        "deep learning", "pandas", "numpy",
        "scikit-learn", "statistics"
    ]
}


def detect_job_roles(job_description):
    jd = job_description.lower()
    detected_roles = []

    for role in JOB_ROLE_SKILLS:
        pattern = r"\b" + re.escape(role) + r"\b"

        if re.search(pattern, jd):
            detected_roles.append(role)

    return detected_roles


def get_role_related_skills(job_description):
    roles = detect_job_roles(job_description)

    related_skills = set()

    for role in roles:
        related_skills.update(JOB_ROLE_SKILLS[role])

    return roles, sorted(related_skills)
