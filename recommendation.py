# One short improvement tip per skill. Skills that are not listed here
# get the generic message at the bottom of get_recommendations().

SKILL_RECOMMENDATIONS = {
    "python": "Improve Python programming and practice Python-based projects.",
    "sql": (
        "Improve SQL skills by practicing queries, joins, subqueries, "
        "and database operations."
    ),
    "java": (
        "Strengthen Java programming and practice "
        "object-oriented programming."
    ),
    "javascript": (
        "Improve JavaScript fundamentals and practice building "
        "interactive web features."
    ),
    "html": (
        "Improve HTML fundamentals and practice creating "
        "structured web pages."
    ),
    "css": (
        "Improve CSS skills by practicing responsive layouts "
        "and page styling."
    ),
    "flask": (
        "Learn Flask fundamentals and practice building "
        "Python web applications."
    ),
    "django": (
        "Learn Django fundamentals and practice building "
        "web applications with Python."
    ),
    "machine learning": (
        "Strengthen Machine Learning concepts and practice "
        "building ML models."
    ),
    "data science": (
        "Improve Data Science skills using Python, Pandas, NumPy, "
        "and data analysis techniques."
    ),
    "git": (
        "Improve Git and GitHub skills by practicing version control "
        "and repository management."
    ),
    "docker": "Learn Docker basics and practice containerizing applications.",
    "aws": (
        "Learn AWS fundamentals and practice deploying applications "
        "using cloud services."
    ),
}


def get_recommendations(missing_skills):

    if not missing_skills:
        return [
            "The candidate covers the required skills in the Job Description."
        ]

    recommendations = []

    for skill in missing_skills:
        recommendations.append(
            SKILL_RECOMMENDATIONS.get(
                skill.lower(),
                f"Improve your knowledge of {skill} "
                "through practice and project work.",
            )
        )

    return recommendations