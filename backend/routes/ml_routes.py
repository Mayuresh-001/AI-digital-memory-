from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Optional
from datetime import datetime, timezone
from ..ml_engine import ml_engine, FEATURE_NAMES
from ..database import get_db
from ..auth import get_current_student

router = APIRouter(prefix="/api/ml", tags=["Machine Learning Engine"])

DIFFICULTY_LABELS = {
    1: "Beginner",
    2: "Easy",
    3: "Medium",
    4: "Hard",
    5: "Advanced",
}


def _parse_dt_safe(raw) -> Optional[datetime]:
    if not raw:
        return None
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=None) if raw.tzinfo else raw
    s = str(raw).strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1]
        if len(s) == 10:
            return datetime.strptime(s, "%Y-%m-%d")
        return datetime.fromisoformat(s.replace(" ", "T")).replace(tzinfo=None)
    except Exception:
        try:
            return datetime.strptime(s[:10], "%Y-%m-%d")
        except Exception:
            return None


def _compute_adaptive_difficulty(
    base_difficulty: Optional[str],
    latest_score: Optional[float],
    mistakes_count: int,
) -> dict:
    base_map = {
        "beginner": 1.0,
        "easy": 2.0,
        "medium": 3.0,
        "hard": 4.0,
        "advanced": 5.0,
    }
    base_key = (base_difficulty or "Medium").strip().lower()
    score_val = base_map.get(base_key, 3.0)

    if latest_score is not None:
        if latest_score < 45:
            score_val += 1.5
        elif latest_score < 65:
            score_val += 0.8
        elif latest_score < 80:
            score_val += 0.2
        elif latest_score >= 92:
            score_val -= 1.2
        elif latest_score >= 82:
            score_val -= 0.6

    if mistakes_count >= 6:
        score_val += 1.2
    elif mistakes_count >= 3:
        score_val += 0.7
    elif mistakes_count >= 1:
        score_val += 0.2
    elif latest_score is not None and latest_score >= 85:
        score_val -= 0.4

    level = max(1, min(5, int(round(score_val))))
    model_level = 1 if level <= 2 else (2 if level == 3 else 3)
    return {
        "level": level,
        "label": DIFFICULTY_LABELS[level],
        "base_difficulty": base_difficulty or "Medium",
        "model_level": model_level,
    }


def _build_probability_explanation(
    topic_title: str,
    current_prob: float,
    days_elapsed: Optional[float],
    latest_score: Optional[float],
    previous_score: Optional[float],
    mistakes_count: int,
    revisions_count: int,
    duration_minutes: Optional[int],
    difficulty_label: str,
    prev_prob: Optional[float],
) -> dict:
    delta_pct = None
    trend = "baseline"
    if prev_prob is not None:
        delta_pct = round((current_prob - prev_prob) * 100.0, 1)
        if delta_pct >= 2.0:
            trend = "increased"
        elif delta_pct <= -2.0:
            trend = "decreased"
        else:
            trend = "stable"

    reasons_up = []
    reasons_down = []

    if days_elapsed is not None:
        if days_elapsed >= 5:
            reasons_up.append(f"{days_elapsed:.1f} days passed since your last activity")
        elif days_elapsed <= 1.5:
            reasons_down.append("you studied or revised very recently")

    if latest_score is not None:
        if previous_score is not None:
            diff_score = latest_score - previous_score
            if diff_score >= 5:
                reasons_down.append(f"quiz score improved from {previous_score:.0f}% to {latest_score:.0f}%")
            elif diff_score <= -5:
                reasons_up.append(f"quiz score dropped from {previous_score:.0f}% to {latest_score:.0f}%")
        if latest_score < 60:
            reasons_up.append(f"low latest quiz score ({latest_score:.0f}%)")
        elif latest_score >= 80:
            reasons_down.append(f"strong quiz accuracy ({latest_score:.0f}%)")

    if mistakes_count >= 3:
        reasons_up.append(f"{mistakes_count} mistakes recorded")
    elif mistakes_count == 0 and latest_score is not None:
        reasons_down.append("zero mistakes in the latest check")

    if revisions_count >= 2:
        reasons_down.append(f"{revisions_count} completed revisions reinforcing memory")
    elif revisions_count == 1:
        reasons_down.append("1 follow-up revision logged")
    else:
        reasons_up.append("no follow-up revisions completed yet")

    if duration_minutes is not None and duration_minutes >= 45:
        reasons_down.append(f"{duration_minutes} min of logged study time")
    elif duration_minutes is not None and duration_minutes < 20:
        reasons_up.append(f"short study duration ({duration_minutes} min)")

    if difficulty_label in ("Hard", "Advanced"):
        reasons_up.append(f"{difficulty_label.lower()} topic complexity")
    elif difficulty_label in ("Beginner", "Easy"):
        reasons_down.append(f"{difficulty_label.lower()} current mastery difficulty")

    if trend == "decreased":
        lead = f"Forgetting probability for {topic_title} decreased by {abs(delta_pct):.1f}% because "
        explanation = lead + (", ".join(reasons_down[:3]) if reasons_down else "your recent activity improved retention signals") + "."
    elif trend == "increased":
        lead = f"Forgetting probability for {topic_title} increased by {delta_pct:.1f}% because "
        explanation = lead + (", ".join(reasons_up[:3]) if reasons_up else "elapsed time or recent errors raised memory decay risk") + "."
    elif trend == "stable":
        parts = (reasons_up[:1] + reasons_down[:1])
        explanation = f"Forgetting probability for {topic_title} remained stable" + (f" ({', '.join(parts)})." if parts else ".")
    else:
        if current_prob >= 0.60 and reasons_up:
            explanation = f"High forgetting risk on {topic_title} driven by {', '.join(reasons_up[:3])}."
        elif current_prob < 0.35 and reasons_down:
            explanation = f"Strong retention on {topic_title} supported by {', '.join(reasons_down[:3])}."
        else:
            combined = (reasons_up[:2] + reasons_down[:1]) or ["initial student activity logged"]
            explanation = f"AI estimate for {topic_title} reflects {', '.join(combined)}."

    return {
        "trend": trend,
        "delta_pct": delta_pct,
        "explanation": explanation,
    }

class PredictSandboxRequest(BaseModel):
    days_since_last_study: float
    latest_quiz_score: float
    mistakes_count: int
    revisions_count: int
    study_duration_minutes: int
    difficulty_level: int # 1: Easy, 2: Medium, 3: Hard

class AddSampleRequest(BaseModel):
    days_since_last_study: float
    latest_quiz_score: float
    mistakes_count: int
    revisions_count: int
    study_duration_minutes: int
    difficulty_level: int
    needs_revision: int # 0 or 1

@router.get("/status")
def get_ml_status(current_student: dict = Depends(get_current_student)):
    return {
        "status": "success",
        "is_trained": ml_engine.is_trained,
        "last_trained_at": ml_engine.last_trained_at,
        "training_sample_count": ml_engine.training_sample_count,
        "features": FEATURE_NAMES,
        "model_comparison": ml_engine.metrics,
        "feature_importance": ml_engine.feature_importance,
        "methodology": {
            "evaluation_strategy": "Held-out Stratified Test Split (25%)",
            "models": [
                {"name": "Logistic Regression", "role": "Interpretable linear baseline with L2 regularization"},
                {"name": "Random Forest Classifier", "role": "Ensemble of 100 decision trees capturing non-linear feature interactions"},
                {"name": "Gradient Boosting Classifier", "role": "Sequential tree boosting minimizing log loss (comparable to XGBoost)"}
            ]
        }
    }

@router.post("/train")
def train_models(current_student: dict = Depends(get_current_student)):
    result = ml_engine.train_models()
    return result

@router.get("/live-memory")
def get_live_memory_monitor(current_student: dict = Depends(get_current_student)):
    """
    Automatically aggregates real student activity (study sessions, quiz attempts,
    revisions, mistakes, duration, and adaptive difficulty) exclusively for the
    authenticated student's workspace and runs ML forgetting-probability inference.
    """
    sid = current_student["id"]
    wid = current_student["workspace_id"]
    now = datetime.now()

    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("""
    SELECT t.id, t.title, t.difficulty, s.name AS subject_name, s.color AS subject_color
    FROM topics t
    JOIN subjects s ON t.subject_id = s.id AND s.student_id = ? AND s.workspace_id = ?
    WHERE t.student_id = ? AND t.workspace_id = ?
    ORDER BY t.id ASC
    """, (sid, wid, sid, wid))
    topics = [dict(r) for r in cursor.fetchall()]

    cursor.execute("""
    SELECT id, topic_id, study_date, duration_minutes, difficulty, quiz_score,
           mistakes_count, revisions_count, outcome, created_at
    FROM study_sessions
    WHERE student_id = ? AND workspace_id = ?
    ORDER BY study_date DESC, id DESC
    """, (sid, wid))
    sessions = [dict(r) for r in cursor.fetchall()]

    cursor.execute("""
    SELECT id, topic_id, score, total_questions, correct_count, mistakes_count, taken_at
    FROM quiz_attempts
    WHERE student_id = ? AND workspace_id = ?
    ORDER BY id DESC
    """, (sid, wid))
    quiz_attempts = [dict(r) for r in cursor.fetchall()]

    cursor.execute("""
    SELECT id, topic_id, revision_date, outcome, created_at
    FROM revisions
    WHERE student_id = ? AND workspace_id = ?
    ORDER BY revision_date DESC, id DESC
    """, (sid, wid))
    revisions = [dict(r) for r in cursor.fetchall()]

    conn.close()

    # Group strictly per topic
    sessions_by_topic = {}
    for s in sessions:
        sessions_by_topic.setdefault(s["topic_id"], []).append(s)

    attempts_by_topic = {}
    for qa in quiz_attempts:
        attempts_by_topic.setdefault(qa["topic_id"], []).append(qa)

    revisions_by_topic = {}
    for rev in revisions:
        revisions_by_topic.setdefault(rev["topic_id"], []).append(rev)

    snapshots = []
    total_study_minutes = 0
    total_tracked_mistakes = 0
    total_completed_revisions = 0

    for t in topics:
        tid = t["id"]
        t_sessions = sessions_by_topic.get(tid, [])
        t_attempts = attempts_by_topic.get(tid, [])
        t_revisions = revisions_by_topic.get(tid, [])

        has_activity = bool(t_sessions or t_attempts or t_revisions)
        if not has_activity:
            continue

        # 1. Days Since Last Studied (from most recent real activity timestamp)
        activity_dts = []
        for s in t_sessions:
            dt = _parse_dt_safe(s.get("study_date") or s.get("created_at"))
            if dt:
                activity_dts.append(dt)
        for qa in t_attempts:
            dt = _parse_dt_safe(qa.get("taken_at"))
            if dt:
                activity_dts.append(dt)
        for rev in t_revisions:
            dt = _parse_dt_safe(rev.get("revision_date") or rev.get("created_at"))
            if dt:
                activity_dts.append(dt)

        latest_dt = max(activity_dts) if activity_dts else None
        days_since = None
        last_activity_label = None
        if latest_dt is not None:
            days_since = round(max(0.0, (now - latest_dt).total_seconds() / 86400.0), 1)
            last_activity_label = latest_dt.strftime("%Y-%m-%d")

        # 2. Latest Quiz Score (%) + previous score for trend explanation
        latest_quiz_score = None
        previous_quiz_score = None
        if t_attempts:
            latest_quiz_score = round(float(t_attempts[0]["score"]), 1)
            if len(t_attempts) > 1:
                previous_quiz_score = round(float(t_attempts[1]["score"]), 1)
        else:
            scored_sessions = [s for s in t_sessions if s.get("quiz_score") is not None]
            if scored_sessions:
                latest_quiz_score = round(float(scored_sessions[0]["quiz_score"]), 1)
                if len(scored_sessions) > 1:
                    previous_quiz_score = round(float(scored_sessions[1]["quiz_score"]), 1)

        # 3. Mistakes Count (latest quiz/session mistakes + cumulative total)
        latest_mistakes = 0
        cumulative_mistakes = sum(int(qa.get("mistakes_count") or 0) for qa in t_attempts)
        session_mistakes = sum(int(s.get("mistakes_count") or 0) for s in t_sessions)
        if t_attempts:
            latest_mistakes = int(t_attempts[0].get("mistakes_count") or 0)
            total_mistakes = max(cumulative_mistakes, session_mistakes)
        else:
            latest_mistakes = int(t_sessions[0].get("mistakes_count") or 0) if t_sessions else 0
            total_mistakes = session_mistakes

        # 4. Revisions Count (avoid double-counting revision log vs synced study_sessions)
        max_session_rev = max((int(s.get("revisions_count") or 0) for s in t_sessions), default=0)
        revisions_count = max(len(t_revisions), max_session_rev)

        # 5. Actual Study Duration (minutes)
        duration_minutes = sum(int(s.get("duration_minutes") or 0) for s in t_sessions) if t_sessions else None
        if duration_minutes == 0 and not t_sessions:
            duration_minutes = None

        total_study_minutes += duration_minutes or 0
        total_tracked_mistakes += total_mistakes
        total_completed_revisions += revisions_count

        # 6. Auto-determined Difficulty (Beginner / Easy / Medium / Hard / Advanced)
        diff_info = _compute_adaptive_difficulty(
            base_difficulty=t.get("difficulty"),
            latest_score=latest_quiz_score,
            mistakes_count=latest_mistakes,
        )

        # Run real scikit-learn ensemble prediction using student metrics
        ml_days = days_since if days_since is not None else 0.0
        ml_score = latest_quiz_score if latest_quiz_score is not None else 65.0
        ml_duration = duration_minutes if (duration_minutes is not None and duration_minutes > 0) else 30

        prediction = ml_engine.predict(
            days=ml_days,
            score=ml_score,
            mistakes=min(latest_mistakes, 12),
            revisions=revisions_count,
            duration=ml_duration,
            difficulty_level=diff_info["model_level"],
        )

        # Compute genuine previous probability for change explanation
        prev_prob = None
        if len(t_attempts) >= 2:
            prev_qa = t_attempts[1]
            prev_score = float(prev_qa.get("score") or 65.0)
            prev_mistakes = int(prev_qa.get("mistakes_count") or 0)
            prev_diff = _compute_adaptive_difficulty(t.get("difficulty"), prev_score, prev_mistakes)
            prev_dt = _parse_dt_safe(prev_qa.get("taken_at"))
            prev_days = round(max(0.0, (now - prev_dt).total_seconds() / 86400.0), 1) if prev_dt else ml_days
            prev_pred = ml_engine.predict(
                days=prev_days,
                score=prev_score,
                mistakes=min(prev_mistakes, 12),
                revisions=max(0, revisions_count - (1 if t_revisions else 0)),
                duration=ml_duration,
                difficulty_level=prev_diff["model_level"],
            )
            prev_prob = prev_pred["consensus_forgetting_probability"]
        elif revisions_count >= 1 and latest_dt is not None:
            # Compare current post-revision state against state before latest revision
            prev_pred = ml_engine.predict(
                days=max(ml_days + 2.0, 2.0),
                score=ml_score,
                mistakes=min(latest_mistakes, 12),
                revisions=max(0, revisions_count - 1),
                duration=ml_duration,
                difficulty_level=diff_info["model_level"],
            )
            prev_prob = prev_pred["consensus_forgetting_probability"]

        expl = _build_probability_explanation(
            topic_title=t["title"],
            current_prob=prediction["consensus_forgetting_probability"],
            days_elapsed=days_since,
            latest_score=latest_quiz_score,
            previous_score=previous_quiz_score,
            mistakes_count=latest_mistakes,
            revisions_count=revisions_count,
            duration_minutes=duration_minutes,
            difficulty_label=diff_info["label"],
            prev_prob=prev_prob,
        )

        snapshots.append({
            "topic_id": tid,
            "title": t["title"],
            "subject_name": t["subject_name"],
            "subject_color": t.get("subject_color") or "#2563eb",
            "last_activity_date": last_activity_label,
            "metrics": {
                "days_since_last_study": days_since,
                "latest_quiz_score": latest_quiz_score,
                "mistakes_count": latest_mistakes,
                "total_mistakes": total_mistakes,
                "revisions_count": revisions_count,
                "study_duration_minutes": duration_minutes,
                "difficulty_label": diff_info["label"],
                "difficulty_level": diff_info["level"],
                "base_difficulty": diff_info["base_difficulty"],
                "has_quiz_data": latest_quiz_score is not None,
                "has_session_duration": duration_minutes is not None,
            },
            "prediction": prediction,
            "explanation": expl,
        })

    # Prioritize highest forgetting risk topic automatically
    snapshots.sort(
        key=lambda x: (
            -x["prediction"]["consensus_forgetting_probability"],
            -(x["metrics"]["days_since_last_study"] or 0.0),
        )
    )

    if not snapshots:
        return {
            "status": "success",
            "has_data": False,
            "message": "No study activity found yet. Log a study session, take a quiz, or mark a topic revised to activate automatic AI forgetting-risk monitoring.",
            "total_topics": len(topics),
            "active_topics": 0,
            "last_updated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "overall": {
                "avg_forgetting_probability": None,
                "total_study_minutes": 0,
                "total_mistakes": 0,
                "total_revisions": 0,
            },
            "monitored_topic": None,
            "topic_snapshots": [],
        }

    avg_prob = round(
        sum(s["prediction"]["consensus_forgetting_probability"] for s in snapshots) / len(snapshots),
        3,
    )

    return {
        "status": "success",
        "has_data": True,
        "total_topics": len(topics),
        "active_topics": len(snapshots),
        "last_updated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "overall": {
            "avg_forgetting_probability": avg_prob,
            "total_study_minutes": total_study_minutes,
            "total_mistakes": total_tracked_mistakes,
            "total_revisions": total_completed_revisions,
        },
        "monitored_topic": snapshots[0],
        "topic_snapshots": snapshots,
    }


@router.post("/predict")
def predict_sandbox(req: PredictSandboxRequest, current_student: dict = Depends(get_current_student)):
    if req.difficulty_level not in [1, 2, 3]:
        raise HTTPException(status_code=400, detail="Difficulty level must be 1 (Easy), 2 (Medium), or 3 (Hard).")

    prediction = ml_engine.predict(
        days=req.days_since_last_study,
        score=req.latest_quiz_score,
        mistakes=req.mistakes_count,
        revisions=req.revisions_count,
        duration=req.study_duration_minutes,
        difficulty_level=req.difficulty_level
    )

    return {
        "status": "success",
        "input_features": req.dict(),
        "result": prediction
    }

@router.post("/add-training-sample")
def add_training_sample(req: AddSampleRequest, current_student: dict = Depends(get_current_student)):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
    INSERT INTO ml_dataset 
    (days_since_last_study, latest_quiz_score, mistakes_count, revisions_count, study_duration_minutes, difficulty_level, needs_revision, source)
    VALUES (?, ?, ?, ?, ?, ?, ?, 'student_feedback')
    """, (
        req.days_since_last_study,
        req.latest_quiz_score,
        req.mistakes_count,
        req.revisions_count,
        req.study_duration_minutes,
        req.difficulty_level,
        req.needs_revision
    ))
    conn.commit()
    conn.close()

    # Automatically retrain with new data
    ml_engine.train_models()

    return {"status": "success", "message": "Sample added and ML models retrained."}
