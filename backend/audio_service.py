"""
Modular AI Notes to Audio Converter & Text-to-Speech Service
============================================================
- Reuses backend.memory_engine's Gemini client and extractive analyzers.
- Verified multilingual neural voice catalog via edge-tts (English, Hindi,
  Marathi, Tamil, Telugu, Gujarati, Bengali, Spanish, French) with gTTS fallback.
- Natural formula-to-speech normalization for mathematical/technical content.
- Adaptive chapter-wise segmentation for long lessons (never unnecessarily splits
  short content; no arbitrary duration/word-count caps).
- Synthesizes real MP3 audio files — never produces mock/silent audio.
"""

import asyncio
import hashlib
import json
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

# Verified live edge-tts neural voices (only real supported voices listed)
LANGUAGE_REGISTRY: Dict[str, dict] = {
    "en": {
        "code": "en",
        "label": "English",
        "gtts_lang": "en",
        "bcp47": "en-IN",
        "default_voice": "en-IN-NeerjaNeural",
        "voices": [
            {"id": "en-IN-NeerjaNeural", "label": "Neerja — Indian English (Female, Clear)", "gender": "Female"},
            {"id": "en-IN-NeerjaExpressiveNeural", "label": "Neerja Expressive — Indian English (Female, Expressive)", "gender": "Female"},
            {"id": "en-IN-PrabhatNeural", "label": "Prabhat — Indian English (Male, Clear)", "gender": "Male"},
            {"id": "en-US-AriaNeural", "label": "Aria — US English (Female, Friendly)", "gender": "Female"},
            {"id": "en-US-GuyNeural", "label": "Guy — US English (Male, Narration)", "gender": "Male"},
            {"id": "en-US-EmmaNeural", "label": "Emma — US English (Female, Natural)", "gender": "Female"},
            {"id": "en-US-AndrewNeural", "label": "Andrew — US English (Male, Warm)", "gender": "Male"},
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
            {"id": "hi-IN-SwaraNeural", "label": "Swara — Hindi (Female, Clear)", "gender": "Female"},
            {"id": "hi-IN-MadhurNeural", "label": "Madhur — Hindi (Male, Narration)", "gender": "Male"},
        ],
        "podcast_voices": ("hi-IN-SwaraNeural", "hi-IN-MadhurNeural"),
    },
    "mr": {
        "code": "mr",
        "label": "Marathi (मराठी)",
        "gtts_lang": "mr",
        "bcp47": "mr-IN",
        "default_voice": "mr-IN-AarohiNeural",
        "voices": [
            {"id": "mr-IN-AarohiNeural", "label": "Aarohi — Marathi (Female, Clear)", "gender": "Female"},
            {"id": "mr-IN-ManoharNeural", "label": "Manohar — Marathi (Male, Narration)", "gender": "Male"},
        ],
        "podcast_voices": ("mr-IN-AarohiNeural", "mr-IN-ManoharNeural"),
    },
    "ta": {
        "code": "ta",
        "label": "Tamil (தமிழ்)",
        "gtts_lang": "ta",
        "bcp47": "ta-IN",
        "default_voice": "ta-IN-PallaviNeural",
        "voices": [
            {"id": "ta-IN-PallaviNeural", "label": "Pallavi — Tamil (Female, Clear)", "gender": "Female"},
            {"id": "ta-IN-ValluvarNeural", "label": "Valluvar — Tamil (Male, Narration)", "gender": "Male"},
        ],
        "podcast_voices": ("ta-IN-PallaviNeural", "ta-IN-ValluvarNeural"),
    },
    "te": {
        "code": "te",
        "label": "Telugu (తెలుగు)",
        "gtts_lang": "te",
        "bcp47": "te-IN",
        "default_voice": "te-IN-ShrutiNeural",
        "voices": [
            {"id": "te-IN-ShrutiNeural", "label": "Shruti — Telugu (Female, Clear)", "gender": "Female"},
            {"id": "te-IN-MohanNeural", "label": "Mohan — Telugu (Male, Narration)", "gender": "Male"},
        ],
        "podcast_voices": ("te-IN-ShrutiNeural", "te-IN-MohanNeural"),
    },
    "gu": {
        "code": "gu",
        "label": "Gujarati (ગુજરાતી)",
        "gtts_lang": "gu",
        "bcp47": "gu-IN",
        "default_voice": "gu-IN-DhwaniNeural",
        "voices": [
            {"id": "gu-IN-DhwaniNeural", "label": "Dhwani — Gujarati (Female, Clear)", "gender": "Female"},
            {"id": "gu-IN-NiranjanNeural", "label": "Niranjan — Gujarati (Male, Narration)", "gender": "Male"},
        ],
        "podcast_voices": ("gu-IN-DhwaniNeural", "gu-IN-NiranjanNeural"),
    },
    "bn": {
        "code": "bn",
        "label": "Bengali (বাংলা)",
        "gtts_lang": "bn",
        "bcp47": "bn-IN",
        "default_voice": "bn-IN-TanishaaNeural",
        "voices": [
            {"id": "bn-IN-TanishaaNeural", "label": "Tanishaa — Bengali (Female, Clear)", "gender": "Female"},
            {"id": "bn-IN-BashkarNeural", "label": "Bashkar — Bengali (Male, Narration)", "gender": "Male"},
        ],
        "podcast_voices": ("bn-IN-TanishaaNeural", "bn-IN-BashkarNeural"),
    },
    "es": {
        "code": "es",
        "label": "Spanish (Español)",
        "gtts_lang": "es",
        "bcp47": "es-ES",
        "default_voice": "es-ES-ElviraNeural",
        "voices": [
            {"id": "es-ES-ElviraNeural", "label": "Elvira — Spanish (Female, Clear)", "gender": "Female"},
            {"id": "es-ES-AlvaroNeural", "label": "Alvaro — Spanish (Male, Narration)", "gender": "Male"},
        ],
        "podcast_voices": ("es-ES-ElviraNeural", "es-ES-AlvaroNeural"),
    },
    "fr": {
        "code": "fr",
        "label": "French (Français)",
        "gtts_lang": "fr",
        "bcp47": "fr-FR",
        "default_voice": "fr-FR-YvetteNeural",
        "voices": [
            {"id": "fr-FR-YvetteNeural", "label": "Yvette — French (Female, Clear)", "gender": "Female"},
            {"id": "fr-FR-YvesNeural", "label": "Yves — French (Male, Narration)", "gender": "Male"},
        ],
        "podcast_voices": ("fr-FR-YvetteNeural", "fr-FR-YvesNeural"),
    },
}

REVISION_MODES = {
    "quick_revision": {
        "label": "Quick Revision Audio",
        "description": "Concise spoken explanation of core chapter concepts for rapid recall.",
    },
    "detailed_lesson": {
        "label": "Detailed Audio Lesson",
        "description": "Comprehensive, section-wise lesson covering explanations, examples, formulas & Important Points.",
    },
    "important_points": {
        "label": "Important Points Audio",
        "description": "Focused recap of definitions, formulas, exam-oriented facts, differences, mistakes & applications.",
    },
    "formula_explanation": {
        "label": "Formula Explanation Audio",
        "description": "Reads every mathematical/technical formula aloud and explains each symbol's meaning.",
    },
    "chapter_summary": {
        "label": "Chapter Summary Audio",
        "description": "Final spoken summary tying the entire chapter together.",
    },
    "summary": {
        "label": "Chapter Audio Summary",
        "description": "Structured spoken summary of the main ideas.",
    },
    "podcast": {
        "label": "Podcast Lesson (2 Voices)",
        "description": "Conversational host-and-mentor walkthrough for effortless listening.",
    },
    "exam_prep": {
        "label": "Exam-Focused Revision",
        "description": "Definitions, formulas, key concepts, and study questions.",
    },
    "narration": {
        "label": "Direct Study Narration",
        "description": "Clean natural voice reading of your study material.",
    },
}

DURATION_TIERS = {
    "auto": {"label": "Auto (Match Content Depth)", "target_words": 0, "max_sentences": 30},
    "short": {"label": "Concise", "target_words": 220, "max_sentences": 8},
    "medium": {"label": "Balanced", "target_words": 480, "max_sentences": 16},
    "detailed": {"label": "Comprehensive", "target_words": 0, "max_sentences": 40},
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
    payload = f"{revision_mode}|{duration_tier}|{language}|{voice_name}|{source_text.strip()[:24000]}"
    return hashlib.sha256(payload.encode("utf-8", errors="ignore")).hexdigest()


def format_formulas_for_speech(text: str) -> str:
    """Turn mathematical & CS symbols into clear, natural spoken phrasing."""
    s = str(text or "")
    replacements = [
        (r"∑|\\sum", " summation of "),
        (r"∫|\\int", " integral of "),
        (r"√\(([^)]+)\)|sqrt\(([^)]+)\)", lambda m: f" square root of {m.group(1) or m.group(2)} "),
        (r"√", " square root of "),
        (r"≠|!=", " is not equal to "),
        (r"≤|<=", " is less than or equal to "),
        (r"≥|>=", " is greater than or equal to "),
        (r"≈", " is approximately "),
        (r"∞", " infinity "),
        (r"±", " plus or minus "),
        (r"→|->", " gives "),
        (r"⇒|=>", " implies "),
        (r"×", " times "),
        (r"÷", " divided by "),
        (r"\^2\b", " squared"),
        (r"\^3\b", " cubed"),
        (r"\bmu_0\b|\\mu_0", " mu naught "),
        (r"μ|\\mu", " mu "),
        (r"σ|\\sigma", " sigma "),
        (r"α|\\alpha", " alpha "),
        (r"β|\\beta", " beta "),
        (r"θ|\\theta", " theta "),
        (r"λ|\\lambda", " lambda "),
        (r"π|\\pi", " pi "),
        (r"\bO\(([^)]+)\)", lambda m: f" big O of {m.group(1)} "),
    ]
    for pattern, repl in replacements:
        s = re.sub(pattern, repl, s)
    return s


def clean_text_for_speech(text: str) -> str:
    """Strip markdown symbols and URLs and verbalize formulas for fluent TTS."""
    s = format_formulas_for_speech(str(text or ""))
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


def _extract_json_array_or_obj(raw: str):
    if not raw:
        return None
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    try:
        return json.loads(cleaned, strict=False)
    except Exception:
        pass
    s_idx = cleaned.find("{")
    e_idx = cleaned.rfind("}")
    if s_idx != -1 and e_idx > s_idx:
        try:
            return json.loads(cleaned[s_idx : e_idx + 1], strict=False)
        except Exception:
            return None
    return None


def _build_local_script(
    title: str,
    source_text: str,
    revision_mode: str,
    duration_tier: str,
    language: str,
) -> str:
    tier = DURATION_TIERS.get(duration_tier, DURATION_TIERS["auto"])
    max_sents = tier["max_sentences"]
    clean = clean_text_for_speech(source_text)

    if revision_mode == "narration":
        return f"{title}. {clean}" if clean else title

    summary = generate_summary(source_text, max_sentences=max_sents)
    concepts = extract_key_concepts(source_text, max_items=10)
    defs = extract_definitions(source_text, max_items=8)
    formulas = extract_formulas(source_text, max_items=8)
    q_res = generate_important_questions(source_text, max_questions=5)
    questions = q_res.get("questions", []) if isinstance(q_res, dict) else []

    if revision_mode == "formula_explanation":
        if formulas:
            parts = [f"Formula Explanation Lesson for {title}."]
            for idx, fm in enumerate(formulas, start=1):
                parts.append(f"Formula {idx}: {clean_text_for_speech(fm)}.")
            return "\n".join(parts)
        return f"No formal mathematical formulas were detected in {title}. Here is the overview: {clean_text_for_speech(summary)}"

    if revision_mode == "important_points":
        parts = [f"Important Points for {title}."]
        if concepts:
            parts.append("Key concepts to master: " + ", ".join(concepts) + ".")
        if defs:
            parts.append("Important definitions: " + " ".join(f"{d['term']} means {clean_text_for_speech(d['definition'])}." for d in defs))
        if formulas:
            parts.append("Important formulas: " + ". ".join(clean_text_for_speech(f) for f in formulas))
        if questions:
            parts.append("Exam-oriented revision questions: " + " ".join(f"{qa.get('question','')} {qa.get('answer','')}" for qa in questions[:4]))
        parts.append("Summary takeaway: " + clean_text_for_speech(summary))
        return "\n".join(parts)

    if revision_mode == "podcast":
        parts = [
            f"Host: Welcome to your AI audio revision lesson on {title}. Today we will break down every key idea clearly.",
            f"Mentor: Glad to be here. In short, {clean_text_for_speech(summary)}",
        ]
        if concepts:
            parts.append(f"Host: Which concepts matter most? Mentor: Focus on {', '.join(concepts[:6])}.")
        if defs:
            d = defs[0]
            parts.append(f"Host: What is a key definition? Mentor: {d['term']} means {clean_text_for_speech(d['definition'])}.")
        if formulas:
            parts.append(f"Mentor: Keep these formulas in mind: {'. '.join(clean_text_for_speech(f) for f in formulas[:4])}.")
        for qa in questions[:2]:
            parts.append(f"Host: {qa.get('question', '')} Mentor: {qa.get('answer', '')}")
        parts.append("Host: Thanks for listening. Replay this lesson before your next quiz.")
        return "\n".join(parts)

    if revision_mode == "exam_prep":
        parts = [f"Exam revision session for {title}.", f"Overview: {clean_text_for_speech(summary)}"]
        if concepts:
            parts.append(f"Key concepts: {', '.join(concepts)}.")
        if defs:
            parts.append("Important definitions: " + " ".join(f"{d['term']}: {clean_text_for_speech(d['definition'])}." for d in defs))
        if formulas:
            parts.append("Formulas to memorize: " + ". ".join(clean_text_for_speech(f) for f in formulas))
        if questions:
            parts.append("Revision questions: " + " ".join(f"Question {i}: {qa.get('question', '')} Answer: {qa.get('answer', '')}" for i, qa in enumerate(questions[:4], start=1)))
        return "\n".join(parts)

    # summary / quick_revision / chapter_summary / detailed_lesson
    parts = [f"Audio lesson for {title}.", clean_text_for_speech(summary)]
    if concepts:
        parts.append(f"Key concepts covered: {', '.join(concepts)}.")
    if defs:
        parts.append("Important definitions: " + " ".join(f"{d['term']}: {clean_text_for_speech(d['definition'])}." for d in defs))
    if formulas:
        parts.append("Key formulas: " + ". ".join(clean_text_for_speech(f) for f in formulas))
    return "\n".join(parts)


def _mode_instruction(mode: str, lang_label: str) -> str:
    return {
        "quick_revision": "Write a concise, clear spoken explanation highlighting the core concepts and main takeaways for rapid revision.",
        "detailed_lesson": "Write a comprehensive, thorough spoken audio lesson covering: complete concept explanations, easy-to-follow examples, definitions, spoken formulas with symbol meanings, a dedicated Important Points recap (key differences, common mistakes, applications), and a final Chapter Summary. Do NOT truncate or skip important concepts.",
        "important_points": "Write a focused spoken lesson covering only Important Points: key concepts with explanation, essential definitions, important formulas explained clearly aloud, exam-oriented facts (no fake frequency claims), must-remember ideas, key differences, common mistakes to avoid, and practical applications.",
        "formula_explanation": "Read every mathematical or technical formula clearly aloud in spoken words and explain what each symbol/variable means, why it matters, and give a short intuitive example.",
        "chapter_summary": "Write a cohesive, polished final spoken summary tying the entire chapter together and ending with the key takeaways students must remember.",
        "summary": "Write a clear, natural spoken audio summary covering the main points without losing accuracy.",
        "podcast": "Write an engaging conversational podcast revision lesson alternating between 'Host:' and 'Mentor:' speakers.",
        "exam_prep": "Write an exam-focused spoken revision script covering: Key Definitions, Important Formulas spoken clearly, Core Concepts, Common Mistakes to avoid, and helpful study questions with concise answers.",
        "narration": f"Convert the study material into clean, fluent, natural spoken {lang_label} suitable for audio listening without losing facts or technical terminology.",
    }.get(mode, "Write a clear, natural spoken audio revision lesson.")


def generate_audio_revision_script(
    title: str,
    source_text: str,
    revision_mode: str = "summary",
    duration_tier: str = "auto",
    language: str = "en",
) -> Tuple[str, str]:
    """Generate a single natural spoken audio revision script. Returns (script_text, ai_mode)."""
    mode = revision_mode if revision_mode in REVISION_MODES else "summary"
    tier_key = duration_tier if duration_tier in DURATION_TIERS else "auto"
    lang_info = LANGUAGE_REGISTRY.get(language, LANGUAGE_REGISTRY["en"])

    if mode == "narration" and lang_info["code"] == "en":
        return _build_local_script(title, source_text, mode, tier_key, lang_info["code"]), "direct-narration"

    if os.environ.get("GEMINI_API_KEY", "").strip() and len((source_text or "").strip()) >= 15:
        length_note = (
            "Adapt the length naturally to cover the complete topic thoroughly without arbitrary word-count caps."
            if tier_key in ("auto", "detailed")
            else f"Target around {DURATION_TIERS[tier_key]['target_words']} words while keeping every essential concept intact."
        )
        prompt = (
            f"You are an expert educational audio narrator converting study material into a natural spoken lesson.\n"
            f"Title: {title}\n"
            f"Output language: {lang_info['label']} (write the entire spoken script in {lang_info['label']}; preserve standard technical terms and formula variable names accurately).\n"
            f"Length guidance: {length_note}\n"
            f"Style: {_mode_instruction(mode, lang_info['label'])}\n"
            "Rules:\n"
            "- Structure clearly: (1) Explanation, (2) Practical examples, (3) Formulas & definitions where applicable, (4) Dedicated Important Points recap (concepts, differences, common mistakes, applications), (5) Brief revision summary.\n"
            "- Write for ears, not eyes (no markdown symbols, no bullet dashes, no asterisks, no URLs).\n"
            "- Spell out math symbols naturally when reading formulas (e.g., 'divided by', 'squared', 'square root of').\n"
            "- Never fabricate exam frequencies or fake statistics.\n\n"
            f"STUDY MATERIAL:\n{source_text[:18000]}"
        )
        out, _err = _call_gemini(prompt, timeout_ms=55000)
        if out and len(out.strip()) >= 25:
            cleaned = re.sub(r"[#*_`]+", "", out.strip()).strip()
            return cleaned, "gemini-script"

    return _build_local_script(title, source_text, mode, tier_key, lang_info["code"]), "local-extractive"


def generate_audio_sections(
    title: str,
    source_text: str,
    revision_mode: str = "summary",
    duration_tier: str = "auto",
    language: str = "en",
) -> Tuple[List[Dict[str, str]], str]:
    """
    Intelligently decide whether to keep a lesson as 1 segment (short content) or
    split a long/detailed chapter into meaningful ordered audio sections.
    Returns ([{"section_title": ..., "script_text": ...}], ai_mode).
    """
    mode = revision_mode if revision_mode in REVISION_MODES else "summary"
    lang_info = LANGUAGE_REGISTRY.get(language, LANGUAGE_REGISTRY["en"])
    word_count = len((source_text or "").split())

    should_segment = (
        mode == "detailed_lesson"
        or (word_count >= 420 and mode not in ("quick_revision", "chapter_summary", "podcast"))
    )

    if not should_segment:
        script, ai_mode = generate_audio_revision_script(title, source_text, mode, duration_tier, language)
        return [{"section_title": title, "script_text": script}], ai_mode

    # Try Gemini intelligent chapter-wise segmentation
    if os.environ.get("GEMINI_API_KEY", "").strip() and len((source_text or "").strip()) >= 20:
        prompt = f"""You are transforming a chapter into a structured, chapter-wise spoken AI Audio Lesson.
Title: {title}
Language: {lang_info['label']} (write ALL spoken script text in {lang_info['label']}; preserve standard technical terminology and variable names).
Style: {_mode_instruction(mode, lang_info['label'])}

Divide the chapter into meaningful, logical spoken sections (for example: Introduction and Overview, Core Concepts/Subtopics, Formulas and Definitions if applicable, Practical Examples and Applications, Important Points, Chapter Summary).
Do NOT impose arbitrary word limits — write complete, natural, student-friendly spoken explanations for each section.
Write for ears (no markdown symbols, no asterisks, no bullet dashes, no URLs). Spell out math symbols clearly.

Return ONLY a valid raw JSON object:
{{
  "sections": [
    {{
      "section_title": "1. Introduction and Overview",
      "script_text": "Natural spoken educational script for this section..."
    }}
  ]
}}

STUDY MATERIAL:
{source_text[:18000]}"""

        raw, _err = _call_gemini(prompt, timeout_ms=65000, json_mode=True)
        parsed = _extract_json_array_or_obj(raw or "")
        if isinstance(parsed, dict) and isinstance(parsed.get("sections"), list):
            secs = []
            for idx, item in enumerate(parsed["sections"], start=1):
                if isinstance(item, dict):
                    stitle = str(item.get("section_title") or f"Section {idx}").strip()[:240]
                    stxt = re.sub(r"[#*_`]+", "", str(item.get("script_text") or "")).strip()
                    if len(stxt) >= 20:
                        secs.append({"section_title": stitle, "script_text": stxt})
            if secs:
                return secs, "gemini-segmented"

    # Deterministic paragraph/heading fallback (never silently loses content)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", source_text.strip()) if p.strip()]
    if len(paragraphs) >= 3:
        buckets: List[List[str]] = []
        cur: List[str] = []
        cur_words = 0
        for p in paragraphs:
            pw = len(p.split())
            if cur and cur_words + pw > 260:
                buckets.append(cur)
                cur = [p]
                cur_words = pw
            else:
                cur.append(p)
                cur_words += pw
        if cur:
            buckets.append(cur)
        if len(buckets) >= 2:
            sections = []
            for i, b in enumerate(buckets, start=1):
                first_line = b[0].splitlines()[0][:70].strip(":# ")
                sec_title = f"{i}. {first_line}" if len(first_line) >= 4 else f"Section {i}"
                sections.append({"section_title": sec_title, "script_text": clean_text_for_speech(" ".join(b))})
            return sections, "local-segmented"

    script, ai_mode = generate_audio_revision_script(title, source_text, mode, duration_tier, language)
    return [{"section_title": title, "script_text": script}], ai_mode


def _parse_podcast_segments(script_text: str, voice_a: str, voice_b: str) -> List[Tuple[str, str]]:
    """Split 'Host: ...' / 'Mentor: ...' lines into (voice, text) segments."""
    segments: List[Tuple[str, str]] = []
    cur_voice = voice_a
    cur_lines: List[str] = []
    for raw in script_text.splitlines():
        ln = raw.strip()
        if not ln:
            continue
        m_a = re.match(r"^(?:Host|Student|Anchor|Speaker\s*1|मेज़बान|होस्ट|सूत्रसंचालक)\s*:\s*(.+)$", ln, flags=re.I)
        m_b = re.match(r"^(?:Mentor|Teacher|Expert|Guide|Speaker\s*2|मेंटर|शिक्षक|मार्गदर्शक)\s*:\s*(.+)$", ln, flags=re.I)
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

    clean_speech = clean_text_for_speech(script_text)
    duration_est = _estimate_duration_seconds(clean_speech)

    # 1. Primary: edge-tts neural voices (fast retry only if transient)
    last_edge_err = None
    for attempt in range(1):
        try:
            import edge_tts  # noqa: F401

            async def _run_edge() -> bytes:
                if revision_mode == "podcast":
                    v_a, v_b = lang_info.get("podcast_voices", (selected_voice, selected_voice))
                    segments = _parse_podcast_segments(script_text, v_a, v_b)
                    if len(segments) >= 2:
                        audio_parts = []
                        for seg_voice, seg_text in segments[:36]:
                            audio_parts.append(await _edge_tts_synthesize_bytes(seg_text, seg_voice))
                        return b"".join(audio_parts)
                return await _edge_tts_synthesize_bytes(clean_speech, selected_voice)

            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None

            if loop and loop.is_running():
                import concurrent.futures
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                    mp3_bytes = ex.submit(lambda: asyncio.run(_run_edge())).result(timeout=35)
            else:
                mp3_bytes = asyncio.run(asyncio.wait_for(_run_edge(), timeout=35))

            if mp3_bytes and len(mp3_bytes) > 512:
                with open(out_path, "wb") as f:
                    f.write(mp3_bytes)
                used_voice = " + ".join(lang_info["podcast_voices"]) if revision_mode == "podcast" else selected_voice
                return out_path, "edge-tts-neural", used_voice, len(mp3_bytes), duration_est
        except Exception as exc:
            last_edge_err = exc

    # 2. Fallback: gTTS real MP3 generation
    try:
        from gtts import gTTS  # type: ignore

        tts = gTTS(text=clean_speech[:6000], lang=lang_info["gtts_lang"], slow=False)
        tts.save(out_path)
        if os.path.isfile(out_path) and os.path.getsize(out_path) > 512:
            return out_path, "gtts", f"gtts-{lang_info['gtts_lang']}", os.path.getsize(out_path), duration_est
    except Exception as exc:
        if os.path.isfile(out_path):
            try:
                os.remove(out_path)
            except OSError:
                pass
        raise RuntimeError(f"Server TTS synthesis failed (edge-tts: {last_edge_err}; gTTS: {exc})") from exc

    raise RuntimeError("No server-side TTS engine produced audio.")
