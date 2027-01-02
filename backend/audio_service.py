"""
Modular AI Audio Revision & Text-to-Speech Service
===================================================
- Reuses backend.memory_engine's Gemini client and extractive analyzers.
- Extensible language & neural voice registry (English & Hindi initially).
- Generates chapter summaries, conversational podcast lessons, exam-prep
  drills, and clean natural narrations in short/medium/detailed lengths.
- Synthesizes real MP3 audio via edge-tts (primary neural engine) with gTTS
  fallback — never produces mock/silent audio.
"""

import asyncio
import hashlib
import os
import re
import uuid
from typing import Dict, List, Optional, Tuple

from .memory_engine import (
    _call_gemini,
    extract_definitions,
    extract_formulas,
    extract_key_concepts,
    generate_important_questions,
    generate_summary,
)

AUDIO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data", "audio"))

# Extensible language & voice catalog (add new locales here anytime)
LANGUAGE_REGISTRY: Dict[str, dict] = {
    "en": {
        "code": "en",
        "label": "English",
        "gtts_lang": "en",
        "bcp47": "en-IN",
        "default_voice": "en-IN-NeerjaNeural",
        "voices": [
            {"id": "en-IN-NeerjaNeural", "label": "Neerja (Indian English, Female)"},
            {"id": "en-US-AriaNeural", "label": "Aria (US English, Female)"},
            {"id": "en-US-GuyNeural", "label": "Guy (US English, Male)"},
        ],
        "podcast_voices": ("en-IN-NeerjaNeural", "en-IN-PrabhatNeural"),
    },
    "hi": {
        "code": "hi",
        "label": "Hindi (हिन्दी)",
        "gtts_lang": "hi",
        "bcp47": "hi-IN",
        "default_voice": "hi-IN-SwaraNeural",
        "voices": [
            {"id": "hi-IN-SwaraNeural", "label": "Swara (Hindi, Female)"},
            {"id": "hi-IN-MadhurNeural", "label": "Madhur (Hindi, Male)"},
        ],
        "podcast_voices": ("hi-IN-SwaraNeural", "hi-IN-MadhurNeural"),
    },
}

REVISION_MODES = {
    "summary": {
        "label": "Chapter Audio Summary",
        "description": "Concise, structured audio recap of the main points.",
    },
    "podcast": {
        "label": "Podcast Revision Lesson",
        "description": "Conversational host-and-mentor walkthrough for effortless listening.",
    },
    "exam_prep": {
        "label": "Exam-Focused Revision",
        "description": "Covers definitions, formulas, key concepts, and likely exam questions.",
    },
    "narration": {
        "label": "Direct Study Narration",
        "description": "Natural voice reading of your cleaned notes or extracted document text.",
    },
}

DURATION_TIERS = {
    "short": {"label": "Short (~1–2 min)", "target_words": 180, "max_sentences": 6},
    "medium": {"label": "Medium (~3–4 min)", "target_words": 380, "max_sentences": 12},
    "detailed": {"label": "Detailed (~5–7 min)", "target_words": 680, "max_sentences": 20},
}


def get_audio_capabilities() -> dict:
    has_edge = False
    has_gtts = False
    try:
        import edge_tts  # noqa: F401
        has_edge = True
    except ImportError:
        pass
    try:
        from gtts import gTTS  # noqa: F401
        has_gtts = True
    except ImportError:
        pass
    return {
        "edge_tts_available": has_edge,
        "gtts_available": has_gtts,
        "server_tts_ready": has_edge or has_gtts,
        "browser_tts_fallback": True,
        "gemini_script_ready": bool(os.environ.get("GEMINI_API_KEY", "").strip()),
        "languages": [
            {
                "code": v["code"],
                "label": v["label"],
                "bcp47": v["bcp47"],
                "default_voice": v["default_voice"],
                "voices": v["voices"],
            }
            for v in LANGUAGE_REGISTRY.values()
        ],
        "modes": [{"id": k, **v} for k, v in REVISION_MODES.items()],
        "durations": [{"id": k, "label": v["label"]} for k, v in DURATION_TIERS.items()],
    }


def compute_audio_hash(
    source_text: str,
    revision_mode: str,
    duration_tier: str,
    language: str,
    voice_name: str,
) -> str:
    payload = f"{revision_mode}|{duration_tier}|{language}|{voice_name}|{source_text.strip()[:12000]}"
    return hashlib.sha256(payload.encode("utf-8", errors="ignore")).hexdigest()


def clean_text_for_speech(text: str) -> str:
    """Strip markdown symbols and URLs so TTS sounds natural and fluent."""
    s = str(text or "")
    s = re.sub(r"```[\s\S]*?```", " ", s)
    s = re.sub(r"\[Source\s+\d+\]", "", s)
    s = re.sub(r"\[Page\s+(\d+)\]", r"Page \1.", s)
    s = re.sub(r"https?://\S+", "", s)
    s = re.sub(r"[#*_`>~|]+", " ", s)
    s = re.sub(r"^\s*[-•]\s+", "", s, flags=re.M)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _estimate_duration_seconds(text: str, words_per_minute: float = 148.0) -> float:
    words = len((text or "").split())
    if words == 0:
        return 0.0
    return round(max(2.0, (words / words_per_minute) * 60.0), 1)


def _build_local_script(
    title: str,
    source_text: str,
    revision_mode: str,
    duration_tier: str,
    language: str,
) -> str:
    tier = DURATION_TIERS.get(duration_tier, DURATION_TIERS["medium"])
    max_sents = tier["max_sentences"]
    clean = clean_text_for_speech(source_text)

    if revision_mode == "narration":
        words = clean.split()
        limit = tier["target_words"] * 2
        body = " ".join(words[:limit])
        return f"{title}. {body}" if body else title

    summary = generate_summary(source_text, max_sentences=max_sents)
    concepts = extract_key_concepts(source_text, max_items=8)
    defs = extract_definitions(source_text, max_items=6)
    formulas = extract_formulas(source_text, max_items=6)
    q_res = generate_important_questions(source_text, max_questions=4)
    questions = q_res.get("questions", []) if isinstance(q_res, dict) else []

    if revision_mode == "podcast":
        parts = [
            f"Host: Welcome to your AI audio revision lesson on {title}. Today we will break down the core ideas clearly so you can remember them for exams.",
            f"Mentor: Great to be here. In short, {clean_text_for_speech(summary)}",
        ]
        if concepts:
            parts.append(f"Host: Which concepts should I focus on first? Mentor: Prioritize {', '.join(concepts[:6])}.")
        if defs:
            d = defs[0]
            parts.append(f"Host: Can you remind me of a key definition? Mentor: {d['term']} means {d['definition']}.")
        if formulas:
            parts.append(f"Mentor: Also keep these key formulas in mind: {'. '.join(clean_text_for_speech(f) for f in formulas[:3])}.")
        for qa in questions[:2]:
            parts.append(f"Host: {qa.get('question', '')} Mentor: {qa.get('answer', '')}")
        parts.append("Host: Thanks for listening. Replay this lesson before your quiz to lock it into memory.")
        return "\n".join(parts)

    if revision_mode == "exam_prep":
        parts = [f"Exam revision session for {title}.", f"Overview: {clean_text_for_speech(summary)}"]
        if concepts:
            parts.append(f"Key concepts to remember: {', '.join(concepts)}.")
        if defs:
            parts.append("Important definitions: " + " ".join(f"{d['term']}: {d['definition']}." for d in defs))
        if formulas:
            parts.append("Formulas to memorize: " + ". ".join(clean_text_for_speech(f) for f in formulas))
        if questions:
            parts.append("Important revision questions: " + " ".join(
                f"Question {i}: {qa.get('question', '')} Answer: {qa.get('answer', '')}"
                for i, qa in enumerate(questions[:4], start=1)
            ))
        return "\n".join(parts)

    # Default: summary
    parts = [f"Audio summary for {title}.", clean_text_for_speech(summary)]
    if concepts and duration_tier != "short":
        parts.append(f"Main topics covered: {', '.join(concepts[:7])}.")
    if defs and duration_tier == "detailed":
        parts.append("Key definitions: " + " ".join(f"{d['term']}: {d['definition']}." for d in defs[:4]))
    if formulas and duration_tier == "detailed":
        parts.append("Key formulas: " + ". ".join(clean_text_for_speech(f) for f in formulas[:4]))
    return "\n".join(parts)


def generate_audio_revision_script(
    title: str,
    source_text: str,
    revision_mode: str = "summary",
    duration_tier: str = "medium",
    language: str = "en",
) -> Tuple[str, str]:
    """Generate a natural, grounded audio revision script. Returns (script_text, ai_mode)."""
    mode = revision_mode if revision_mode in REVISION_MODES else "summary"
    tier_key = duration_tier if duration_tier in DURATION_TIERS else "medium"
    lang_info = LANGUAGE_REGISTRY.get(language, LANGUAGE_REGISTRY["en"])
    target_words = DURATION_TIERS[tier_key]["target_words"]

    if mode == "narration" and lang_info["code"] == "en":
        return _build_local_script(title, source_text, mode, tier_key, lang_info["code"]), "direct-narration"

    if os.environ.get("GEMINI_API_KEY", "").strip() and len((source_text or "").strip()) >= 40:
        mode_instructions = {
            "summary": "Write a clear, natural, chapter-wise spoken audio summary.",
            "podcast": "Write an engaging, conversational podcast-style revision lesson alternating between 'Host:' and 'Mentor:' speakers.",
            "exam_prep": "Write an exam-focused spoken revision script covering: (1) Key Definitions, (2) Important Formulas read clearly aloud, (3) Core Concepts, and (4) Likely Exam Questions with concise answers.",
            "narration": f"Translate/clean the study text into fluent, natural spoken {lang_info['label']} suitable for audio listening without losing facts.",
        }
        prompt = (
            f"You are creating an AI Audio Revision lesson for a student strictly from the study material below.\n"
            f"Title: {title}\n"
            f"Output language: {lang_info['label']} (write the entire spoken script in {lang_info['label']}).\n"
            f"Target length: approximately {target_words} words.\n"
            f"Style: {mode_instructions[mode]}\n"
            "Rules:\n"
            "- Structure every lesson in this clear spoken flow: (1) Complete topic explanation, (2) Practical examples, (3) Formulas and definitions where applicable, (4) A dedicated Important Points section highlighting key concepts, must-remember facts, important differences, common mistakes to avoid, and real-world applications (skip only categories genuinely irrelevant to the topic), and (5) A brief revision summary.\n"
            "- Write for ears, not eyes (no markdown symbols, no bullet dashes, no asterisks, no URLs).\n"
            "- Spell out mathematical symbols clearly when speaking formulas (e.g. 'divided by', 'squared').\n"
            "- Do NOT fabricate facts or exam frequencies outside the provided study material.\n\n"
            f"STUDY MATERIAL:\n{source_text[:11000]}"
        )
        out, err = _call_gemini(prompt, timeout_ms=45000)
        if out and len(out.strip()) >= 30:
            cleaned = out.strip()
            # Keep speaker labels for multi-voice podcast synthesis, strip other markdown
            cleaned = re.sub(r"[#*_`]+", "", cleaned).strip()
            return cleaned, "gemini-script"

    return _build_local_script(title, source_text, mode, tier_key, lang_info["code"]), "local-extractive"


def _parse_podcast_segments(script_text: str, voice_a: str, voice_b: str) -> List[Tuple[str, str]]:
    """Split 'Host: ...' / 'Mentor: ...' lines into (voice, text) segments."""
    segments: List[Tuple[str, str]] = []
    cur_voice = voice_a
    cur_lines: List[str] = []
    for raw in script_text.splitlines():
        ln = raw.strip()
        if not ln:
            continue
        m_a = re.match(r"^(?:Host|Student|Anchor|Speaker\s*1|मेज़बान|होस्ट)\s*:\s*(.+)$", ln, flags=re.I)
        m_b = re.match(r"^(?:Mentor|Teacher|Expert|Guide|Speaker\s*2|मेंटर|शिक्षक)\s*:\s*(.+)$", ln, flags=re.I)
        if m_a:
            if cur_lines:
                segments.append((cur_voice, " ".join(cur_lines)))
                cur_lines = []
            cur_voice = voice_a
            cur_lines.append(m_a.group(1).strip())
        elif m_b:
            if cur_lines:
                segments.append((cur_voice, " ".join(cur_lines)))
                cur_lines = []
            cur_voice = voice_b
            cur_lines.append(m_b.group(1).strip())
        else:
            cur_lines.append(ln)
    if cur_lines:
        segments.append((cur_voice, " ".join(cur_lines)))
    return [(v, clean_text_for_speech(t)) for v, t in segments if clean_text_for_speech(t)]


async def _edge_tts_synthesize_bytes(text: str, voice: str) -> bytes:
    import edge_tts  # type: ignore

    comm = edge_tts.Communicate(text, voice)
    chunks: List[bytes] = []
    async for chunk in comm.stream():
        if chunk.get("type") == "audio":
            chunks.append(chunk["data"])
    return b"".join(chunks)


def synthesize_speech_to_file(
    script_text: str,
    workspace_id: int,
    student_id: int,
    language: str = "en",
    voice_name: str = "",
    revision_mode: str = "summary",
) -> Tuple[str, str, str, int, float]:
    """Synthesize real MP3 speech into a private workspace+student directory.

    Returns: (audio_path, tts_provider, used_voice, file_size, estimated_duration_sec)
    Raises RuntimeError if no server-side TTS engine succeeds (never fakes audio).
    """
    lang_info = LANGUAGE_REGISTRY.get(language, LANGUAGE_REGISTRY["en"])
    valid_voices = {v["id"] for v in lang_info["voices"]}
    selected_voice = voice_name if voice_name in valid_voices else lang_info["default_voice"]

    target_dir = os.path.join(AUDIO_ROOT, f"ws_{workspace_id}_student_{student_id}")
    os.makedirs(target_dir, exist_ok=True)
    out_path = os.path.join(target_dir, f"{uuid.uuid4().hex}.mp3")

    duration_est = _estimate_duration_seconds(script_text)

    # 1. Primary: edge-tts neural voices (supports multi-voice podcast MP3 stitching!)
    try:
        import edge_tts  # noqa: F401

        async def _run_edge() -> bytes:
            if revision_mode == "podcast":
                v_a, v_b = lang_info.get("podcast_voices", (selected_voice, selected_voice))
                segments = _parse_podcast_segments(script_text, v_a, v_b)
                if len(segments) >= 2:
                    audio_parts = []
                    for seg_voice, seg_text in segments[:24]:
                        audio_parts.append(await _edge_tts_synthesize_bytes(seg_text, seg_voice))
                    return b"".join(audio_parts)
            return await _edge_tts_synthesize_bytes(clean_text_for_speech(script_text), selected_voice)

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            # Safe fallback when invoked inside an active event loop
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                mp3_bytes = ex.submit(lambda: asyncio.run(_run_edge())).result(timeout=60)
        else:
            mp3_bytes = asyncio.run(_run_edge())

        if mp3_bytes and len(mp3_bytes) > 512:
            with open(out_path, "wb") as f:
                f.write(mp3_bytes)
            used_voice = " + ".join(lang_info["podcast_voices"]) if revision_mode == "podcast" else selected_voice
            return out_path, "edge-tts-neural", used_voice, len(mp3_bytes), duration_est
    except Exception:
        pass

    # 2. Fallback: gTTS real MP3 generation (English & Hindi supported)
    try:
        from gtts import gTTS  # type: ignore

        tts = gTTS(text=clean_text_for_speech(script_text)[:5000], lang=lang_info["gtts_lang"], slow=False)
        tts.save(out_path)
        if os.path.isfile(out_path) and os.path.getsize(out_path) > 512:
            return out_path, "gtts", f"gtts-{lang_info['gtts_lang']}", os.path.getsize(out_path), duration_est
    except Exception as exc:
        if os.path.isfile(out_path):
            try:
                os.remove(out_path)
            except OSError:
                pass
        raise RuntimeError(f"Server TTS synthesis failed: {exc}") from exc

    raise RuntimeError("No server-side TTS engine produced audio.")
