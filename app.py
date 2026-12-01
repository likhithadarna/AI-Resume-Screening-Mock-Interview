from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session,
    jsonify,
    send_file,
)

from config import Config
from interview_ai import (
    generate_question,
    generate_adaptive_question,
    evaluate_answer,
    set_embedding_model,
    FALLBACK_QUESTIONS,
)
from interview_db import (
    initialize_database,
    create_interview,
    create_answer,
    get_interview,
    update_interview,
    complete_interview,
    get_pending_answer,
    count_answered,
    get_questions,
    save_answer_if_pending,
    update_answer,
    get_recruiter_interviews,
    get_interview_answers,
    get_failed_answers,
    save_screening_candidates,
    update_screening_decision,
)

import os
import pyttsx3
import threading
import json
import logging
import tempfile
import subprocess
import shutil
import re
import time
import uuid
import zipfile
from functools import wraps
from datetime import datetime, timezone

import pdfplumber
from werkzeug.utils import secure_filename

try:
    from docx import Document
except ImportError:
    Document = None

try:
    import pytesseract
    from PIL import Image
    OCR_AVAILABLE = True
except Exception:
    pytesseract = None
    Image = None
    OCR_AVAILABLE = False

try:
    import fitz
    PYMUPDF_AVAILABLE = True
except Exception:
    fitz = None
    PYMUPDF_AVAILABLE = False

import numpy as np
from sentence_transformers import SentenceTransformer
from missing_skills import get_missing_skills, find_skills_in_text
from recommendation import get_recommendations


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("resume_screening")


# ============================================================
# FLASK APP
# ============================================================

app = Flask(__name__)
@app.route("/avatar-preview")
def avatar_preview():
    return render_template("avatar_preview.html")
# AI INTERVIEWER AVATAR CONFIGURATION

AVATAR_FOLDER = os.path.join(app.static_folder, "videos")
os.makedirs(AVATAR_FOLDER, exist_ok=True)

AVATAR_JOBS = {}
AVATAR_LOCK = threading.Lock()
def _avatar_worker(key, question_text, output_path):
    """Generate the interviewer video in a background thread."""
    try:
        from avatar_service import generate_talking_video

        generate_talking_video(question_text, output_path)

        with AVATAR_LOCK:
            AVATAR_JOBS.pop(key, None)

        logger.info("Avatar video generated: %s", output_path)

    except Exception:
        logger.exception("Avatar video generation failed.")

        with AVATAR_LOCK:
            AVATAR_JOBS[key] = "failed"
app.config.from_object(Config)
app.secret_key = app.config["SECRET_KEY"]

# Create/update interview tables without deleting existing records.
initialize_database()

if Config.USING_DEFAULT_SECRET_KEY:
    logger.warning(
        "SECRET_KEY is not set in .env - using a development key. "
        "Set a real SECRET_KEY before putting the site online."
    )

SBERT_MODEL_NAME = "all-MiniLM-L6-v2"
sbert_model = SentenceTransformer(SBERT_MODEL_NAME)

# Let the interview evaluator reuse this model for meaning-based matching.
set_embedding_model(sbert_model)

# Always use an absolute upload path, so it does not depend on the
# folder the app was started from.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_FOLDER = app.config["UPLOAD_FOLDER"]

if not os.path.isabs(UPLOAD_FOLDER):
    UPLOAD_FOLDER = os.path.join(BASE_DIR, UPLOAD_FOLDER)

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

ALLOWED_EXTENSIONS = {"pdf", "doc", "docx"}

# The FINAL match score must be strictly greater than this value for a
# candidate to be shortlisted.
MIN_FINAL_SCORE = 60.0

# Protection against very large uploads.
MAX_RESUMES_PER_UPLOAD = 80
MAX_OCR_PAGES = 10

# If fewer skills than this are recognised in the JD, the skill
# percentage is not trustworthy (1 matched of 1 = 100%).
MIN_RECOGNISED_SKILLS = 3


# ============================================================
# FILE HELPERS
# ============================================================

def get_file_extension(filename):
    if not filename or "." not in filename:
        return ""
    return filename.rsplit(".", 1)[1].lower()


def allowed_file(filename):
    return get_file_extension(filename) in ALLOWED_EXTENSIONS


def is_real_pdf(filepath):
    try:
        with open(filepath, "rb") as file:
            header = file.read(1024)
        return b"%PDF-" in header
    except Exception:
        return False


OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def is_real_docx(filepath):
    """A DOCX is a ZIP archive that contains word/document.xml."""
    try:
        if not zipfile.is_zipfile(filepath):
            return False

        with zipfile.ZipFile(filepath) as archive:
            return "word/document.xml" in archive.namelist()
    except Exception:
        return False


def is_real_legacy_doc(filepath):
    """
    Old .doc files start with the OLE signature. Some .doc files are
    really RTF or DOCX files with the wrong extension; LibreOffice can
    convert those too, so they are accepted.
    """
    try:
        with open(filepath, "rb") as file:
            header = file.read(8)
    except Exception:
        return False

    if header == OLE_SIGNATURE or header.startswith(b"{\\rtf"):
        return True

    return is_real_docx(filepath)


def is_real_file_type(filepath, extension):
    if extension == "pdf":
        return is_real_pdf(filepath)

    if extension == "docx":
        return is_real_docx(filepath)

    if extension == "doc":
        return is_real_legacy_doc(filepath)

    return False


def make_unique_name(filename, used_names):
    """Two uploads with the same file name get _2, _3 ... added."""
    if filename not in used_names:
        used_names.add(filename)
        return filename

    base, extension = os.path.splitext(filename)
    counter = 2

    while f"{base}_{counter}{extension}" in used_names:
        counter += 1

    unique_name = f"{base}_{counter}{extension}"
    used_names.add(unique_name)
    return unique_name


def remove_file_quietly(filepath):
    try:
        if filepath and os.path.exists(filepath):
            os.remove(filepath)
    except Exception as error:
        logger.warning("Could not delete uploaded file: %s", error)


# ============================================================
# TESSERACT CONFIGURATION
# ============================================================

def configure_tesseract():
    if not OCR_AVAILABLE:
        return False

    try:
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        pass

    possible_paths = [
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        os.path.expandvars(
            r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"
        ),
    ]

    for path in possible_paths:
        if os.path.exists(path):
            pytesseract.pytesseract.tesseract_cmd = path
            try:
                pytesseract.get_tesseract_version()
                return True
            except Exception:
                continue

    return False


# ============================================================
# IMAGE OCR
# ============================================================

def extract_image_text(filepath):
    if not OCR_AVAILABLE:
        raise RuntimeError(
            "OCR packages are not installed. "
            "Run: pip install pytesseract pillow"
        )

    if not configure_tesseract():
        raise RuntimeError(
            "Tesseract OCR is not installed or could not be found."
        )

    try:
        image = Image.open(filepath)
        if image.mode != "RGB":
            image = image.convert("RGB")

        return pytesseract.image_to_string(image) or ""
    except Exception as error:
        raise RuntimeError(f"Image OCR failed: {error}")


# ============================================================
# SCANNED PDF OCR
# ============================================================

def extract_scanned_pdf_text(filepath):
    if not PYMUPDF_AVAILABLE:
        raise RuntimeError(
            "PyMuPDF is not installed. Run: pip install pymupdf"
        )

    if not OCR_AVAILABLE:
        raise RuntimeError(
            "OCR packages are not installed. "
            "Run: pip install pytesseract pillow"
        )

    if not configure_tesseract():
        raise RuntimeError("Tesseract OCR is not installed.")

    extracted_text = []
    document = None

    try:
        document = fitz.open(filepath)

        for page_number, page in enumerate(document):
            # A resume is short. Stop after MAX_OCR_PAGES so a huge
            # scanned PDF cannot freeze the server.
            if page_number >= MAX_OCR_PAGES:
                logger.info(
                    "OCR stopped after %d pages (limit).", MAX_OCR_PAGES
                )
                break

            matrix = fitz.Matrix(2.0, 2.0)
            pixmap = page.get_pixmap(matrix=matrix, alpha=False)

            image = Image.frombytes(
                "RGB",
                [pixmap.width, pixmap.height],
                pixmap.samples,
            )

            page_text = pytesseract.image_to_string(image)
            if page_text:
                extracted_text.append(page_text)

        return "\n".join(extracted_text)

    except Exception as error:
        raise RuntimeError(f"Scanned PDF OCR failed: {error}")

    finally:
        if document is not None:
            document.close()


# ============================================================
# PDF TEXT EXTRACTION
# ============================================================

def extract_pdf_text(filepath):
    """Extract text page-by-page using both PDF parsers, then OCR weak pages.

    Some resumes contain selectable text in one column/page and scanned or
    image-based content in another. The old implementation returned as soon
    as pdfplumber found *any* text, even when it had missed most of the PDF.
    """
    page_texts = []
    pdf = None

    try:
        with pdfplumber.open(filepath) as pdf:
            plumber_pages = pdf.pages
            fitz_doc = fitz.open(filepath) if PYMUPDF_AVAILABLE else None
            try:
                page_count = max(len(plumber_pages), len(fitz_doc) if fitz_doc else 0)
                for index in range(page_count):
                    plumber_text = ""
                    fitz_text = ""

                    if index < len(plumber_pages):
                        try:
                            plumber_text = plumber_pages[index].extract_text() or ""
                        except Exception as error:
                            logger.warning("pdfplumber page %d failed: %s", index + 1, error)

                    if fitz_doc and index < len(fitz_doc):
                        try:
                            fitz_text = fitz_doc[index].get_text("text") or ""
                        except Exception as error:
                            logger.warning("PyMuPDF page %d failed: %s", index + 1, error)

                    # Keep whichever parser recovered more actual words.
                    chosen = fitz_text if len(fitz_text.split()) > len(plumber_text.split()) else plumber_text

                    # Education is frequently stored in PDF tables. Plain
                    # extract_text() can omit cell boundaries or lose cells,
                    # so append table rows as a second, structured text source.
                    if index < len(plumber_pages):
                        try:
                            table_rows = []
                            for table in (plumber_pages[index].extract_tables() or []):
                                for row in table or []:
                                    cells = [
                                        re.sub(r"\s+", " ", str(cell or "")).strip()
                                        for cell in row
                                    ]
                                    if any(cells):
                                        table_rows.append(" | ".join(cells))
                            table_text = "\n".join(table_rows)
                            if table_text and table_text not in chosen:
                                chosen = (chosen + "\n" + table_text).strip()
                        except Exception as error:
                            logger.info(
                                "PDF table extraction skipped on page %d: %s",
                                index + 1, error,
                            )

                    # OCR only pages with little/no selectable text. This also
                    # recovers scanned pages inside otherwise searchable PDFs.
                    if len(chosen.split()) < 15 and fitz_doc and OCR_AVAILABLE:
                        try:
                            if configure_tesseract():
                                page = fitz_doc[index]
                                pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                                image = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                                ocr_text = pytesseract.image_to_string(image) or ""
                                if len(ocr_text.split()) > len(chosen.split()):
                                    chosen = ocr_text
                        except Exception as error:
                            logger.warning("OCR failed on PDF page %d: %s", index + 1, error)

                    page_texts.append(chosen)
            finally:
                if fitz_doc:
                    fitz_doc.close()

    except Exception as error:
        logger.warning("PDF extraction error: %s", error)

    text = "\n".join(page_texts).strip()
    if text:
        return text

    # Final fallback for a fully image-based PDF.
    try:
        logger.info("No selectable PDF text found. Trying full-document OCR...")
        return extract_scanned_pdf_text(filepath)
    except Exception as error:
        logger.warning("PDF OCR error: %s", error)
        return ""


# ============================================================
# DOC AND DOCX TEXT EXTRACTION
# ============================================================

def extract_word_text(filepath, extension):
    """
    DOCX files use python-docx.
    Legacy DOC files are converted through LibreOffice.
    """

    temp_dir = None

    try:
        if Document is None:
            raise RuntimeError(
                "Word support requires python-docx. "
                "Run: pip install python-docx"
            )

        if extension == "docx":
            document = Document(filepath)

        elif extension == "doc":
            libreoffice = (
                shutil.which("soffice")
                or shutil.which("libreoffice")
            )

            if not libreoffice:
                raise RuntimeError(
                    "Legacy DOC support requires LibreOffice installed "
                    "and available on PATH."
                )

            temp_dir = tempfile.mkdtemp(prefix="resume_doc_")

            result = subprocess.run(
                [
                    libreoffice,
                    "--headless",
                    "--convert-to",
                    "docx",
                    "--outdir",
                    temp_dir,
                    filepath,
                ],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )

            converted_path = os.path.join(
                temp_dir,
                os.path.splitext(os.path.basename(filepath))[0]
                + ".docx",
            )

            if result.returncode != 0 or not os.path.isfile(converted_path):
                details = (result.stderr or result.stdout or "").strip()
                raise RuntimeError(
                    "Could not convert DOC to DOCX."
                    + (f" Details: {details}" if details else "")
                )

            document = Document(converted_path)

        else:
            return ""

        extracted_parts = []

        for paragraph in document.paragraphs:
            if paragraph.text and paragraph.text.strip():
                extracted_parts.append(paragraph.text.strip())

        # Resume skills and experience are often inside tables.
        for table in document.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells]
                if any(cells):
                    extracted_parts.append(" | ".join(cells))

        return "\n".join(extracted_parts)

    finally:
        if temp_dir:
            shutil.rmtree(temp_dir, ignore_errors=True)


def extract_text_from_file(filepath, extension):
    if extension == "pdf":
        return extract_pdf_text(filepath)

    if extension in ("doc", "docx"):
        return extract_word_text(filepath, extension)

    return ""


# ============================================================
# RESUME VALIDATION
# ============================================================

MIN_RESUME_SECTIONS = 3
MIN_RESUME_SCORE = 8
MIN_RESUME_WORDS = 80
MAX_RESUME_WORDS = 5000

RESUME_SECTION_HEADINGS = {
    "personal_details": [
        "contact", "personal information", "personal details",
        "profile details", "contact information", "contact details",
    ],
    "summary": [
        "summary", "profile summary", "professional summary",
        "career summary", "about me", "profile", "professional profile",
    ],
    "objective": [
        "objective", "career objective", "career goals",
        "professional objective",
    ],
    "education": [
        "education", "educational background", "academic background",
        "academic details", "academic qualifications",
        "academic qualification", "educational qualifications",
        "educational qualification", "qualifications",
        "education & credentials", "education and credentials",
    ],
    "skills": [
        "skills", "technical skills", "key skills", "core skills",
        "technical expertise", "competencies", "core competencies",
        "skills & tools", "skills and tools", "technical proficiency",
        "skill set", "skill sets", "key skill set", "areas of expertise",
        "professional skills", "programming skills", "top skills",
        "technical skill", "skill summary",
    ],
    "experience": [
        "experience", "work experience", "employment history",
        "professional experience", "work history", "professional background",
        "career history", "employment experience", "employment",
        "career experience", "professional employment",
    ],
    "internship": [
        "internship", "internships", "internship experience",
        "industrial training", "training experience",
    ],
    "projects": [
        "projects", "academic projects", "personal projects",
        "technical projects", "project experience", "project",
        "key projects", "project work", "current projects",
        "previous projects", "academic project", "project descriptions",
        "projects description", "selected projects", "projects delivered",
        "project highlights",
    ],
    "certifications": [
        "certifications", "certificates", "professional certifications",
        "certification", "courses", "training",
    ],
    "achievements": [
        "achievements", "awards", "accomplishments", "honors", "honours",
        "awards & achievements", "awards and achievements",
    ],
    "languages": [
        "languages", "language proficiency", "languages known",
    ],
    "activities": [
        "extracurricular activities", "extra curricular activities",
        "co-curricular activities", "cocurricular activities",
        "volunteering", "activities",
    ],
    "publications": [
        "publications", "research publications", "papers published",
    ],
    "responsibilities": [
        "positions of responsibility", "leadership experience",
        "responsibilities",
    ],
    "interests": [
        "interests", "hobbies", "personal interests",
    ],
    "references": [
        "references", "professional references",
    ],
}

ALL_RESUME_HEADINGS = {
    name
    for names in RESUME_SECTION_HEADINGS.values()
    for name in names
}

NON_RESUME_KEYWORDS = [
    "gate application",
    "gate exam",
    "gate registration",
    "application form",
    "application number",
    "registration number",
    "admit card",
    "hall ticket",
    "exam center",
    "examination centre",
    "examination center",
    "candidate declaration",
    "candidate signature",
    "signature of candidate",
    "payment details",
    "fee payment",
    "application fee",
    "marksheet",
    "mark sheet",
    "academic transcript",
    "grade card",
    "semester marks",
    "statement of marks",
    "provisional certificate",
    "degree certificate",
    "bonafide certificate",
    "bonafide letter",
    "transfer certificate",
    "migration certificate",
    "offer letter",
    "appointment letter",
    "joining letter",
    "employment offer",
    "salary slip",
    "salary statement",
    "payslip",
    "pay slip",
    "relieving letter",
    "experience certificate",
    "job posting",
    "terms and conditions of employment",
    "invoice no",
    "invoice number",
    "bill to",
    "receipt no",
    "receipt number",
    "identity proof",
    "identity card",
    "aadhaar",
    "passport application",
]

NON_RESUME_STYLE_MARKERS = [
    "dear sir",
    "dear madam",
    "dear hiring",
    "dear recruiter",
    "to whom it may concern",
    "yours sincerely",
    "yours faithfully",
    "sincerely,",
    "table of contents",
    "chapter 1",
]

EMAIL_REGEX = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)

PHONE_REGEX = re.compile(
    r"(?:\+?\d{1,3}[\s-]?)?[6-9]\d{4}[\s-]?\d{5}\b"
    r"|\+\d{1,3}[\s-]?\d{6,12}\b"
)

DATE_RANGE_REGEX = re.compile(
    r"\b(?:19|20)\d{2}\s*(?:-|–|—|to)\s*"
    r"(?:(?:19|20)\d{2}|present|current|ongoing)\b",
    re.IGNORECASE,
)

YEAR_REGEX = re.compile(r"\b(?:19|20)\d{2}\b")

# FIX: "b.e" and "m.e" now REQUIRE the dot. Before, "b\.?\s?e" also
# matched the ordinary English words "be" and "me", so almost every
# text received the degree point.
DEGREE_REGEX = re.compile(
    r"\b(?:b\.?\s?tech|m\.?\s?tech|b\.\s?e\b|m\.\s?e\b|"
    r"b\.?\s?sc|m\.?\s?sc|b\.?\s?c\.?\s?a|m\.?\s?c\.?\s?a|"
    r"mba|bachelor|master|cgpa|gpa|intern(?:ship)?)\b",
    re.IGNORECASE,
)

BULLET_REGEX = re.compile(r"^\s*[•●▪■◦○\-–]\s*\S")

NAME_LINE_REGEX = re.compile(
    r"[A-Za-z][A-Za-z.'\-]*"
    r"(?:\s+[A-Za-z][A-Za-z.'\-]*){1,3}"
)


def normalize_heading(text):
    """Normalise headings, including letter-spaced PDF design headings."""
    text = (text or "").replace("\u200b", "").replace("\ufeff", "")
    text = re.sub(r"[^a-z& ]", " ", text.lower())
    words = re.sub(r"\s+", " ", text).strip().split()

    # Designed resumes sometimes extract headings as "S K I L L S".
    if len(words) >= 2 and all(len(word) == 1 for word in words):
        text = "".join(words)
    else:
        text = " ".join(words)

    return text


def find_resume_sections(lines):
    """Recognise headings across columns, stylised text and common variants."""
    found = set()
    heading_lookup = {
        normalize_heading(alias): section
        for section, aliases in RESUME_SECTION_HEADINGS.items()
        for alias in aliases
    }

    for line in lines:
        stripped = (line or "").replace("\u200b", "").replace("\ufeff", "").strip()
        if not stripped:
            continue

        # PDF parsers can place two-column headings on the same line.
        candidates = re.split(r"\s{2,}", stripped)

        for candidate in candidates:
            candidate = re.sub(r"^[\s•●▪■◦○\-–—|]+", "", candidate)
            candidate = re.sub(r"[\s:|]+$", "", candidate)
            if not candidate:
                continue

            if ":" in candidate:
                candidate = candidate.split(":", 1)[0]

            normalized = normalize_heading(candidate)
            if not normalized:
                continue

            # Exact heading matches avoid counting ordinary body sentences.
            if normalized in heading_lookup:
                found.add(heading_lookup[normalized])
                continue

            # Allow known headings with short suffixes, e.g. "Education
            # & Credentials", without fuzzy matching arbitrary body text.
            for alias, section in heading_lookup.items():
                if normalized.startswith(alias + " "):
                    found.add(section)
                    break

    return found


def has_name_line(lines):
    for line in lines[:5]:
        stripped = line.strip()

        if len(stripped) > 40:
            continue

        if not NAME_LINE_REGEX.fullmatch(stripped):
            continue

        if normalize_heading(stripped) in ALL_RESUME_HEADINGS:
            continue

        return True

    return False


def validate_resume(text):
    if not text or not text.strip():
        return False, "no readable text was found.", 0

    text = text.strip()
    lines = [line for line in text.splitlines() if line.strip()]
    word_count = len(text.split())
    text_lower = re.sub(r"\s+", " ", text.lower())

    if len(text) < 150 or word_count < MIN_RESUME_WORDS:
        return False, "it has too little text to be a resume.", 0

    if word_count > MAX_RESUME_WORDS:
        return False, "it is too long to be a resume (looks like a report or book).", 0

    top_of_document = text_lower[:600]
    non_resume_hits = [
        keyword for keyword in NON_RESUME_KEYWORDS
        if keyword in text_lower
    ]
    top_hits = [
        keyword for keyword in non_resume_hits
        if keyword in top_of_document
    ]

    if top_hits or len(non_resume_hits) >= 2:
        return False, "it looks like another type of document (not a resume).", 0

    sections_found = find_resume_sections(lines)

    if len(sections_found) < MIN_RESUME_SECTIONS:
        return (
            False,
            f"only {len(sections_found)} resume section(s) found "
            f"(need at least {MIN_RESUME_SECTIONS}, such as Education, "
            "Skills, Projects or Experience).",
            0,
        )

    header_text = "\n".join(lines[:12])
    has_email_in_header = bool(EMAIL_REGEX.search(header_text))
    has_phone_in_header = bool(PHONE_REGEX.search(header_text))
    has_email = bool(EMAIL_REGEX.search(text))
    has_phone = bool(PHONE_REGEX.search(text))

    if not (has_email or has_phone):
        return False, "no email address or phone number found.", 0

    score = 0

    score += 5 if len(sections_found) >= 4 else 4
    score += 2 if has_email_in_header or has_phone_in_header else 1

    if "linkedin.com" in text_lower or "github.com" in text_lower:
        score += 1

    if has_name_line(lines):
        score += 1

    bullet_count = sum(1 for line in lines if BULLET_REGEX.match(line))
    if bullet_count >= 3:
        score += 2

    if DATE_RANGE_REGEX.search(text) or len(YEAR_REGEX.findall(text)) >= 2:
        score += 1

    if DEGREE_REGEX.search(text):
        score += 1

    average_words_per_line = word_count / max(len(lines), 1)
    if average_words_per_line < 12:
        score += 1

    for marker in NON_RESUME_STYLE_MARKERS:
        if re.search(r"(?<!\w)" + re.escape(marker) + r"(?!\w)", text_lower):
            score -= 3

    # "Abstract" only counts when it is a heading on its own line, so
    # resumes that say "abstraction" or "abstract classes" are not penalised.
    if any(normalize_heading(line) == "abstract" for line in lines):
        score -= 3

    logger.info(
        "[resume-check] sections=%s bullets=%d words=%d score=%d",
        sorted(sections_found),
        bullet_count,
        word_count,
        score,
    )

    if score < MIN_RESUME_SCORE:
        return (
            False,
            "it does not look like a resume (structure and layout do not match).",
            score,
        )

    return True, "ok", score


def is_valid_resume(text):
    is_valid, _, _ = validate_resume(text)
    return is_valid


# ============================================================
# JOB DESCRIPTION VALIDATION
# ============================================================

MIN_JD_WORDS = 15
MAX_JD_WORDS = 4000

JD_SIGNAL_PHRASES = [
    "responsibilit",
    "requirement",
    "qualification",
    "we are looking",
    "looking for",
    "job description",
    "job title",
    "about the role",
    "about the job",
    "role",
    "position",
    "hiring",
    "vacancy",
    "opening",
    "must have",
    "preferred",
    "eligib",
    "years of experience",
    "experience in",
    "experience with",
    "knowledge of",
    "proficiency",
    "ability to",
    "candidate",
    "join our",
    "skills required",
    "required skills",
    "key skills",
    "what you will",
    "what you'll",
]


def count_jd_signals(text_lower):
    return sum(
        1 for phrase in JD_SIGNAL_PHRASES
        if re.search(r"(?<!\w)" + re.escape(phrase), text_lower)
    )


def validate_job_description(job_description):
    """
    Accept only text that looks like a real Job Description.
    Returns (is_valid, message).
    """
    text = (job_description or "").strip()
    word_count = len(text.split())

    if word_count < MIN_JD_WORDS:
        return (
            False,
            "The Job Description is too short. Please paste the complete "
            "JD (role, responsibilities, required skills and experience).",
        )

    if word_count > MAX_JD_WORDS:
        return (
            False,
            "The Job Description is too long. Please paste only the JD "
            "text, not a whole document.",
        )

    text_lower = text.lower()
    lines = [line for line in text.splitlines() if line.strip()]

    jd_signals = count_jd_signals(text_lower)
    jd_skills = find_skills_in_text(text)

    # A resume pasted into the JD box: resume sections + contact details
    # at the top, and almost no JD wording.
    top_of_text = "\n".join(lines[:8])
    has_contact_at_top = bool(
        EMAIL_REGEX.search(top_of_text) or PHONE_REGEX.search(top_of_text)
    )

    if (
        len(find_resume_sections(lines)) >= 3
        and has_contact_at_top
        and jd_signals < 2
    ):
        return (
            False,
            "This looks like a resume, not a Job Description. "
            "Please paste the JD text.",
        )

    if jd_signals < 2 and len(jd_skills) < 2:
        return (
            False,
            "This does not look like a Job Description. Please paste a JD "
            "that describes the role, required skills and experience.",
        )

    return True, "ok"


# ============================================================
# REQUIRED EXPERIENCE FROM JD
# ============================================================

def extract_required_experience(job_description):
    text = (job_description or "").lower()

    year_word = r"y(?:ea)?rs?"

    # Explicit numbers come first, so "Freshers can also apply. 5 years
    # of experience in Python" correctly requires 5 years.
    range_match = re.search(
        r"(\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*(\d+(?:\.\d+)?)\s*\+?\s*"
        + year_word,
        text,
    )
    if range_match:
        return float(range_match.group(1))

    plus_match = re.search(
        r"(\d+(?:\.\d+)?)\s*\+\s*" + year_word,
        text,
    )
    if plus_match:
        return float(plus_match.group(1))

    minimum_match = re.search(
        r"(?:minimum|at\s*least|more than or equal to)\s*"
        r"(\d+(?:\.\d+)?)\s*" + year_word,
        text,
    )
    if minimum_match:
        return float(minimum_match.group(1))

    # A few words may sit between "years" and "experience", e.g.
    # "3 years post-qualification work experience".
    experience_match = re.search(
        r"(\d+(?:\.\d+)?)\s*" + year_word + r"\b[^.\n]{0,40}?experience",
        text,
    )
    if experience_match:
        return float(experience_match.group(1))

    fresher_patterns = [
        r"\bfresher\b",
        r"\bfreshers\b",
        r"\bentry[\s-]?level\b",
        r"\bno experience\b",
        r"\bwithout experience\b",
        r"\bzero\s+years?\b",
    ]

    for pattern in fresher_patterns:
        if re.search(pattern, text):
            return 0.0

    return 0.0


# ============================================================
# MANDATORY EDUCATION CHECK
# ============================================================
# The JD may say "Mandatory: M.Tech". Then a resume must contain that
# degree. A different degree (B.Tech, MBA, MCA ...) does NOT replace it.
#
# Degree names and the patterns that detect them (text is lower-case).
# "b.e" / "m.e" REQUIRE the dots, so the plain words "be" and "me" are
# never read as degrees.

DEGREE_PATTERNS = {
    "M.Tech": [
        r"\bm\.?\s?tech\b",
        r"\bmaster(?:'s|s)? of technology\b",
        r"\bm\.\s?e\b",
        r"\bmaster(?:'s|s)? of engineering\b",
    ],
    "M.IT": [
        r"\bm\.?\s?i\.?\s?t\.?\b",
        r"\bmaster(?:'s|s)? of information technology\b",
        r"\bmaster(?:'s|s)? in information technology\b",
    ],
    "B.Tech": [
        r"\bb\.?\s?tech\b",
        r"\bbachelor(?:'s|s)? of technology\b",
        r"\bb\.\s?e\b",
        r"\bbachelor(?:'s|s)? of engineering\b",
    ],
    # Computer Science bachelor's degree.
    "B.CS": [
        r"\bb\.?\s?cs\b",
        r"\bbachelor(?:'s|s)? of computer science\b",
        r"\bbachelor(?:'s|s)? in computer science\b",
        r"\bbachelor(?:'s|s)? of computing\b",
        r"\bbachelor(?:'s|s)? in computing\b",
    ],
    "MCA": [
        r"\bm\.?\s?c\.?\s?a\b",
        r"\bmaster(?:'s|s)? of computer applications?\b",
    ],
    "BCA": [
        r"\bb\.?\s?c\.?\s?a\b",
        r"\bbachelor(?:'s|s)? of computer applications?\b",
    ],
    "MBA": [
        r"\bmba\b",
        r"\bmaster(?:'s|s)? of business administration\b",
    ],
    "M.Sc": [
        r"\bm\.?\s?sc\b",
        r"\bmaster(?:'s|s)? of science\b",
    ],
    "B.Sc": [
        r"\bb\.?\s?sc\b",
        r"\bbachelor(?:'s|s)? of science\b",
    ],
    "PhD": [
        r"\bph\.?\s?d\b",
        r"\bdoctorate\b",
    ],
}

# Every degree named in the JD is a REQUIREMENT (any one is enough)...
# ...unless the sentence only says the degree is nice to have.
EDU_OPTIONAL_REGEX = re.compile(
    r"\b(?:preferred|desirable|good\s+to\s+have|nice\s+to\s+have|"
    r"advantage|optional)\b|\bplus\b"
)

# Sentences like "B.Tech, MBA ... do not satisfy the requirement" list
# degrees that are NOT accepted, so they must not become requirements.
EDU_NEGATIVE_REGEX = re.compile(
    r"\b(?:do(?:es)?\s+not|don't|doesn't|cannot|can't|will\s+not|"
    r"not\s+(?:accepted|considered|eligible|valid|sufficient|allowed)|"
    r"insufficient|without|excluding|except|other\s+than)\b"
)


def find_degrees_in_text(text):
    """Returns the set of degree names found in the text."""
    text = (text or "").lower()
    found = set()

    for degree, patterns in DEGREE_PATTERNS.items():
        if any(re.search(pattern, text) for pattern in patterns):
            found.add(degree)

    return found


def extract_required_degrees(job_description):
    """
    Degrees the JD asks for. Any ONE of them is enough (for example
    "B.Tech or M.Tech"). Degrees in sentences that say "preferred" or
    "not accepted" are ignored. Empty set = the JD names no degree, so
    the education check is skipped.
    """
    text = (job_description or "").replace("\r", "\n")

    # Split into sentences / lines. The dot inside "M.Tech" or "B.E."
    # must not split a sentence, so only ". Capital" and ";" split.
    sentences = re.split(
        r"\n+|;|(?<=[a-z0-9\)])\.\s+(?=[A-Z])",
        text,
    )

    required = set()

    for sentence in sentences:
        sentence = sentence.strip().lower()

        if not sentence:
            continue

        # "M.Tech (B.Tech not accepted)": drop the bracket that lists
        # what is NOT accepted, keep the rest of the sentence.
        sentence = re.sub(
            r"\([^)]*\)",
            lambda m: "" if EDU_NEGATIVE_REGEX.search(m.group(0)) else m.group(0),
            sentence,
        )

        if EDU_NEGATIVE_REGEX.search(sentence):
            continue

        if EDU_OPTIONAL_REGEX.search(sentence):
            continue

        required |= find_degrees_in_text(sentence)

    return required


# Education headings may be extracted as standalone lines, table cells,
# or inline text separated by PDF column/table delimiters.
EDU_SECTION_HEADING_REGEX = re.compile(
    r"(?i)(?<![a-z])(?:"
    r"education(?:al)?(?:\s+(?:details?|background|qualifications?|"
    r"credentials?|profile|record))?"
    r"|academics?(?:\s+(?:details?|background|qualifications?|"
    r"credentials?|profile|record))?"
    r"|academic\s+(?:details?|background|qualifications?|credentials?|"
    r"profile|record)"
    r"|scholastic\s+record"
    r"|qualifications?"
    r")\s*:?(?![a-z])"
)

EDU_SECTION_END_REGEX = re.compile(
    r"(?i)(?<![a-z])(?:professional\s+experience|work\s+experience|"
    r"work\s+history|employment(?:\s+history)?|experience|internships?|"
    r"technical\s+skills?|skills|current\s+projects?|previous\s+projects?|"
    r"projects?|certifications?|achievements?|awards?|publications?|"
    r"languages?|professional\s+summary|summary|profile|objective|"
    r"career\s+objective|interests?|hobbies?)\s*:?(?![a-z])"
)

# Explicit qualifications plus common Indian resume table labels.
DEGREE_PATTERNS.update({
    "Bachelors": [
        r"\bbachelor(?:'s|s)?\b",
        r"\bgraduation\b",
        r"\bundergraduate\b",
    ],
    "Postgraduate": [
        r"\bpost[\s-]?graduate\b",
        r"\bpost[\s-]?graduation\b",
    ],
})


def _extract_education_section(resume_text):
    """
    Return only text belonging to an education section.

    Supports headings on their own line and flattened PDF text such as
    'EDUCATION | Qualification | University | Year | CGPA ...'.
    Does not fall back to the entire resume: that caused project text to
    be misclassified as qualifications.
    """
    text = (resume_text or "").replace("\u200b", " ").replace("\ufeff", " ")
    if not text.strip():
        return ""

    # Prefer a clear heading near the beginning of a line or after a
    # common PDF/table delimiter. Avoid matching words inside sentences.
    starts = []
    for match in EDU_SECTION_HEADING_REGEX.finditer(text):
        prefix = text[max(0, match.start() - 100):match.start()]
        if not prefix.strip() or re.search(r"[\r\n|•●▪■]\s*$", prefix):
            starts.append(match)

    if not starts:
        # Some parsers concatenate text without preserving newlines.
        # Accept an explicit "Education:" / "Education Details:" label.
        starts = list(re.finditer(
            r"(?i)\b(?:education|educational\s+qualifications?|"
            r"academic\s+qualifications?|education\s+details)\s*:",
            text,
        ))

    sections = []
    for heading in starts:
        section_start = heading.end()
        end_match = EDU_SECTION_END_REGEX.search(text, section_start)
        section_end = end_match.start() if end_match else len(text)
        candidate = text[section_start:section_end].strip(" \t\r\n|:;")
        if candidate:
            sections.append(candidate)

    # Multiple Education headings can occur in multi-column resumes.
    return "\n".join(sections)


# Lines that look like an education entry (degree + institution/score/year),
# used ONLY when no education heading could be found. Project and job
# bullets are excluded so they are never read as qualifications.
_EDU_INSTITUTION_REGEX = re.compile(
    r"(?i)\b(?:university|college|institute|institution|school|academy|"
    r"iit|nit|iiit|cgpa|gpa|percentage|aggregate)\b|\d{1,3}(?:\.\d+)?\s?%"
)
_EDU_WORK_LINE_REGEX = re.compile(
    r"(?i)\b(?:developed|worked|built|designed|implemented|managed|led|"
    r"created|responsible|experience\s+(?:in|with|of)|years?\s+of)\b"
)


def _extract_education_lines_fallback(resume_text):
    text = (resume_text or "").replace("\u200b", " ").replace("\ufeff", " ")
    lines = [re.sub(r"\s+", " ", ln).strip(" \t•●▪■-–") for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    picked = []
    for i, line in enumerate(lines):
        if not find_degrees_in_text(line):
            continue
        if _EDU_WORK_LINE_REGEX.search(line):
            continue
        # Degree and college/score are often on neighbouring lines.
        window = " ".join(lines[max(0, i - 1):i + 2])
        if _EDU_INSTITUTION_REGEX.search(window) or re.search(r"\b(19|20)\d{2}\b", window):
            picked.append(line)
    return "\n".join(picked)



def _extract_education_label_fallback(resume_text):
    """
    Last-resort detector for education TABLES that a PDF parser has split
    into one cell per line, for example:

        M.Tech / Computer Science and Engineering / Some College / 2014

    A line counts only when it is (almost) just a degree label and a year
    or an institution word appears within the next few lines. Job and
    project bullets are never used.
    """
    text = (resume_text or "").replace("\u200b", " ").replace("\ufeff", " ")
    lines = [re.sub(r"\s+", " ", ln).strip(" \t\u2022|-") for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    picked = []
    for i, line in enumerate(lines):
        if len(line) > 40 or len(line.split()) > 5:
            continue
        if _EDU_WORK_LINE_REGEX.search(line):
            continue
        if not find_degrees_in_text(line.lower()):
            continue
        window = " ".join(lines[i:i + 8])
        if (re.search(r"\b(19|20)\d{2}\b", window)
                and _EDU_INSTITUTION_REGEX.search(window)):
            picked.append(line)
    return "\n".join(picked)


def find_institution_only(resume_text):
    """Name of a college/university found in the resume, or ''.
    Used only to explain a 'needs manual review' result."""
    text = (resume_text or "").replace("\u200b", " ")
    for line in text.splitlines():
        line = re.sub(r"\s+", " ", line).strip(" \t\u2022|-")
        if not line or len(line) > 60 or len(line.split()) > 7:
            continue
        if re.search(r"(?i)junit|unit\s+test", line):
            continue
        if re.search(
            r"(?i)\b(?:engineering\s+college|college\s+of\s+engineering|"
            r"institute|university|iit|nit|iiit|polytechnic|college)\b",
            line,
        ):
            return line
    return ""


def extract_candidate_degrees(resume_text):
    """
    Detect qualifications only from the education section. Recognises
    conventional degree names and table-style labels such as Graduation,
    Bachelor's, Post-Graduate and course/specialisation in adjacent cells.
    """
    education_text = _extract_education_section(resume_text)
    if not education_text:
        education_text = _extract_education_lines_fallback(resume_text)
    if not education_text:
        education_text = _extract_education_label_fallback(resume_text)
    if not education_text:
        logger.info("[education] No explicit education section detected")
        return set()

    cleaned = re.sub(r"\s+", " ", education_text).lower()
    degrees = find_degrees_in_text(cleaned)

    # Table format: Qualification=Graduation; Course=Computer Science
    # Engineering. Infer B.Tech only when the row explicitly says
    # graduation/bachelor and the course is an engineering discipline.
    graduation_present = bool(re.search(
        r"\b(?:graduation|graduate|bachelor(?:'s|s)?|undergraduate)\b",
        cleaned,
    ))
    engineering_specialisation = bool(re.search(
        r"\b(?:computer\s+science(?:\s+and)?\s+engineering|"
        r"information\s+technology|electronics(?:\s+and\s+"
        r"communication)?(?:\s+engineering)?|"
        r"electrical\s+and\s+electronics\s+engineering|"
        r"electronics\s+and\s+telecommunications?|"
        r"mechanical\s+engineering|civil\s+engineering)\b",
        cleaned,
    ))
    short_specialisation = bool(re.search(r"\b(?:cse|it|ece)\b", cleaned))

    if graduation_present and (engineering_specialisation or short_specialisation):
        degrees.add("B.Tech")

    # Do not report school-level qualifications as university degrees.
    degrees.discard("SSC")
    degrees.discard("HSC")
    degrees.discard("10th")
    degrees.discard("12th")

    logger.info(
        "[education] section_found=True degrees=%s extracted_chars=%d",
        sorted(degrees), len(education_text),
    )
    return degrees


def check_education(required_degrees, candidate_degrees):
    """Return whether the candidate satisfies the JD education requirement."""
    if not required_degrees:
        return True, ""

    # Direct match.
    if required_degrees & candidate_degrees:
        return True, ""

    # Closely related CS degrees are accepted for CS/IT-oriented requirements.
    education_equivalents = {
        "B.CS": {"B.Tech", "M.Tech", "MCA", "BCA", "B.Sc"},
        "B.Sc": {"B.Tech", "M.Tech", "MCA", "BCA", "B.CS"},
        "BCA": {"B.Tech", "MCA", "B.CS", "B.Sc"},
        "MCA": {"B.Tech", "M.Tech", "BCA", "B.CS", "B.Sc"},
        "B.Tech": {"M.Tech", "B.CS", "BCA", "B.Sc"},
        "M.Tech": {"B.CS", "M.IT"},
        "M.IT": {"M.Tech", "B.Tech", "B.CS", "MCA", "M.Sc"},
    }

    for candidate_degree in candidate_degrees:
        if required_degrees & education_equivalents.get(candidate_degree, set()):
            return True, ""

    required_text = " or ".join(sorted(required_degrees))
    found_text = (
        ", ".join(sorted(candidate_degrees))
        if candidate_degrees
        else "no degree found"
    )

    return False, (
        f"The JD makes {required_text} mandatory, but the resume shows "
        f"{found_text}."
    )


# ============================================================
# CANDIDATE EXPERIENCE
# ============================================================

MONTH_NUMBERS = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

# FIX: the end of a range can now also be "ongoing", "now",
# "till date" or "till now" (all mean: the job is still going on).
EXPERIENCE_DATE_RANGE_REGEX = re.compile(
    r"(?:(?P<start_month>[a-z]{3,9})\.?\s+)?(?P<start_year>20\d{2})"
    r"\s*(?:-|–|—|to)\s*"
    r"(?:(?P<end_month>[a-z]{3,9})\.?\s+)?"
    r"(?P<end_year>20\d{2}|present|current|ongoing|now|till\s+date|till\s+now)\b",
    re.IGNORECASE,
)

# Numeric date ranges such as 30/05/2022 - 08/08/2023 and
# 08-08-2023 - Currently working.
EXPERIENCE_NUMERIC_DATE_RANGE_REGEX = re.compile(
    r"(?P<start_day>\d{1,2})[/-](?P<start_month_num>\d{1,2})[/-]"
    r"(?P<start_year_num>20\d{2})(?:\s*(?:-|–|—|to)\s*|\s{2,})"
    r"(?:(?P<end_day>\d{1,2})[/-](?P<end_month_num>\d{1,2})[/-])?"
    r"(?P<end_year_num>20\d{2}|present|current|ongoing|now|currently\s+working|till\s+date|till\s+now)\b",
    re.IGNORECASE,
)


def extract_candidate_experience(resume_text):
    text = (resume_text or "").lower()

    heading_pattern = re.compile(
        r"(?im)^\s*(?:professional\s+experience|work\s+experience|"
        r"work\s+history|employment\s+history|employment|experience|"
        r"internships?|professional\s+internships?)\s*:?\s*$"
    )

    next_heading_pattern = re.compile(
        r"(?im)^\s*(?:education|academic\s+background|"
        r"academic\s+qualifications?|technical\s+skills?|skills|"
        r"projects?|academic\s+projects?|personal\s+projects?|"
        r"certifications?|achievements?|awards?|publications?|"
        r"languages?|contact|professional\s+summary|summary|profile|"
        r"objective|career\s+objective|interests?|hobbies?)\s*:?\s*$"
    )

    sections = []

    for match in heading_pattern.finditer(text):
        section_start = match.end()
        next_match = next_heading_pattern.search(text, section_start)

        section_end = next_match.start() if next_match else len(text)
        section_text = text[section_start:section_end].strip()

        if section_text:
            sections.append(section_text)

    experience_text = "\n".join(sections)

    # Statements such as "2 years of experience" can appear anywhere
    # (for example in the summary).
    months_match = re.search(
        r"(\d+(?:\.\d+)?)\s*months?"
        r"(?:\s+of)?\s+(?:relevant\s+)?experience\b",
        text,
    )

    if months_match:
        return round(float(months_match.group(1)) / 12, 2)

    years_match = re.search(
        r"(\d+(?:\.\d+)?)\s*\+?\s*years?"
        r"(?:\s+of)?\s+(?:relevant\s+)?experience\b",
        text,
    )

    if years_match:
        return float(years_match.group(1))

    # Date ranges are counted ONLY inside Experience / Internship
    # sections. Education ("2023 - 2027") and project dates are ignored.
    # No experience section means 0 years.
    if not experience_text:
        return 0.0

    now = datetime.now()
    current_total_months = now.year * 12 + now.month
    total_months = 0

    parsed_ranges = []

    # DD/MM/YYYY and DD-MM-YYYY ranges.
    for match in EXPERIENCE_NUMERIC_DATE_RANGE_REGEX.finditer(experience_text):
        start_year = int(match.group("start_year_num"))
        start_month = int(match.group("start_month_num"))
        if not 1 <= start_month <= 12:
            continue

        start_total = start_year * 12 + start_month
        end_year_text = match.group("end_year_num")

        if end_year_text.isdigit():
            end_month = int(match.group("end_month_num") or 1)
            if not 1 <= end_month <= 12:
                continue
            end_total = int(end_year_text) * 12 + end_month
        else:
            end_total = current_total_months

        end_total = min(end_total, current_total_months)
        if end_total > start_total:
            parsed_ranges.append((start_total, end_total))

    # Month/year and year-only ranges.
    for match in EXPERIENCE_DATE_RANGE_REGEX.finditer(experience_text):
        start_year = int(match.group("start_year"))
        start_month = MONTH_NUMBERS.get(match.group("start_month") or "", 1)
        end_year_text = match.group("end_year")

        if not end_year_text.isdigit():
            end_total = current_total_months
        else:
            end_month = MONTH_NUMBERS.get(match.group("end_month") or "", 1)
            end_total = int(end_year_text) * 12 + end_month

        start_total = start_year * 12 + start_month
        end_total = min(end_total, current_total_months)
        if end_total > start_total:
            parsed_ranges.append((start_total, end_total))

    # Merge overlaps so simultaneous jobs are not double-counted.
    parsed_ranges.sort()
    merged = []
    for start_total, end_total in parsed_ranges:
        if not merged or start_total > merged[-1][1]:
            merged.append([start_total, end_total])
        else:
            merged[-1][1] = max(merged[-1][1], end_total)

    total_months = sum(end - start for start, end in merged)
    return round(total_months / 12, 2)


# ============================================================
# SBERT CHUNKING
# ============================================================
# all-MiniLM-L6-v2 reads at most ~256 tokens. Chunks of about 120 words
# stay inside that limit, so the WHOLE resume and JD are used instead of
# only their first few lines.

SBERT_CHUNK_WORDS = 120
SBERT_CHUNK_OVERLAP = 30


def split_into_chunks(
    text,
    max_words=SBERT_CHUNK_WORDS,
    overlap=SBERT_CHUNK_OVERLAP,
):
    words = re.findall(r"\S+", text or "")

    if not words:
        return [""]

    step = max(max_words - overlap, 1)
    chunks = []

    for start in range(0, len(words), step):
        chunks.append(" ".join(words[start:start + max_words]))

        if start + max_words >= len(words):
            break

    return chunks


# ============================================================
# SBERT SEMANTIC SIMILARITY
# ============================================================

def _cosine(vector_a, vector_b):
    denominator = float(np.linalg.norm(vector_a) * np.linalg.norm(vector_b))

    if denominator == 0:
        return 0.0

    return float(np.dot(vector_a, vector_b) / denominator)


def calculate_sbert_similarity(job_description, resume_text):
    jd_text = (job_description or "").strip()
    resume_text = (resume_text or "").strip()

    if not jd_text or not resume_text:
        return 0.0

    jd_chunks = split_into_chunks(jd_text)
    resume_chunks = split_into_chunks(resume_text)

    jd_vectors = np.asarray(
        sbert_model.encode(
            jd_chunks,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
    )

    resume_vectors = np.asarray(
        sbert_model.encode(
            resume_chunks,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
    )

    # Whole-document similarity: average of all chunk embeddings.
    overall_similarity = _cosine(
        jd_vectors.mean(axis=0),
        resume_vectors.mean(axis=0),
    )

    # Coverage: for every JD chunk, the best matching resume chunk.
    similarity_matrix = np.matmul(jd_vectors, resume_vectors.T)
    chunk_similarity = float(similarity_matrix.max(axis=1).mean())

    semantic_similarity = (
        overall_similarity * 0.60
        + chunk_similarity * 0.40
    )

    semantic_score = max(
        0.0,
        min(100.0, semantic_similarity * 100.0),
    )

    return round(semantic_score, 2)


# ============================================================
# SBERT SKILL FALLBACK (skills matched by MEANING)
# ============================================================
# The word search in missing_skills.py only finds exact words. When it
# says a skill is missing, SBERT gets a second chance: if some line of
# the resume means the same thing, the skill is counted as matched.
#
# Only CONCEPT skills are checked this way (see SEMANTIC_SKILL_QUERIES).
# Tool names such as docker, flask or django are NOT checked by meaning,
# because "Django" and "Flask" look similar to SBERT but are different
# skills.
#
# TUNING: every check is written to the log with its best score and the
# resume line. Run a few real resumes, read the log, and change
# SEMANTIC_SKILL_THRESHOLD (higher = stricter, fewer false matches).

SEMANTIC_SKILL_THRESHOLD = 0.55

SEMANTIC_SKILL_QUERIES = {
    "machine learning": "built and trained machine learning models for prediction and classification",
    "deep learning": "built deep learning neural network models",
    "nlp": "natural language processing projects such as text classification and sentiment analysis",
    "computer vision": "computer vision projects such as image classification and object detection",
    "data science": "data science projects involving data analysis and predictive modeling",
    "data analysis": "analyzed datasets to find insights and trends",
    "data visualization": "created charts and dashboards to visualize data",
    "statistics": "applied statistical analysis and hypothesis testing",
    "generative ai": "built applications using generative AI and large language models",
    "llm": "worked with large language models and prompt engineering",
    "artificial intelligence": "built artificial intelligence and machine learning solutions",
    "feature engineering": "performed feature engineering and data preprocessing for models",
    "web scraping": "scraped and collected data from websites",
    "system design": "designed scalable system architecture",
    "microservices": "built microservices based backend architecture",
    "unit testing": "wrote unit tests and automated tests",
    "object oriented programming": "applied object oriented programming concepts such as classes and inheritance",
    "data structures": "solved problems using data structures and algorithms",
    "algorithms": "solved problems using data structures and algorithms",
    "big data": "processed large scale datasets using big data tools",
    "mlops": "deployed and monitored machine learning models in production",
    "agile": "worked in agile teams using sprints and scrum",
    "rest api": "designed and built REST APIs for web applications",
    "api": "built and consumed APIs for web applications",
}

# Embeddings of the queries above, computed once and reused.
_skill_query_vectors = {}


def split_resume_lines(text, min_words=3, max_lines=150):
    """Cut the resume into short lines/sentences for SBERT."""
    lines = []

    for part in re.split(r"[\r\n]+|(?<=[.!?])\s+", text or ""):
        part = part.strip(" \t-–•●▪■◦○|")

        if len(part.split()) >= min_words:
            lines.append(part[:400])

    return lines[:max_lines]


def find_skills_by_meaning(missing_skills, resume_text):
    """
    Returns the skills (from missing_skills) whose meaning is found in
    some line of the resume.
    """
    candidates = [
        skill for skill in missing_skills
        if skill in SEMANTIC_SKILL_QUERIES
    ]

    if not candidates:
        return []

    lines = split_resume_lines(resume_text)

    if not lines:
        return []

    line_vectors = np.asarray(
        sbert_model.encode(
            lines,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
    )

    new_skills = [
        skill for skill in candidates
        if skill not in _skill_query_vectors
    ]

    if new_skills:
        new_vectors = np.asarray(
            sbert_model.encode(
                [SEMANTIC_SKILL_QUERIES[skill] for skill in new_skills],
                normalize_embeddings=True,
                show_progress_bar=False,
            )
        )

        for skill, vector in zip(new_skills, new_vectors):
            _skill_query_vectors[skill] = vector

    found = []

    for skill in candidates:
        # Vectors are normalised, so the dot product is the cosine.
        similarities = line_vectors @ _skill_query_vectors[skill]
        best_index = int(np.argmax(similarities))
        best_score = float(similarities[best_index])

        logger.info(
            "[semantic-skill] %s best=%.2f line=%r",
            skill,
            best_score,
            lines[best_index][:80],
        )

        if best_score >= SEMANTIC_SKILL_THRESHOLD:
            found.append(skill)

    return found


# ============================================================
# ANALYSIS CONTEXT (used by the mock interview)
# ============================================================
# The resume text and JD are kept in server memory for a short time, so
# the mock interview page can use them. The browser only stores a random
# run id. Uploaded files themselves are deleted right after reading.
#
# NOTE: this cache lives inside ONE Python process. If you deploy with
# several Gunicorn workers, replace it with Redis or a database.

ANALYSIS_CACHE = {}
ANALYSIS_CACHE_TTL_SECONDS = 2 * 60 * 60
ANALYSIS_CACHE_MAX_RUNS = 50


def purge_analysis_cache():
    now = time.time()

    expired = [
        run_id for run_id, data in ANALYSIS_CACHE.items()
        if now - data["created"] > ANALYSIS_CACHE_TTL_SECONDS
    ]

    for run_id in expired:
        ANALYSIS_CACHE.pop(run_id, None)

    while len(ANALYSIS_CACHE) > ANALYSIS_CACHE_MAX_RUNS:
        oldest = min(
            ANALYSIS_CACHE,
            key=lambda run_id: ANALYSIS_CACHE[run_id]["created"],
        )
        ANALYSIS_CACHE.pop(oldest, None)


def store_analysis_context(
    job_description,
    resume_texts,
    shortlisted_names=None,
    candidates=None,
):
    """Keep the current screening run available for the interview flow."""
    purge_analysis_cache()

    run_id = uuid.uuid4().hex

    ANALYSIS_CACHE[run_id] = {
        "created": time.time(),
        "job_description": job_description,
        "resumes": dict(resume_texts),
        "shortlisted_names": set(shortlisted_names or []),
        "candidates": {
            str(candidate.get("candidate_id")): dict(candidate)
            for candidate in (candidates or [])
        },
    }

    # Save screening outcomes independently from interview/answer records.
    if candidates:
        save_screening_candidates(run_id, job_description, candidates)

    session["run_id"] = run_id


def get_analysis_context():
    purge_analysis_cache()
    return ANALYSIS_CACHE.get(session.get("run_id"))


# ============================================================
# HOME
# ============================================================

@app.route("/")
def home():
    return render_template("index.html")


# ============================================================
# DASHBOARD
# ============================================================

@app.route("/dashboard")
def dashboard():
    return render_template("dashboard.html")


# ============================================================
# LOGIN
# ============================================================
# NOTE: this is still a demo login (no password check). Before the site
# is public, use Flask-Login with hashed passwords.

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        session["is_recruiter"] = True
        session.pop("candidate_interview_id", None)
        return redirect(url_for("dashboard"))

    return render_template("login.html")


# ============================================================
# REGISTER
# ============================================================

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        return redirect(url_for("login"))

    return render_template("register.html")


# ============================================================
# FRESHER / EXPERIENCED SCORING
# ============================================================
# The type of every candidate is decided from the resume itself
# (years of experience found in the Experience / Internship sections,
# or stated like "3 years of experience").
#
#   less than FRESHER_MAX_EXPERIENCE_YEARS  ->  Fresher
#   otherwise                               ->  Experienced
#
# Each type has its own weights. The three weights of a type must add
# up to 1.0. Change the numbers below to tune the match score.

FRESHER_MAX_EXPERIENCE_YEARS = 1.0

SCORING_PROFILES = {
    # Freshers are judged mostly on skills and how well the resume
    # text matches the JD. Experience (internships) counts only a little.
    "Fresher": {
        "semantic": 0.40,
        "skills": 0.50,
        "experience": 0.10,
    },

    # Experienced candidates are judged on skills, resume match and
    # how much experience they have compared with the JD requirement.
    "Experienced": {
        "semantic": 0.35,
        "skills": 0.35,
        "experience": 0.30,
    },
}

SCORE_PART_LABELS = {
    "semantic": "resume-JD match",
    "skills": "skills",
    "experience": "experience",
}


def classify_candidate(candidate_experience):
    if candidate_experience < FRESHER_MAX_EXPERIENCE_YEARS:
        return "Fresher"

    return "Experienced"


def calculate_final_score(
    candidate_type,
    semantic_score,
    skill_score,
    experience_score,
    has_skills,
):
    """
    Returns (final_score, weights_used).

    If the JD has no recognised skills (for example a non-technical JD)
    the skills part is dropped and the other weights are scaled up so
    they still add up to 100%.
    """
    weights = dict(SCORING_PROFILES[candidate_type])

    if not has_skills:
        weights.pop("skills")

    total_weight = sum(weights.values())
    weights = {name: weight / total_weight for name, weight in weights.items()}

    scores = {
        "semantic": semantic_score,
        "skills": skill_score,
        "experience": experience_score,
    }

    final_score = sum(scores[name] * weight for name, weight in weights.items())

    return round(final_score, 2), weights


def describe_scoring(candidate_type, candidate_experience, weights):
    parts = ", ".join(
        f"{SCORE_PART_LABELS[name]} {weight * 100:.0f}%"
        for name, weight in weights.items()
    )

    article = "an" if candidate_type[0] in "AEIOU" else "a"

    return (
        f"Scored as {article} {candidate_type} "
        f"({candidate_experience:g} year(s) of experience found in the resume): "
        f"{parts}."
    )


# ============================================================
# UPLOAD AND ANALYZE
# ============================================================

@app.route("/upload", methods=["POST"])
def upload():
    job_description = request.form.get("job_description", "").strip()

    if not job_description:
        flash("Please enter the Job Description.")
        return redirect(url_for("home"))

    jd_is_valid, jd_message = validate_job_description(job_description)

    if not jd_is_valid:
        flash(jd_message)
        return redirect(url_for("home"))

    resumes = request.files.getlist("resumes")

    if not resumes or not any(resume.filename for resume in resumes):
        flash("Please upload at least one resume.")
        return redirect(url_for("home"))

    # Only analyse the first MAX_RESUMES_PER_UPLOAD files.
    if len(resumes) > MAX_RESUMES_PER_UPLOAD:
        flash(
            f"Too many files. Only the first {MAX_RESUMES_PER_UPLOAD} "
            "resumes were analysed."
        )
        resumes = resumes[:MAX_RESUMES_PER_UPLOAD]

    required_experience = extract_required_experience(job_description)
    required_degrees = extract_required_degrees(job_description)
    candidates = []
    resume_texts = {}
    used_names = set()

    for index, resume in enumerate(resumes, start=1):
        if not resume or not resume.filename:
            continue

        original_filename = resume.filename
        extension = get_file_extension(original_filename)

        if not allowed_file(original_filename):
            flash(
                f"{original_filename} was rejected. "
                "Only PDF, DOC, and DOCX resumes are allowed."
            )
            continue

        safe_filename = secure_filename(original_filename)

        # File names in other scripts can become just "pdf" after
        # secure_filename(), so give them a readable name.
        if not safe_filename or "." not in safe_filename:
            safe_filename = f"resume_{index}.{extension}"

        unique_filename = str(uuid.uuid4()) + "_" + safe_filename

        filepath = os.path.join(
            app.config["UPLOAD_FOLDER"],
            unique_filename,
        )

        try:
            resume.save(filepath)
        except Exception:
            logger.exception("File save error for %s", original_filename)
            flash(f"Could not save {original_filename}.")
            continue

        # Check the real file content, not only the extension.
        if not is_real_file_type(filepath, extension):
            remove_file_quietly(filepath)
            flash(
                f"{original_filename} was rejected because "
                f"it is not a real {extension.upper()} file."
            )
            continue

        try:
            resume_text = extract_text_from_file(filepath, extension)
        except Exception:
            # The real error goes to the log, not to the user.
            logger.exception("Text extraction error for %s", original_filename)
            flash(
                f"{original_filename} could not be read. "
                "Please upload a valid, unprotected file."
            )
            continue
        finally:
            # The uploaded file is not needed after its text is read.
            remove_file_quietly(filepath)

        if not resume_text.strip():
            flash(
                f"{original_filename} was rejected because "
                "no readable text was found."
            )
            continue

        is_resume, reject_reason, resume_score = validate_resume(resume_text)

        if not is_resume:
            flash(f"{original_filename} was rejected: {reject_reason}")
            continue

        # Messages shown on the result card when a part of the
        # scoring failed and the score may therefore be inaccurate.
        scoring_warnings = []

        candidate_experience = extract_candidate_experience(resume_text)

        experience_eligible = (
            candidate_experience >= required_experience
        )

        # Mandatory degree from the JD (for example M.Tech).
        candidate_degrees = extract_candidate_degrees(resume_text)
        education_eligible, education_message = check_education(
            required_degrees,
            candidate_degrees,
        )

        # THREE STATES instead of two:
        #   met           -> degree found and accepted
        #   not met       -> a degree WAS found but it does not satisfy the JD
        #   needs review  -> NO degree could be read from the resume. This is
        #                    usually a parsing problem, so never auto-reject.
        education_equivalent_note = ""
        if (
            education_eligible
            and required_degrees
            and not (required_degrees & candidate_degrees)
        ):
            education_equivalent_note = (
                f"The JD asks for {' or '.join(sorted(required_degrees))}, "
                f"but the resume shows {', '.join(sorted(candidate_degrees))}. "
                "It was accepted as an equivalent degree - please verify."
            )

        education_unverified = (
            bool(required_degrees)
            and not education_eligible
            and not candidate_degrees
        )
        if education_unverified:
            institution = find_institution_only(resume_text)
            education_message = (
                (
                    f"Institution found ({institution}) but no degree name "
                    "could be read from the resume. "
                    if institution
                    else "No education details could be read from the resume. "
                )
                + f"The JD requires {' or '.join(sorted(required_degrees))}. "
                "Please verify the education manually."
            )

        try:
            matched_skills, missing_skills = get_missing_skills(
                resume_text,
                job_description,
            )
        except Exception:
            logger.exception("Missing skills error for %s", original_filename)
            matched_skills = []
            missing_skills = []
            scoring_warnings.append(
                "The skill check failed, so the skills score may be wrong."
            )

        # Second chance: a skill the word search called "missing" is
        # counted as matched if a resume line has the same MEANING.
        semantic_matched_skills = []

        if missing_skills:
            try:
                semantic_matched_skills = find_skills_by_meaning(
                    missing_skills,
                    resume_text,
                )
            except Exception:
                # Not fatal: the exact-word result is still used.
                logger.exception(
                    "Semantic skill check error for %s", original_filename
                )

            if semantic_matched_skills:
                matched_skills = sorted(
                    matched_skills + semantic_matched_skills
                )
                missing_skills = [
                    skill for skill in missing_skills
                    if skill not in semantic_matched_skills
                ]

        total_skills = len(matched_skills) + len(missing_skills)

        if total_skills > 0:
            skill_score = (
                len(matched_skills) / total_skills
            ) * 100
        else:
            skill_score = 0.0

        skill_score = round(skill_score, 2)

        try:
            semantic_score = calculate_sbert_similarity(
                job_description,
                resume_text,
            )
        except Exception:
            logger.exception(
                "SBERT semantic similarity error for %s", original_filename
            )
            semantic_score = 0.0
            scoring_warnings.append(
                "The resume-JD match check failed, so the final score "
                "may be too low."
            )

        if required_experience <= 0:
            experience_score = 100.0
        else:
            experience_score = min(
                (candidate_experience / required_experience) * 100,
                100.0,
            )

        experience_score = round(experience_score, 2)

        # ====================================================
        # FINAL MATCH SCORE
        # Fresher and Experienced candidates use different weights
        # (see SCORING_PROFILES).
        # ====================================================

        candidate_type = classify_candidate(candidate_experience)

        final_score, score_weights = calculate_final_score(
            candidate_type,
            semantic_score,
            skill_score,
            experience_score,
            has_skills=total_skills >= MIN_RECOGNISED_SKILLS,
        )

        try:
            suggestions = get_recommendations(missing_skills)
        except Exception:
            logger.exception("Recommendation error for %s", original_filename)
            suggestions = []

        # ====================================================
        # FINAL STATUS
        # A candidate is shortlisted only when:
        #   1. final score is strictly greater than MIN_FINAL_SCORE,
        #   2. at least MIN_REQUIRED_SKILL_MATCH percent of recognised
        #      JD skills are matched, and
        #   3. the required experience is met.
        # ====================================================

        MIN_REQUIRED_SKILL_MATCH = 50.0

        skills_reliable = total_skills >= MIN_RECOGNISED_SKILLS

        if total_skills == 0:
            # JD has no recognised skills at all (non-technical JD).
            skill_requirement_met = True
        elif skills_reliable:
            skill_requirement_met = skill_score >= MIN_REQUIRED_SKILL_MATCH
        else:
            # Too few skills recognised: 1 matched of 1 must not count
            # as a 100% skill match.
            skill_requirement_met = False
            scoring_warnings.append(
                f"Only {total_skills} skill(s) were recognised in the JD, "
                "so the skill match is not reliable. Please review "
                "this candidate manually."
            )

        if not education_eligible and not education_unverified:
            # Mandatory education is checked FIRST: a high score can
            # never make up for a missing required degree.
            status = "Not Shortlisted"
            status_reason = education_message

            suggestions.insert(
                0,
                "Education requirement not met. " + education_message,
            )

        elif final_score <= MIN_FINAL_SCORE:
            status = "Not Shortlisted"
            status_reason = (
                f"Final match score {final_score:.2f}% must be greater "
                f"than {MIN_FINAL_SCORE:.0f}% to be shortlisted."
            )

        elif total_skills > 0 and not skills_reliable:
            status = "Not Shortlisted"
            status_reason = (
                f"Only {total_skills} skill(s) were recognised in the JD, "
                "which is too few to judge the candidate. Please review "
                "manually."
            )

        elif not skill_requirement_met:
            status = "Not Shortlisted"
            status_reason = (
                f"Only {skill_score:.2f}% of the recognised JD skills "
                f"match the resume. At least "
                f"{MIN_REQUIRED_SKILL_MATCH:.0f}% skill matching is "
                "required for shortlisting."
            )

        elif experience_eligible and education_unverified:
            status = "Needs Manual Review"
            status_reason = (
                f"Final match score {final_score:.2f}%, skills and experience "
                "meet the JD, but the education could not be verified. "
                + education_message
            )

        elif experience_eligible:
            status = "Shortlisted"
            status_reason = (
                f"Final match score {final_score:.2f}% exceeds "
                f"{MIN_FINAL_SCORE:.0f}%, at least "
                f"{MIN_REQUIRED_SKILL_MATCH:.0f}% of recognised skills "
                "match, and the experience"
                + (
                    " and education requirements are met."
                    if required_degrees
                    else " requirement is met."
                )
            )

        else:
            # The candidate passes the score and skill checks but has an
            # experience gap. Keep this as its own recommendation category;
            # the score calculations and shortlist thresholds are unchanged.
            status = "Recommended – Experience Gap"
            status_reason = (
                f"The candidate meets the score/skill thresholds, but the JD "
                f"requires {required_experience:g} year(s) of experience and "
                f"the resume shows {candidate_experience:g}. "
                "Recruiter review is recommended."
            )

            suggestions.insert(
                0,
                f"Experience gap: {required_experience:g} year(s) required "
                f"and {candidate_experience:g} found in the resume. "
                "The candidate meets the score/skill thresholds; review manually.",
            )

        suggestions.insert(
            0,
            describe_scoring(
                candidate_type,
                candidate_experience,
                score_weights,
            ),
        )

        # Tell the recruiter which skills were matched by meaning and not
        # by exact words, so they can verify them. This appears in the
        # suggestions list, so result.html needs no change.
        if semantic_matched_skills:
            suggestions.insert(
                1,
                "Matched by meaning (the exact word was not written in "
                "the resume): "
                + ", ".join(semantic_matched_skills)
                + ". Please verify.",
            )

        # Highlighted REMARKS (shown first, prefixed with a warning sign so
        # they stand out even in a plain list).
        highlight_remarks = []
        if status == "Needs Manual Review" and education_unverified:
            highlight_remarks.append(
                "\u26a0 EDUCATION NOT FOUND - MANUAL VERIFICATION NEEDED. "
                + education_message
            )
        if education_equivalent_note and status == "Shortlisted":
            highlight_remarks.append(
                "\u26a0 DEGREE DIFFERS FROM JD. " + education_equivalent_note
            )
        for remark in reversed(highlight_remarks):
            suggestions.insert(0, remark)

        display_name = make_unique_name(safe_filename, used_names)
        resume_texts[display_name] = resume_text

        candidate = {
            "candidate_id": f"CAND-{len(candidates) + 1:03d}",
            "name": display_name,
            "match_score": final_score,
            "matched_skills": matched_skills,
            "missing_skills": missing_skills,
            "suggestions": suggestions,
            "status": status,
            "status_reason": status_reason,
            "skill_score": skill_score,
            "semantic_score": semantic_score,
            "experience_score": experience_score,
            "candidate_experience": candidate_experience,
            "experience_eligible": experience_eligible,
            "candidate_type": candidate_type,
            "score_weights": score_weights,
            "warnings": scoring_warnings,
            "semantic_matched_skills": semantic_matched_skills,
            "required_degrees": sorted(required_degrees),
            "candidate_degrees": sorted(candidate_degrees),
            "education_eligible": education_eligible,
            "education_message": education_message,
            "education_unverified": education_unverified,
            "education_equivalent_note": education_equivalent_note,
            "highlight_remarks": highlight_remarks,
        }

        candidates.append(candidate)

    if not candidates:
        flash(
            "No valid resumes were uploaded. "
            "Please upload actual resume files in PDF, DOC, or DOCX format."
        )
        return redirect(url_for("home"))

    shortlisted_names = [
        candidate["name"]
        for candidate in candidates
        if candidate["status"] == "Shortlisted"
    ]
    store_analysis_context(
        job_description,
        resume_texts,
        shortlisted_names,
        candidates,
    )

    # ========================================================
    # RANK CANDIDATES
    # ========================================================

    status_priority = {
        "Shortlisted": 2,
        "Recommended – Experience Gap": 1,
        "Not Shortlisted": 0,
    }

    candidates.sort(
        key=lambda candidate: (
            status_priority.get(candidate["status"], 0),
            candidate["match_score"],
        ),
        reverse=True,
    )

    # The template variable keeps its old name (min_skill_match), so
    # result.html does not need to change.
    return render_template(
        "result.html",
        candidates=candidates,
        job_description=job_description,
        required_experience=required_experience,
        min_skill_match=MIN_FINAL_SCORE,
    )



# ============================================================
# MANUAL KEEP / REJECT (recruiter override)
# ============================================================

@app.route("/manual-decision", methods=["POST"])
def manual_decision():
    context = get_analysis_context()
    data = request.get_json(silent=True) or {}
    candidate_id = str(data.get("candidate_id", "")).strip()
    decision = data.get("decision")

    if not context or not candidate_id:
        return jsonify(
            success=False,
            error="This analysis has expired. Please upload the resumes again.",
        ), 400

    candidate = context.get("candidates", {}).get(candidate_id)
    if not candidate:
        return jsonify(success=False, error="Candidate not found in this analysis."), 404

    if decision == "keep":
        stored_decision = "shortlist"
        context["shortlisted_names"].add(candidate["name"])
        new_status = "Shortlisted"
    elif decision == "reject":
        stored_decision = "reject"
        context["shortlisted_names"].discard(candidate["name"])
        new_status = "Not Shortlisted"
    else:
        return jsonify(success=False, error="Invalid decision."), 400

    try:
        saved = update_screening_decision(
            session.get("run_id"), candidate_id, stored_decision
        )
        if not saved:
            return jsonify(
                success=False,
                error="The candidate record was not found in MongoDB. Please run screening again.",
            ), 404
    except Exception:
        logger.exception("Could not save recruiter screening decision to MongoDB.")
        return jsonify(
            success=False,
            error="Could not save the decision to MongoDB. Please try again.",
        ), 500

    candidate["status"] = new_status
    candidate["status_reason"] = "Manually updated by recruiter."
    return jsonify(success=True, status=new_status, decision=stored_decision)


# ============================================================
# MOCK INTERVIEW (MongoDB + Ollama)
# ============================================================

INTERVIEW_TIME_LIMIT_SECONDS = 15 * 60


def _normalize_question(result):
    """Accept either a plain question string or a dictionary."""
    if isinstance(result, dict):
        result = result.get("question", "")

    question = str(result or "").strip()

    if not question:
        raise RuntimeError("The AI returned an empty interview question.")

    return question


def get_interview_or_404(interview_id):
    """Fetch an interview document from MongoDB."""
    try:
        return get_interview(interview_id)
    except Exception:
        logger.exception("Could not retrieve interview from MongoDB.")
        return None



def _generate_next_question(
    interview,
    previous_questions,
    last_question="",
    candidate_answer="",
    evaluation=None
):
    """Generate the next adaptive interview question."""

    result = generate_adaptive_question(
        interview["job_description"],
        interview.get("resume_text", ""),
        previous_questions=previous_questions,
        last_question=last_question,
        candidate_answer=candidate_answer,
        evaluation=evaluation,
    )

    return _normalize_question(result)



def _get_interview_remaining_seconds(interview):
    """Return remaining time using the persistent MongoDB start time."""
    started_at = interview.get("started_at")

    if started_at is None:
        created_at = interview.get("created_at")
        try:
            if isinstance(created_at, datetime):
                created_datetime = created_at
            else:
                created_datetime = datetime.fromisoformat(str(created_at))
            if created_datetime.tzinfo is None:
                created_datetime = created_datetime.replace(tzinfo=timezone.utc)
            started_at = created_datetime.timestamp()
        except (TypeError, ValueError):
            started_at = time.time()

        update_interview(
            interview["id"],
            {"started_at": float(started_at)},
            only_if_started_at_missing=True,
        )

    elapsed = time.time() - float(started_at)
    return max(0, int(INTERVIEW_TIME_LIMIT_SECONDS - elapsed))


def _complete_interview(interview_id):
    """Mark an interview complete without changing saved answers."""
    complete_interview(interview_id)


def _expire_interview_if_needed(interview):
    """Enforce the 15-minute limit on the server."""
    if interview["status"] != "in_progress":
        return True

    if _get_interview_remaining_seconds(interview) <= 0:
        _complete_interview(interview["id"])
        return True

    return False


# ============================================================
# RECRUITER ACCESS + EVALUATION HELPERS
# ============================================================

def recruiter_required(view):
    """Allow only a logged-in recruiter (never a candidate's browser)."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("is_recruiter") or session.get(
            "candidate_interview_id"
        ):
            flash("Interview results are available to recruiters only.")
            return redirect(url_for("login"))

        return view(*args, **kwargs)

    return wrapped


def _loads_list(value):
    if isinstance(value, list):
        return value
    try:
        data = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _set_evaluation_status(row_id, status):
    update_answer(row_id, {"evaluation_status": status})


def _evaluate_and_store(interview, row_id, question, answer):
    """Evaluate one saved answer and store the result in MongoDB."""
    try:
        evaluation = evaluate_answer(
            interview["job_description"],
            interview.get("resume_text", ""),
            question,
            answer,
        )

        if not isinstance(evaluation, dict):
            raise ValueError("Invalid AI evaluation.")

        fields = {
            "score": float(evaluation["overall_score"]),
            "feedback": str(evaluation.get("feedback", "")),
            "technical_correctness": float(evaluation["technical_correctness"]),
            "relevance": float(evaluation["relevance"]),
            "completeness": float(evaluation["completeness"]),
            "clarity": float(evaluation["clarity"]),
            "accuracy": float(evaluation["accuracy"]),
            "verdict": str(evaluation.get("verdict", "")),
            "reference_answer": str(evaluation.get("reference_answer", "")),
            "covered_concepts": evaluation.get("points_covered", []),
            "missing_concepts": evaluation.get("points_missed", []),
            "evaluation_status": "done",
        }

        if not isinstance(fields["covered_concepts"], list):
            fields["covered_concepts"] = []

        if not isinstance(fields["missing_concepts"], list):
            fields["missing_concepts"] = []

        update_answer(row_id, fields)

        # Return the evaluation so the next question can adapt to it.
        # (A dict is truthy, so the re-evaluate route still counts it.)
        return evaluation

    except Exception:
        logger.exception("Could not evaluate interview answer.")
        _set_evaluation_status(row_id, "failed")
        return None


# ============================================================
# INTERVIEW START PAGE
# ============================================================

@app.route("/mock-interview/<candidate_name>")
def mock_interview(candidate_name):
    context = get_analysis_context()

    if not context or candidate_name not in context["resumes"]:
        flash("This analysis has expired. Please upload the resumes again.")
        return redirect(url_for("home"))

    if candidate_name not in context.get("shortlisted_names", set()):
        flash("Only shortlisted candidates can start an interview.")
        return redirect(url_for("home"))

    return render_template(
        "interview_start.html",
        candidate_name=candidate_name,
    )


# ============================================================
# CREATE INTERVIEW
# ============================================================

@app.route("/start-interview/<candidate_name>", methods=["POST"])
def start_interview(candidate_name):
    """Create an interview and generate its first question."""
    context = get_analysis_context()

    if not context or candidate_name not in context["resumes"]:
        flash("This analysis has expired. Please upload the resumes again.")
        return redirect(url_for("home"))

    if candidate_name not in context.get("shortlisted_names", set()):
        flash("Only shortlisted candidates can start an interview.")
        return redirect(url_for("home"))

    job_description = context["job_description"]
    resume_text = context["resumes"][candidate_name]

    try:
        first_question = _normalize_question(
            generate_question(
                job_description,
                resume_text,
                previous_questions=[],
            )
        )
    except Exception:
        logger.exception("Could not generate the first interview question.")
        flash(
            "Could not generate the first interview question. "
            "Please check that Ollama is running and your configured "
            "model is installed."
        )
        return redirect(
            url_for("mock_interview", candidate_name=candidate_name)
        )

    try:
        interview_id = create_interview(
            candidate_name,
            job_description,
            resume_text,
            time.time(),
        )
        create_answer(interview_id, 1, first_question)

    except Exception:
        logger.exception("Could not create the interview in MongoDB.")
        flash("The interview could not be saved. Please try again.")
        return redirect(
            url_for("mock_interview", candidate_name=candidate_name)
        )

    # This browser is now taking an interview, so recruiter-only pages are
    # locked until the recruiter logs in again.
    session["candidate_interview_id"] = interview_id

    return redirect(
        url_for("interview_question", interview_id=interview_id)
    )


def _ensure_pending_question(interview):
    """If no question is pending, create the next one (AI, else fallback)."""
    rows = get_questions(interview["id"])
    texts = [r["question"] for r in rows]
    next_number = max((r["question_number"] for r in rows), default=0) + 1

    try:
        question = _generate_next_question(interview, texts)
    except Exception:
        logger.exception("AI question failed, using fallback question.")
        unused = [q for q in FALLBACK_QUESTIONS if q not in texts]
        question = (unused or FALLBACK_QUESTIONS)[0]

    create_answer(interview["id"], next_number, question)
    return get_pending_answer(interview["id"])


# ============================================================
# DISPLAY CURRENT QUESTION
# ============================================================

@app.route("/interview/<int:interview_id>")
def interview_question(interview_id):
    """Display the next unanswered interview question."""
    interview = get_interview_or_404(interview_id)

    if not interview:
        flash("Interview not found.")
        return redirect(url_for("home"))

    if _expire_interview_if_needed(interview):
        return redirect(
            url_for("interview_report", interview_id=interview_id)
        )

    remaining_seconds = _get_interview_remaining_seconds(interview)

    try:
        current = get_pending_answer(interview_id)
        answered_count = count_answered(interview_id)
    except Exception:
        logger.exception("Could not load the current interview question.")
        flash("Could not load the interview question. Please try again.")
        return redirect(url_for("home"))

    if not current:
        try:
            current = _ensure_pending_question(interview)
        except Exception:
            logger.exception("Could not create a replacement question.")
            current = None

    if not current:
        flash(
            "No unanswered question is available. "
            "Please try starting the interview again."
        )
        return redirect(url_for("home"))

    return render_template(
        "mock_interview.html",
        candidate_name=interview["candidate_name"],
        interview_id=interview_id,
        question=current["question"],
        question_number=current["question_number"],
        total_questions=None,
        answered_count=answered_count,
        remaining_seconds=remaining_seconds,
    )
# ============================================================
# AI INTERVIEWER AVATAR VIDEO ROUTE
# ============================================================

@app.route("/interview/<int:interview_id>/avatar")
def interview_avatar(interview_id):

    # Allow only the candidate taking this interview.
    if session.get("candidate_interview_id") != interview_id:
        return jsonify({"status": "forbidden"}), 403

    current = get_pending_answer(interview_id)

    if not current:
        return jsonify({"status": "none"}), 404

    question_number = current["question_number"]

    filename = f"q_{interview_id}_{question_number}.mp4"
    output_path = os.path.join(AVATAR_FOLDER, filename)

    if os.path.isfile(output_path):
        return jsonify({
            "status": "ready",
            "video_url": url_for(
                "static",
                filename=f"videos/{filename}"
            )
        })

    key = (interview_id, question_number)

    with AVATAR_LOCK:
        state = AVATAR_JOBS.get(key)

        if state is None:
            AVATAR_JOBS[key] = "pending"

            threading.Thread(
                target=_avatar_worker,
                args=(key, current["question"], output_path),
                daemon=True
            ).start()

            state = "pending"

    return jsonify({"status": state})
# ============================================================
# 3D TALKING AVATAR AUDIO GENERATION
# ============================================================

AVATAR_AUDIO_FOLDER = os.path.join(
    app.static_folder, "avatar", "generated"
)
os.makedirs(AVATAR_AUDIO_FOLDER, exist_ok=True)

AVATAR_AUDIO_LOCK = threading.Lock()


@app.route("/generate_interviewer_audio", methods=["POST"])
def generate_interviewer_audio():
    data = request.get_json(silent=True) or {}
    text = str(data.get("text", "")).strip()

    if not text:
        return jsonify({"error": "No text provided"}), 400

    if len(text) > 4000:
        return jsonify({"error": "Text is too long"}), 400

    audio_path = os.path.join(
        AVATAR_AUDIO_FOLDER, f"{uuid.uuid4().hex}.wav"
    )

    try:
        with AVATAR_AUDIO_LOCK:
            engine = pyttsx3.init()

            voices = engine.getProperty("voices")
            zira = next(
                (
                    voice for voice in voices
                    if "ZIRA" in (voice.id + voice.name).upper()
                ),
                None,
            )

            if zira is None:
                engine.stop()
                return jsonify({
                    "error": "Microsoft Zira voice is not available"
                }), 500

            engine.setProperty("voice", zira.id)
            engine.setProperty("rate", 170)
            engine.setProperty("volume", 1.0)

            engine.save_to_file(text, audio_path)
            engine.runAndWait()
            engine.stop()

        if not os.path.isfile(audio_path) or os.path.getsize(audio_path) == 0:
            raise RuntimeError("Audio file was not generated")

        return send_file(audio_path, mimetype="audio/wav")

    except Exception:
        logger.exception("Interviewer audio generation failed")

        if os.path.exists(audio_path):
            os.remove(audio_path)

        return jsonify({
            "error": "Could not generate interviewer audio"
        }), 500

# ============================================================
# SUBMIT VOICE-TRANSCRIBED ANSWER AND EVALUATE
# ============================================================

@app.route("/submit-answer", methods=["POST"])
def submit_answer():
    """Save, evaluate, or skip an interview answer."""

    interview_id = request.form.get("interview_id", type=int)
    answer = request.form.get("answer", "").strip()
    answer_status = request.form.get(
        "answer_status", "answered"
    ).strip().lower()

    if not interview_id:
        flash("Invalid interview.")
        return redirect(url_for("home"))

    if answer_status not in ("answered", "skipped"):
        flash("Invalid answer status.")
        return redirect(url_for("home"))

    interview = get_interview_or_404(interview_id)

    if not interview:
        flash("Interview not found.")
        return redirect(url_for("home"))

    if _expire_interview_if_needed(interview):
        return redirect(
            url_for("interview_report", interview_id=interview_id)
        )

    if answer_status == "answered" and not answer:
        flash("Please provide an answer or skip the question.")
        return redirect(
            url_for("interview_question", interview_id=interview_id)
        )

    try:
        current = get_pending_answer(interview_id)
        previous_questions = get_questions(interview_id)
    except Exception:
        logger.exception("Could not retrieve interview answers.")
        flash("Could not load your interview question. Please try again.")
        return redirect(
            url_for("interview_question", interview_id=interview_id)
        )

    if not current:
        logger.warning("submit_answer: no pending question for interview %s", interview_id)
        return redirect(
            url_for("interview_question", interview_id=interview_id)
        )

    question_number = current["question_number"]

    submitted_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    answered = answer_status == "answered"

    # STEP 1: save the candidate's answer exactly as submitted, BEFORE any
    # AI evaluation, so it is never lost if Ollama fails.
    try:
        saved = save_answer_if_pending(
            current["id"],
            {
                "answer": answer if answered else "",
                "answer_status": answer_status,
                "submitted_at": submitted_at,
                "evaluation_status": "pending" if answered else "skipped",
                "feedback": "" if answered else "Question skipped by candidate.",
            },
        )
        if not saved:
            logger.warning("submit_answer: answer %s not saved as pending", current["id"])
            return redirect(
                url_for("interview_question", interview_id=interview_id)
            )
    except Exception:
        logger.exception("Could not save interview answer to MongoDB.")
        flash("Could not save your response. Please try again.")
        return redirect(
            url_for("interview_question", interview_id=interview_id)
        )

    # STEP 2: evaluate separately. Nothing is shown to the candidate; if it
    # fails, the recruiter can re-run it from the results page. The
    # evaluation is kept so the next question can adapt to the answer.
    evaluation = None

    if answered:
        evaluation = _evaluate_and_store(
            interview,
            current["id"],
            current["question"],
            answer
        )

    # If evaluation used the remaining interview time, finish without
    # creating another question.
    interview = get_interview_or_404(interview_id)
    if _expire_interview_if_needed(interview):
        return redirect(
            url_for("interview_report", interview_id=interview_id)
        )

    previous_question_texts = [
        row["question"] for row in previous_questions
    ]

    try:
        next_question = _generate_next_question(
            interview,
            previous_question_texts,
            last_question=current["question"],
            candidate_answer=answer if answered else "",
            evaluation=evaluation,
        )

        # Question generation can take time. Check the deadline again before
        # saving a new question, so no question is added after timeout.
        interview = get_interview_or_404(interview_id)
        if _expire_interview_if_needed(interview):
            return redirect(
                url_for("interview_report", interview_id=interview_id)
            )

        create_answer(
            interview_id,
            question_number + 1,
            next_question,
        )
        logger.info("Created question %s for interview %s", question_number + 1, interview_id)

    except Exception:
        logger.exception("Could not generate next question.")
        flash(
            "Your response was saved, but the next question "
            "could not be generated. Please check Ollama."
        )

    return redirect(
        url_for("interview_question", interview_id=interview_id)
    )


# ============================================================
# INTERVIEW COMPLETION PAGE (CANDIDATE) - NO RESULTS SHOWN
# ============================================================

@app.route("/interview-report/<int:interview_id>")
def interview_report(interview_id):
    """Thank-you page. Candidates never see scores or evaluations."""
    interview = get_interview_or_404(interview_id)

    if not interview:
        flash("Interview not found.")
        return redirect(url_for("home"))

    # Still running: go back to the interview instead of ending it early.
    if not _expire_interview_if_needed(interview):
        return redirect(
            url_for("interview_question", interview_id=interview_id)
        )

    return render_template(
        "interview_complete.html",
        candidate_name=interview["candidate_name"],
    )


# ============================================================
# RECRUITER-ONLY RESULTS
# ============================================================

@app.route("/recruiter/interviews")
@recruiter_required
def recruiter_interviews():
    """List every interview with its average answer accuracy."""
    try:
        rows = get_recruiter_interviews()
    except Exception:
        logger.exception("Could not load recruiter interview list.")
        flash("Could not load interview records.")
        rows = []

    return render_template("recruiter_interviews.html", interviews=rows)


@app.route("/recruiter/interview/<int:interview_id>")
@recruiter_required
def recruiter_interview_detail(interview_id):
    """Full report: answers, reference answers, accuracy and feedback."""
    interview = get_interview_or_404(interview_id)

    if not interview:
        flash("Interview not found.")
        return redirect(url_for("recruiter_interviews"))

    try:
        rows = get_interview_answers(
            interview_id, statuses=("answered", "skipped")
        )
    except Exception:
        logger.exception("Could not load recruiter interview answers.")
        flash("Could not load interview answers.")
        rows = []

    questions = []

    for row in rows:
        item = dict(row)
        item["covered"] = _loads_list(row["covered_concepts"])
        item["missing"] = _loads_list(row["missing_concepts"])
        questions.append(item)

    scored = [
        q["accuracy"] for q in questions
        if q["answer_status"] == "answered" and q["accuracy"] is not None
    ]

    overall_accuracy = round(sum(scored) / len(scored)) if scored else None
    failed_count = sum(
        1 for q in questions
        if q["answer_status"] == "answered"
        and q["evaluation_status"] == "failed"
    )

    return render_template(
        "recruiter_interview_detail.html",
        interview=interview,
        questions=questions,
        overall_accuracy=overall_accuracy,
        failed_count=failed_count,
    )


@app.route(
    "/recruiter/interview/<int:interview_id>/re-evaluate",
    methods=["POST"],
)
@recruiter_required
def recruiter_re_evaluate(interview_id):
    """Re-run the AI evaluation for answers whose evaluation failed."""
    interview = get_interview_or_404(interview_id)

    if not interview:
        flash("Interview not found.")
        return redirect(url_for("recruiter_interviews"))

    try:
        rows = get_failed_answers(interview_id)
    except Exception:
        logger.exception("Could not load failed evaluations.")
        flash("Could not load answers for re-evaluation.")
        rows = []

    done = sum(
        1 for row in rows
        if _evaluate_and_store(
            interview, row["id"], row["question"], row["answer"]
        )
    )

    flash(f"Re-evaluated {done} of {len(rows)} answer(s).")
    return redirect(
        url_for("recruiter_interview_detail", interview_id=interview_id)
    )


# ============================================================
# RUN FLASK
# ============================================================

if __name__ == "__main__":
    app.run(debug=True)