"""MongoDB storage helpers for the AI resume screening and mock-interview application."""

import os
from datetime import datetime, timezone

from pymongo import MongoClient, ASCENDING, ReturnDocument
from pymongo.errors import ConnectionFailure, DuplicateKeyError

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017/")
DATABASE_NAME = os.getenv("MONGO_DATABASE", "ai_resume_screening")

client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
db = client[DATABASE_NAME]
interviews = db["interviews"]
interview_answers = db["interview_answers"]
counters = db["counters"]
screening_candidates = db["screening_candidates"]


def initialize_database():
    """Verify MongoDB connectivity and create required indexes."""
    try:
        client.admin.command("ping")
        interviews.create_index([("id", ASCENDING)], unique=True)
        interviews.create_index([("status", ASCENDING)])
        interviews.create_index([("created_at", ASCENDING)])
        interview_answers.create_index([("id", ASCENDING)], unique=True)
        interview_answers.create_index(
            [("interview_id", ASCENDING), ("question_number", ASCENDING)],
            unique=True,
        )
        interview_answers.create_index([("answer_status", ASCENDING)])
        interview_answers.create_index([("evaluation_status", ASCENDING)])

        # One screening result per candidate in a screening run.
        screening_candidates.create_index(
            [("run_id", ASCENDING), ("candidate_id", ASCENDING)], unique=True
        )
        screening_candidates.create_index([("status", ASCENDING)])
        screening_candidates.create_index([("created_at", ASCENDING)])
        print(f"Connected to MongoDB database: {DATABASE_NAME}")
    except ConnectionFailure:
        print("Could not connect to MongoDB. Is MongoDB Server running?")
        raise


def save_screening_candidates(run_id, job_description, candidates):
    """Persist the screening summary for every candidate in one run."""
    now = datetime.now(timezone.utc)
    for candidate in candidates:
        document = {
            "run_id": str(run_id),
            "candidate_id": str(candidate.get("candidate_id", "")),
            "name": str(candidate.get("name", "")),
            "job_description": job_description,
            "status": str(candidate.get("status", "Not Shortlisted")),
            "initial_status": str(candidate.get("status", "Not Shortlisted")),
            "manual_decision": None,
            "status_reason": str(candidate.get("status_reason", "")),
            "match_score": float(candidate.get("match_score", 0) or 0),
            "matched_skills": list(candidate.get("matched_skills", [])),
            "missing_skills": list(candidate.get("missing_skills", [])),
            "candidate_experience": candidate.get("candidate_experience"),
            "candidate_type": candidate.get("candidate_type", ""),
            "created_at": now,
            "updated_at": now,
        }
        screening_candidates.update_one(
            {"run_id": str(run_id), "candidate_id": document["candidate_id"]},
            {"$set": document},
            upsert=True,
        )


def update_screening_decision(run_id, candidate_id, decision):
    """Save a recruiter shortlist/reject decision permanently."""
    if decision not in ("shortlist", "reject"):
        return False
    new_status = "Shortlisted" if decision == "shortlist" else "Not Shortlisted"
    result = screening_candidates.update_one(
        {"run_id": str(run_id), "candidate_id": str(candidate_id)},
        {"$set": {
            "status": new_status,
            "manual_decision": decision,
            "decision_source": "recruiter",
            "updated_at": datetime.now(timezone.utc),
        }},
    )
    return result.matched_count == 1


def get_screening_candidates(run_id):
    """Return saved screening candidates for a run."""
    return list(screening_candidates.find(
        {"run_id": str(run_id)}, {"_id": 0}
    ).sort("candidate_id", ASCENDING))


def _next_id(counter_name):
    # Start after any documents that may already exist in the collection.
    if counters.find_one({"_id": counter_name}) is None:
        source = interviews if counter_name == "interview_id" else interview_answers
        highest = source.find_one(sort=[("id", -1)])
        initial_value = int(highest.get("id", 0)) if highest else 0
        try:
            counters.insert_one({"_id": counter_name, "value": initial_value})
        except DuplicateKeyError:
            pass

    result = counters.find_one_and_update(
        {"_id": counter_name},
        {"$inc": {"value": 1}},
        return_document=ReturnDocument.AFTER,
    )
    return int(result["value"])


def create_interview(candidate_name, job_description, resume_text, started_at):
    interview_id = _next_id("interview_id")
    document = {
        "id": interview_id,
        "candidate_name": candidate_name,
        "job_description": job_description,
        "resume_text": resume_text,
        "status": "in_progress",
        "created_at": datetime.now(timezone.utc),
        "started_at": float(started_at),
    }
    interviews.insert_one(document)
    return interview_id


def create_answer(interview_id, question_number, question):
    answer_id = _next_id("answer_id")
    document = {
        "id": answer_id,
        "interview_id": int(interview_id),
        "question_number": int(question_number),
        "question": question,
        "answer": "",
        "score": None,
        "feedback": "",
        "strengths": "",
        "improvements": "",
        "technical_correctness": None,
        "relevance": None,
        "completeness": None,
        "clarity": None,
        "answer_status": "pending",
        "reference_answer": "",
        "accuracy": None,
        "verdict": "",
        "covered_concepts": [],
        "missing_concepts": [],
        "evaluation_status": "pending",
        "submitted_at": None,
    }
    interview_answers.insert_one(document)
    return answer_id


def get_interview(interview_id):
    return interviews.find_one({"id": int(interview_id)}, {"_id": 0})


def update_interview(interview_id, fields, expected_status=None,
                     only_if_started_at_missing=False):
    query = {"id": int(interview_id)}
    if expected_status is not None:
        query["status"] = expected_status
    if only_if_started_at_missing:
        query["started_at"] = None
    result = interviews.update_one(query, {"$set": fields})
    return result.modified_count > 0 or result.matched_count > 0


def complete_interview(interview_id):
    return update_interview(
        interview_id, {"status": "completed"}, expected_status="in_progress"
    )


def get_pending_answer(interview_id):
    return interview_answers.find_one(
        {"interview_id": int(interview_id), "answer_status": "pending"},
        {"_id": 0},
        sort=[("question_number", ASCENDING)],
    )


def count_answered(interview_id):
    return interview_answers.count_documents(
        {"interview_id": int(interview_id), "answer_status": "answered"}
    )


def get_questions(interview_id):
    return list(
        interview_answers.find(
            {"interview_id": int(interview_id)},
            {"_id": 0, "question": 1, "question_number": 1},
        ).sort("question_number", ASCENDING)
    )


def save_answer_if_pending(answer_id, fields):
    result = interview_answers.update_one(
        {"id": int(answer_id), "answer_status": "pending"},
        {"$set": fields},
    )
    return result.modified_count == 1


def update_answer(answer_id, fields):
    result = interview_answers.update_one(
        {"id": int(answer_id)}, {"$set": fields}
    )
    return result.matched_count == 1


def get_recruiter_interviews():
    result = []
    for interview in interviews.find({}, {"_id": 0}).sort("id", -1):
        answers = list(interview_answers.find(
            {"interview_id": interview["id"]},
            {"_id": 0, "answer_status": 1, "accuracy": 1},
        ))
        answered = sum(1 for a in answers if a.get("answer_status") == "answered")
        skipped = sum(1 for a in answers if a.get("answer_status") == "skipped")
        scores = [
            a.get("accuracy") for a in answers
            if a.get("answer_status") == "answered"
            and a.get("accuracy") is not None
        ]
        result.append({
            "id": interview["id"],
            "candidate_name": interview.get("candidate_name", ""),
            "status": interview.get("status", ""),
            "created_at": interview.get("created_at"),
            "answered": answered,
            "skipped": skipped,
            "average_accuracy": (sum(scores) / len(scores)) if scores else None,
        })
    return result


def get_interview_answers(interview_id, statuses=None):
    query = {"interview_id": int(interview_id)}
    if statuses:
        query["answer_status"] = {"$in": list(statuses)}
    return list(
        interview_answers.find(query, {"_id": 0}).sort("question_number", ASCENDING)
    )


def get_failed_answers(interview_id):
    return list(
        interview_answers.find(
            {
                "interview_id": int(interview_id),
                "answer_status": "answered",
                "evaluation_status": "failed",
            },
            {"_id": 0, "id": 1, "question": 1, "answer": 1},
        ).sort("question_number", ASCENDING)
    )


# Compatibility helper for any other module that only needs the database.
def get_connection():
    return db
