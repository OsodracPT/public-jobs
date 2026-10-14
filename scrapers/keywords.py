"""
keywords.py — IT title prefilter for the high-volume aggregators (UNjobs, Impactpool).

Only ~10% of their posts are IT roles. Dropping the rest by title saves their
detail-page requests and the scoring calls; borderline matches (e.g. security
guard) are left for relevance scoring to rank low.
"""

import re

# Title prefilter. Acronyms are case-sensitive so "it"/"ai"/"sap" in prose don't match.
IT_TITLE = re.compile(r"\b(IT|ICT|CIS|CISE|GIS|ERP|SAP|IAM|AI|SOC|DevOps)\b")
IT_KEYWORDS = re.compile(
    r"information (technology|technologies|management|systems?|security)|"
    r"\b(systems? (administrator|officer|engineer|analyst|assistant|architect)|"
    r"digital|cyber\w*|infosec|security|software|network\w*|telecom\w*|cloud|"
    r"database|data (engineer\w*|management|governance|platform)|"
    r"developer|devops|sysadmin|architect\w*|technology|technologies|"
    r"helpdesk|help desk|service desk|service ?now|itsm|itil|application\w*|web|platform|"
    r"geospatial|automation|computing|machine learning|artificial intelligence|"
    r"identity|e-learning|elearning|learning management|moodle|"
    r"instructor|trainer|programmer)\b",
    re.I,
)


def is_it_title(title: str) -> bool:
    return bool(IT_TITLE.search(title) or IT_KEYWORDS.search(title))
