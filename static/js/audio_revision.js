/**
 * AI Audio Revision & Personal Knowledge Library — Frontend Controller
 * =====================================================================
 * - Works seamlessly against FastAPI + MySQL (/api/audio/*) with real
 *   neural MP3 streaming (authenticated Blob URLs — never puts JWTs in URLs).
 * - Provides workspace-isolated localStorage + genuine Web Speech API
 *   (speechSynthesis) playback on static GitHub Pages hosting.
 * - Supports background lock-screen controls via navigator.mediaSession.
 */

const AUDIO_STATE = {
    activeSubTab: "library",
    capabilities: null,
    sources: { documents: [], memories: [], topics: [] },
    items: [],
    current: null,
    audioEl: null,
    blobUrl: null,
    usingBrowserTts: false,
    speechPlaying: false,
    speechPaused: false,
    speechTimer: null,
    speechElapsed: 0,
    lastProgressSentAt: 0,
    chapterReqSeq: 0,
    chaptersForSubject: [],
    currentSegmentIndex: 0,
    isMuted: false,
    volume: 1.0,
    progressTimer: null,
};

const AUDIO_DEFAULT_LANGS = [
    {
        code: "en",
        label: "English",
        bcp47: "en-IN",
        default_voice: "en-IN-NeerjaNeural",
        voices: [
            { id: "en-IN-NeerjaNeural", label: "Neerja — Indian English (Female, Clear)" },
            { id: "en-IN-NeerjaExpressiveNeural", label: "Neerja Expressive — Indian English (Female)" },
            { id: "en-IN-PrabhatNeural", label: "Prabhat — Indian English (Male, Clear)" },
            { id: "en-US-AriaNeural", label: "Aria — US English (Female, Friendly)" },
            { id: "en-US-GuyNeural", label: "Guy — US English (Male, Narration)" },
            { id: "en-US-EmmaNeural", label: "Emma — US English (Female, Natural)" },
            { id: "en-US-AndrewNeural", label: "Andrew — US English (Male, Warm)" },
        ],
    },
    {
        code: "hi",
        label: "Hindi (हिन्दी)",
        bcp47: "hi-IN",
        default_voice: "hi-IN-SwaraNeural",
        voices: [
            { id: "hi-IN-SwaraNeural", label: "Swara — Hindi (Female, Clear)" },
            { id: "hi-IN-MadhurNeural", label: "Madhur — Hindi (Male, Narration)" },
        ],
    },
    {
        code: "mr",
        label: "Marathi (मराठी)",
        bcp47: "mr-IN",
        default_voice: "mr-IN-AarohiNeural",
        voices: [
            { id: "mr-IN-AarohiNeural", label: "Aarohi — Marathi (Female, Clear)" },
            { id: "mr-IN-ManoharNeural", label: "Manohar — Marathi (Male, Narration)" },
        ],
    },
    {
        code: "ta",
        label: "Tamil (தமிழ்)",
        bcp47: "ta-IN",
        default_voice: "ta-IN-PallaviNeural",
        voices: [
            { id: "ta-IN-PallaviNeural", label: "Pallavi — Tamil (Female, Clear)" },
            { id: "ta-IN-ValluvarNeural", label: "Valluvar — Tamil (Male, Narration)" },
        ],
    },
    {
        code: "te",
        label: "Telugu (తెలుగు)",
        bcp47: "te-IN",
        default_voice: "te-IN-ShrutiNeural",
        voices: [
            { id: "te-IN-ShrutiNeural", label: "Shruti — Telugu (Female, Clear)" },
            { id: "te-IN-MohanNeural", label: "Mohan — Telugu (Male, Narration)" },
        ],
    },
    {
        code: "gu",
        label: "Gujarati (ગુજરાતી)",
        bcp47: "gu-IN",
        default_voice: "gu-IN-DhwaniNeural",
        voices: [
            { id: "gu-IN-DhwaniNeural", label: "Dhwani — Gujarati (Female, Clear)" },
            { id: "gu-IN-NiranjanNeural", label: "Niranjan — Gujarati (Male, Narration)" },
        ],
    },
    {
        code: "bn",
        label: "Bengali (বাংলা)",
        bcp47: "bn-IN",
        default_voice: "bn-IN-TanishaaNeural",
        voices: [
            { id: "bn-IN-TanishaaNeural", label: "Tanishaa — Bengali (Female, Clear)" },
            { id: "bn-IN-BashkarNeural", label: "Bashkar — Bengali (Male, Narration)" },
        ],
    },
    {
        code: "es",
        label: "Spanish (Español)",
        bcp47: "es-ES",
        default_voice: "es-ES-ElviraNeural",
        voices: [
            { id: "es-ES-ElviraNeural", label: "Elvira — Spanish (Female, Clear)" },
            { id: "es-ES-AlvaroNeural", label: "Alvaro — Spanish (Male, Narration)" },
        ],
    },
    {
        code: "fr",
        label: "French (Français)",
        bcp47: "fr-FR",
        default_voice: "fr-FR-YvetteNeural",
        voices: [
            { id: "fr-FR-YvetteNeural", label: "Yvette — French (Female, Clear)" },
            { id: "fr-FR-YvesNeural", label: "Yves — French (Male, Narration)" },
        ],
    },
];

function resetAudioRevisionState() {
    stopAudioPlayer(true);
    closeAudioPlayer();
    AUDIO_STATE.activeSubTab = "library";
    AUDIO_STATE.sources = { documents: [], memories: [], topics: [] };
    AUDIO_STATE.items = [];
    AUDIO_STATE.current = null;
    AUDIO_STATE.chapterReqSeq += 1;
    AUDIO_STATE.chaptersForSubject = [];
    const chSel = document.getElementById("audio-gen-chapter");
    if (chSel) {
        chSel.innerHTML = `<option value="">Select Chapter / Unit</option>`;
        chSel.value = "";
        chSel.disabled = true;
    }
    const chStat = document.getElementById("audio-gen-chapter-status");
    if (chStat) {
        chStat.innerHTML = "";
        chStat.classList.add("hidden");
    }
    ["audio-library-list", "audio-recent-list", "audio-saved-list", "audio-chapters-list", "audio-history-tbody"].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.innerHTML = "";
    });
    ["audio-stat-total", "audio-stat-saved", "audio-stat-plays"].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.textContent = "0";
    });
    const dur = document.getElementById("audio-stat-duration");
    if (dur) dur.textContent = "0m";
}
window.resetAudioRevisionState = resetAudioRevisionState;

function _audFmtTime(sec) {
    const s = Math.max(0, Math.floor(Number(sec) || 0));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${m}:${r < 10 ? "0" : ""}${r}`;
}

function _audModeLabel(mode) {
    return {
        quick_revision: "Quick Revision",
        detailed_lesson: "Detailed Lesson",
        important_points: "Important Points",
        formula_explanation: "Formulas",
        chapter_summary: "Chapter Summary",
        summary: "Summary",
        podcast: "Podcast",
        exam_prep: "Exam Prep",
        narration: "Narration",
    }[mode] || mode;
}

function _audModeColor(mode) {
    return {
        quick_revision: "bg-sky-100 text-sky-700",
        detailed_lesson: "bg-indigo-100 text-indigo-700",
        important_points: "bg-amber-100 text-amber-800",
        formula_explanation: "bg-rose-100 text-rose-700",
        chapter_summary: "bg-teal-100 text-teal-700",
        summary: "bg-blue-100 text-blue-700",
        podcast: "bg-violet-100 text-violet-700",
        exam_prep: "bg-amber-100 text-amber-700",
        narration: "bg-emerald-100 text-emerald-700",
    }[mode] || "bg-slate-100 text-slate-700";
}

function _audLangLabel(code) {
    const found = AUDIO_DEFAULT_LANGS.find(l => l.code === code);
    return found ? found.label.split(" ")[0] : (code || "EN").toUpperCase();
}

function _audBcp47(code) {
    const found = AUDIO_DEFAULT_LANGS.find(l => l.code === code);
    return found ? found.bcp47 : "en-IN";
}

function _audLoadLocal(key) {
    try { return JSON.parse(localStorage.getItem(key) || "[]"); } catch { return []; }
}
function _audSaveLocal(key, val) {
    localStorage.setItem(key, JSON.stringify(val));
}

function audioLocalHandle(rawPath, options = {}) {
    const sid = state.student ? state.student.id : null;
    if (!sid) throw new Error("Authentication required. Please log in.");
    const wid = state.student ? (state.student.workspace_id || sid) : sid;
    const sameTenant = (rec) => rec.student_id === sid && (rec.workspace_id === undefined || rec.workspace_id === null || rec.workspace_id === wid);

    const method = (options.method || "GET").toUpperCase();
    const [path, qs] = rawPath.split("?");
    const params = new URLSearchParams(qs || "");
    const body = options.body ? (typeof options.body === "string" ? JSON.parse(options.body) : options.body) : {};

    let items = _audLoadLocal("adm_audio_revisions");
    let bookmarks = _audLoadLocal("adm_audio_bookmarks");
    let history = _audLoadLocal("adm_audio_history");
    const subjects = _audLoadLocal("adm_subjects").filter(sameTenant);
    const topics = _audLoadLocal("adm_topics").filter(sameTenant);
    const docs = _audLoadLocal("adm_me_documents").filter(sameTenant);
    const mems = _audLoadLocal("adm_me_memories").filter(sameTenant);

    const enrich = (r) => {
        const sub = subjects.find(s => s.id === r.subject_id) || {};
        return { ...r, subject_name: sub.name || "General", subject_color: sub.color || "#2563eb", has_audio_file: false };
    };

    const mine = items.filter(sameTenant).map(enrich);

    if (path === "/recommendations" && method === "GET") {
        const recs = topics.slice(0, 6).map(t => {
            const sub = subjects.find(s => s.id === t.subject_id) || {};
            const hasAudio = mine.find(a => a.topic_id === t.id);
            return {
                topic_id: t.id,
                subject_id: t.subject_id,
                subject_name: sub.name || "General",
                subject_color: sub.color || "#2563eb",
                title: t.title,
                priority: "MEDIUM",
                forgetting_probability_pct: null,
                quiz_score: null,
                mistakes_count: 0,
                days_elapsed: null,
                existing_audio_id: hasAudio ? hasAudio.id : null,
                suggested_mode: hasAudio ? "quick_revision" : "detailed_lesson",
                reasons: [hasAudio ? "Audio ready for quick revision" : "No audio lesson generated yet"],
            };
        });
        return { status: "success", recommendations: recs };
    }

    if (path === "/capabilities" && method === "GET") {
        return { status: "success", server_tts_ready: false, browser_tts_fallback: true, gemini_script_ready: false, languages: AUDIO_DEFAULT_LANGS };
    }

    if (path === "/sources" && method === "GET") {
        return {
            status: "success",
            documents: docs.map(d => ({ id: d.id, original_filename: d.original_filename, semester: d.semester, summary: d.summary, subject_id: d.subject_id })),
            memories: mems.map(m => ({ id: m.id, title: m.title, memory_type: m.memory_type, semester: m.semester, summary: m.summary, subject_id: m.subject_id })),
            topics: topics.map(t => ({ id: t.id, title: t.title, notes: t.notes, subject_id: t.subject_id })),
        };
    }

    if (path === "/library" && method === "GET") {
        const s = (params.get("search") || "").toLowerCase();
        const subId = params.get("subject_id") ? parseInt(params.get("subject_id"), 10) : null;
        const mode = params.get("revision_mode") || "";
        const lang = params.get("language") || "";
        const savedOnly = params.get("saved_only") === "true";
        const recentOnly = params.get("recent_only") === "true";

        let out = mine.filter(r => {
            if (subId && r.subject_id !== subId) return false;
            if (mode && r.revision_mode !== mode) return false;
            if (lang && r.language !== lang) return false;
            if (savedOnly && !r.is_saved) return false;
            if (recentOnly && !r.last_played_at) return false;
            if (s && !`${r.title} ${r.chapter_title} ${r.script_text}`.toLowerCase().includes(s)) return false;
            return true;
        });
        if (recentOnly) out.sort((a, b) => (b.last_played_at || "").localeCompare(a.last_played_at || ""));
        return {
            status: "success",
            items: out,
            stats: {
                total_audio: mine.length,
                saved_count: mine.filter(x => x.is_saved).length,
                total_duration_seconds: mine.reduce((acc, x) => acc + (x.duration_seconds || 0), 0),
                total_plays: mine.reduce((acc, x) => acc + (x.play_count || 0), 0),
            },
        };
    }

    if (path === "/chapters" && method === "GET") {
        const map = {};
        mine.forEach(item => {
            const k = `${item.subject_name}||${item.chapter_title || "General"}`;
            if (!map[k]) map[k] = { subject_name: item.subject_name, subject_color: item.subject_color, chapter_title: item.chapter_title || "General", items: [] };
            map[k].items.push(item);
        });
        return { status: "success", chapters: Object.values(map) };
    }

    if (path === "/history" && method === "GET") {
        const myHist = history.filter(sameTenant).map(h => {
            const a = mine.find(x => x.id === h.audio_id) || {};
            return { ...h, title: a.title || "Deleted Lesson", revision_mode: a.revision_mode || "", language: a.language || "en", duration_seconds: a.duration_seconds || 0 };
        });
        return { status: "success", history: myHist };
    }

    if (path === "/generate" && method === "POST") {
        let title = (body.title || "").trim();
        let chapter = (body.chapter_title || "").trim();
        let subjectId = body.subject_id ? Number(body.subject_id) : null;
        let text = "";
        if (body.source_type === "document") {
            const d = docs.find(x => x.id === Number(body.source_id));
            if (!d) throw new Error("Selected document not found in your workspace.");
            title = title || d.original_filename.replace(/\.[^/.]+$/, "").replace(/_/g, " ");
            chapter = chapter || d.semester || "Uploaded Documents";
            subjectId = subjectId || d.subject_id || null;
            text = d.extracted_text || d.summary || "";
        } else if (body.source_type === "memory") {
            const m = mems.find(x => x.id === Number(body.source_id));
            if (!m) throw new Error("Selected memory note not found in your workspace.");
            title = title || m.title;
            chapter = chapter || m.semester || "Saved Notes";
            subjectId = subjectId || m.subject_id || null;
            text = m.content || m.summary || "";
        } else if (body.source_type === "topic") {
            const t = topics.find(x => x.id === Number(body.source_id));
            if (!t) throw new Error("Selected topic not found in your workspace.");
            title = title || t.title;
            chapter = chapter || t.title;
            subjectId = subjectId || t.subject_id || null;
            text = `${t.title}. ${t.notes || ""}`;
        } else {
            // Subject & Chapter lesson creation (no manual Study Notes textarea required)
            const matchedTopic = body.topic_id || body.chapter_id
                ? topics.find(x => x.id === Number(body.topic_id || body.chapter_id))
                : null;
            if (matchedTopic && subjectId && Number(matchedTopic.subject_id) !== Number(subjectId)) {
                throw new Error("Selected chapter / unit does not belong to the selected subject.");
            }
            const effectiveTopic = matchedTopic || null;
            if (effectiveTopic) {
                subjectId = subjectId || effectiveTopic.subject_id || null;
                chapter = chapter || effectiveTopic.title;
                title = title || effectiveTopic.title;
            }
            const matchedSub = subjectId ? subjects.find(s => s.id === Number(subjectId)) : null;
            const parts = [];
            if (body.custom_text && String(body.custom_text).trim()) parts.push(String(body.custom_text).trim());
            if (effectiveTopic && (effectiveTopic.notes || "").trim()) parts.push(effectiveTopic.notes.trim());
            if (effectiveTopic) {
                docs.filter(d => d.topic_id === effectiveTopic.id).slice(0, 3).forEach(d => {
                    const dt = (d.summary || d.extracted_text || "").trim();
                    if (dt) parts.push(`From ${d.original_filename}: ${dt.slice(0, 1200)}`);
                });
                mems.filter(m => m.topic_id === effectiveTopic.id).slice(0, 3).forEach(m => {
                    const mt = (m.summary || m.content || "").trim();
                    if (mt) parts.push(`${m.title}: ${mt.slice(0, 1000)}`);
                });
            }
            text = parts.join("\n\n").trim();
            if (!text) {
                const lbl = chapter || title || (matchedSub ? matchedSub.name : "Study Lesson");
                const subCtx = matchedSub && matchedSub.name.toLowerCase() !== lbl.toLowerCase() ? ` under ${matchedSub.name}` : "";
                text = `Academic revision lesson on ${lbl}${subCtx}. Cover core concepts, definitions, key points, examples, and exam-ready revision notes.`;
            }
            title = title || chapter || (matchedSub ? `${matchedSub.name} Revision` : "Study Revision Lesson");
            chapter = chapter || (matchedSub ? matchedSub.name : "General");
        }
        if (text.trim().length < 10) throw new Error("Please select a Subject and Chapter / Unit to create a lesson.");
        const cleaned = text.replace(/[#*_`>~|]+/g, " ").replace(/\s+/g, " ").trim();
        const mode = body.revision_mode || "summary";
        const tier = body.duration_tier || "medium";
        const maxWords = tier === "short" ? 160 : tier === "detailed" ? 550 : 320;
        const snippet = cleaned.split(" ").slice(0, maxWords).join(" ");
        const script = mode === "podcast"
            ? `Host: Welcome to your audio revision on ${title}. Let's review the key ideas. Mentor: ${snippet} Host: Replay this lesson before your next quiz!`
            : mode === "exam_prep"
            ? `Exam revision for ${title}. Focus carefully on these points: ${snippet}`
            : mode === "summary"
            ? `Audio summary for ${title}. ${snippet}`
            : `${title}. ${snippet}`;

        const estSec = Math.max(4, Math.round((script.split(/\s+/).length / 145) * 60));
        const rec = {
            id: Date.now(),
            student_id: sid,
            workspace_id: wid,
            subject_id: subjectId,
            chapter_title: chapter,
            title,
            revision_mode: mode,
            duration_tier: tier,
            language: body.language || "en",
            voice_name: body.voice_name || "",
            script_text: script,
            duration_seconds: estSec,
            tts_provider: "browser-tts",
            ai_mode: "local-extractive",
            is_saved: false,
            last_position_seconds: 0,
            playback_speed: 1,
            play_count: 0,
            last_played_at: "",
            created_at: new Date().toISOString(),
            updated_at: new Date().toISOString(),
        };
        items.unshift(rec);
        _audSaveLocal("adm_audio_revisions", items);
        return { status: "success", reused: false, message: "Audio revision ready (browser speech playback).", audio: enrich(rec) };
    }

    const idMatch = path.match(/^\/(\d+)$/);
    if (idMatch && method === "GET") {
        const id = parseInt(idMatch[1], 10);
        const rec = mine.find(x => x.id === id);
        if (!rec) throw new Error("Audio revision not found.");
        const bms = bookmarks.filter(b => sameTenant(b) && b.audio_id === id);
        return { status: "success", audio: { ...rec, bookmarks: bms } };
    }
    if (idMatch && method === "DELETE") {
        const id = parseInt(idMatch[1], 10);
        items = items.filter(x => !(x.id === id && sameTenant(x)));
        bookmarks = bookmarks.filter(b => !(b.audio_id === id && sameTenant(b)));
        history = history.filter(h => !(h.audio_id === id && sameTenant(h)));
        _audSaveLocal("adm_audio_revisions", items);
        _audSaveLocal("adm_audio_bookmarks", bookmarks);
        _audSaveLocal("adm_audio_history", history);
        return { status: "success", message: "Audio revision deleted." };
    }

    const saveMatch = path.match(/^\/(\d+)\/save$/);
    if (saveMatch && method === "POST") {
        const id = parseInt(saveMatch[1], 10);
        const rec = items.find(x => x.id === id && sameTenant(x));
        if (!rec) throw new Error("Audio revision not found.");
        rec.is_saved = body.is_saved !== undefined ? Boolean(body.is_saved) : !rec.is_saved;
        _audSaveLocal("adm_audio_revisions", items);
        return { status: "success", is_saved: rec.is_saved };
    }

    const progMatch = path.match(/^\/(\d+)\/progress$/);
    if (progMatch && method === "POST") {
        const id = parseInt(progMatch[1], 10);
        const rec = items.find(x => x.id === id && sameTenant(x));
        if (!rec) throw new Error("Audio revision not found.");
        rec.last_position_seconds = Math.max(0, Number(body.position_seconds) || 0);
        rec.playback_speed = Math.max(0.5, Math.min(2.5, Number(body.playback_speed) || 1));
        rec.last_played_at = new Date().toISOString();
        if (body.log_history) {
            rec.play_count = (rec.play_count || 0) + 1;
            history.unshift({ id: Date.now(), audio_id: id, student_id: sid, workspace_id: wid, position_seconds: rec.last_position_seconds, playback_speed: rec.playback_speed, completed: body.completed ? 1 : 0, played_at: new Date().toISOString() });
            _audSaveLocal("adm_audio_history", history);
        }
        _audSaveLocal("adm_audio_revisions", items);
        return { status: "success" };
    }

    const bmMatch = path.match(/^\/(\d+)\/bookmarks$/);
    if (bmMatch && method === "POST") {
        const id = parseInt(bmMatch[1], 10);
        if (!mine.some(x => x.id === id)) throw new Error("Audio revision not found.");
        const bm = { id: Date.now(), audio_id: id, student_id: sid, workspace_id: wid, position_seconds: Math.max(0, Number(body.position_seconds) || 0), label: (body.label || "Bookmark").trim(), note: body.note || "", created_at: new Date().toISOString() };
        bookmarks.push(bm);
        _audSaveLocal("adm_audio_bookmarks", bookmarks);
        return { status: "success", bookmark: bm };
    }

    const bmDel = path.match(/^\/bookmarks\/(\d+)$/);
    if (bmDel && method === "DELETE") {
        const bid = parseInt(bmDel[1], 10);
        bookmarks = bookmarks.filter(b => !(b.id === bid && sameTenant(b)));
        _audSaveLocal("adm_audio_bookmarks", bookmarks);
        return { status: "success" };
    }

    const regenMatch = path.match(/^\/(\d+)\/regenerate$/);
    if (regenMatch && method === "POST") {
        const id = parseInt(regenMatch[1], 10);
        const rec = items.find(x => x.id === id && sameTenant(x));
        if (!rec) throw new Error("Audio revision not found.");
        rec.revision_mode = body.revision_mode || rec.revision_mode;
        rec.duration_tier = body.duration_tier || rec.duration_tier;
        rec.language = body.language || rec.language;
        rec.last_position_seconds = 0;
        rec.updated_at = new Date().toISOString();
        _audSaveLocal("adm_audio_revisions", items);
        return { status: "success", message: "Audio revision updated.", audio: enrich(rec) };
    }

    throw new Error(`Unsupported Audio Revision route: ${method} ${path}`);
}

async function audioRequest(subPath, options = {}) {
    if (typeof IS_STATIC_HOST !== "undefined" && IS_STATIC_HOST) {
        return audioLocalHandle(subPath, options);
    }
    try {
        return await apiRequest(`/audio${subPath}`, options);
    } catch (err) {
        if (err && err.isHttpError) throw err;
        return audioLocalHandle(subPath, options);
    }
}

async function loadAudioRevision() {
    try {
        const [caps, subRes, srcRes] = await Promise.all([
            audioRequest("/capabilities"),
            apiRequest("/subjects"),
            audioRequest("/sources"),
        ]);
        AUDIO_STATE.capabilities = caps;
        AUDIO_STATE.sources = srcRes;

        const badge = document.getElementById("audio-engine-badge");
        if (badge) {
            badge.textContent = caps.server_tts_ready
                ? (caps.gemini_script_ready ? "Neural TTS + Gemini AI" : "Neural TTS Ready")
                : "Browser Speech Mode";
        }

        const subs = subRes.subjects || [];
        const optHtml = subs.map(s => `<option value="${s.id}">${escapeHtml(s.name)}</option>`).join("");
        const fSub = document.getElementById("audio-filter-subject");
        if (fSub) {
            const prev = fSub.value;
            fSub.innerHTML = `<option value="">All Subjects</option>${optHtml}`;
            fSub.value = prev;
        }
        const gSub = document.getElementById("audio-gen-subject");
        if (gSub) {
            const prevSub = gSub.value;
            gSub.innerHTML = `<option value="">Select Subject</option>${optHtml}`;
            if (prevSub && subs.some(s => String(s.id) === String(prevSub))) {
                gSub.value = prevSub;
            } else {
                gSub.value = "";
                handleAudioSubjectChange();
            }
        }

        populateAudioVoices();
    } catch (e) {}
    switchAudioSubTab(AUDIO_STATE.activeSubTab || "library");
}

function populateAudioVoices() {
    const langCode = document.getElementById("audio-gen-language")?.value || "en";
    const langs = (AUDIO_STATE.capabilities && AUDIO_STATE.capabilities.languages) || AUDIO_DEFAULT_LANGS;
    const lang = langs.find(l => l.code === langCode) || langs[0];
    const sel = document.getElementById("audio-gen-voice");
    if (!sel || !lang) return;
    sel.innerHTML = lang.voices.map(v => `<option value="${escapeHtml(v.id)}">${escapeHtml(v.label)}</option>`).join("");
}

function switchAudioSubTab(tab) {
    AUDIO_STATE.activeSubTab = tab;
    document.querySelectorAll(".audio-subtab-btn").forEach(btn => {
        if (btn.dataset.audioTab === tab) {
            btn.className = "audio-subtab-btn whitespace-nowrap px-3.5 py-2 rounded-lg text-xs font-bold bg-white text-violet-700 shadow-sm flex items-center gap-1.5 transition";
        } else {
            btn.className = "audio-subtab-btn whitespace-nowrap px-3.5 py-2 rounded-lg text-xs font-semibold text-slate-600 hover:text-slate-900 flex items-center gap-1.5 transition";
        }
    });
    document.querySelectorAll(".audio-panel").forEach(p => p.classList.add("hidden"));
    const target = document.getElementById(`audio-panel-${tab}`);
    if (target) target.classList.remove("hidden");

    if (tab === "library") loadAudioLibrary();
    else if (tab === "recommended") loadAudioRecommendations();
    else if (tab === "recent") loadAudioFiltered("recent");
    else if (tab === "saved") loadAudioFiltered("saved");
    else if (tab === "chapters") loadAudioChapters();
    else if (tab === "history") loadAudioHistory();
}

async function loadAudioRecommendations() {
    const el = document.getElementById("audio-recommended-list");
    if (!el) return;
    el.innerHTML = `<div class="col-span-full py-8 text-center text-xs text-slate-500"><i class="fas fa-spinner fa-spin mr-1"></i> Analyzing your Revision Planner, quizzes, and study history...</div>`;
    try {
        const res = await audioRequest("/recommendations");
        const recs = Array.isArray(res.recommendations) ? res.recommendations : [];
        if (!recs.length) {
            el.innerHTML = `<div class="col-span-full card-soft p-8 rounded-xl text-center text-xs text-slate-500">Add subjects, topics, or study sessions to receive personalised audio revision recommendations.</div>`;
            return;
        }
        el.innerHTML = recs.map(r => {
            const badgeCls = r.priority === "HIGH" ? "bg-rose-100 text-rose-700" : (r.priority === "MEDIUM" ? "bg-amber-100 text-amber-800" : "bg-emerald-100 text-emerald-700");
            return `
                <div class="card-soft p-4 rounded-xl flex flex-col justify-between gap-3">
                    <div class="space-y-1.5 min-w-0">
                        <div class="flex flex-wrap items-center gap-1.5">
                            <span class="px-2 py-0.5 rounded text-[10px] font-bold text-white" style="background:${escapeHtml(r.subject_color || "#2563eb")}">${escapeHtml(r.subject_name)}</span>
                            <span class="px-2 py-0.5 rounded text-[10px] font-bold ${badgeCls}">${escapeHtml(r.priority || "SUGGESTED")}</span>
                            ${r.forgetting_probability_pct !== null && r.forgetting_probability_pct !== undefined ? `<span class="text-[10px] font-semibold text-slate-500">${r.forgetting_probability_pct}% forgetting risk</span>` : ""}
                        </div>
                        <h4 class="font-bold text-sm text-slate-900 truncate">${escapeHtml(r.title)}</h4>
                        <ul class="text-[11px] text-slate-600 space-y-0.5">
                            ${(r.reasons || []).map(x => `<li class="flex items-start gap-1.5"><i class="fas fa-arrow-right text-violet-500 text-[9px] mt-1"></i><span>${escapeHtml(x)}</span></li>`).join("")}
                        </ul>
                    </div>
                    <div class="flex flex-wrap items-center gap-2 pt-2 border-t border-slate-100">
                        ${r.existing_audio_id
                            ? `<button type="button" onclick="playAudioItem(${r.existing_audio_id})" class="px-3 py-1.5 bg-violet-600 hover:bg-violet-700 text-white rounded-lg text-xs font-bold"><i class="fas fa-play mr-1"></i> Listen Now</button>`
                            : ""}
                        <button type="button" onclick="startAudioFromRecommendation(${r.subject_id || "null"}, ${r.topic_id || "null"}, '${escapeHtml(r.suggested_mode || "quick_revision")}')" class="px-3 py-1.5 bg-violet-50 hover:bg-violet-100 text-violet-700 border border-violet-200 rounded-lg text-xs font-bold">
                            <i class="fas fa-wand-magic-sparkles mr-1"></i> Generate ${_audModeLabel(r.suggested_mode)}
                        </button>
                    </div>
                </div>
            `;
        }).join("");
    } catch (err) {
        el.innerHTML = `<div class="col-span-full p-4 rounded-xl bg-rose-50 text-rose-700 text-xs">${escapeHtml(err.message)}</div>`;
    }
}
window.loadAudioRecommendations = loadAudioRecommendations;

function startAudioFromRecommendation(subjectId, topicId, mode) {
    switchAudioSubTab("generate");
    const st = document.getElementById("audio-gen-source-type");
    if (st) {
        st.value = "custom";
        handleAudioSourceTypeChange();
    }
    const modeSel = document.getElementById("audio-gen-mode");
    if (modeSel && mode) modeSel.value = mode;
    const subSel = document.getElementById("audio-gen-subject");
    if (subSel && subjectId) {
        subSel.value = String(subjectId);
        handleAudioSubjectChange(topicId || null);
    }
}
window.startAudioFromRecommendation = startAudioFromRecommendation;

function _setAudioChapterStatus(html, tone = "muted") {
    const el = document.getElementById("audio-gen-chapter-status");
    if (!el) return;
    if (!html) {
        el.innerHTML = "";
        el.classList.add("hidden");
        return;
    }
    const cls = tone === "error"
        ? "mt-1 text-[11px] text-rose-600 flex flex-wrap items-center gap-1.5"
        : tone === "loading"
        ? "mt-1 text-[11px] text-blue-600 flex items-center gap-1.5"
        : "mt-1 text-[11px] text-slate-500 flex items-center gap-1.5";
    el.className = cls;
    el.innerHTML = html;
    el.classList.remove("hidden");
}

async function handleAudioSubjectChange(preselectTopicId = null) {
    const subEl = document.getElementById("audio-gen-subject");
    const chEl = document.getElementById("audio-gen-chapter");
    if (!chEl) return;

    const subjectId = subEl && subEl.value ? parseInt(subEl.value, 10) : null;
    const reqId = ++AUDIO_STATE.chapterReqSeq;
    AUDIO_STATE.chaptersForSubject = [];

    // Immediately clear previous chapter selection whenever subject changes
    chEl.value = "";
    chEl.disabled = true;

    if (!subjectId) {
        chEl.innerHTML = `<option value="">Select Chapter / Unit</option>`;
        _setAudioChapterStatus("");
        return;
    }

    chEl.innerHTML = `<option value="">Loading chapters...</option>`;
    _setAudioChapterStatus(`<i class="fas fa-spinner fa-spin"></i> Loading chapters...`, "loading");

    try {
        const res = await apiRequest(`/subjects/${subjectId}/chapters`);
        if (reqId !== AUDIO_STATE.chapterReqSeq) return; // Stale response guard

        const chapters = Array.isArray(res.chapters) ? res.chapters : [];
        AUDIO_STATE.chaptersForSubject = chapters;

        if (!chapters.length) {
            chEl.innerHTML = `<option value="">No chapters available for this subject</option>`;
            chEl.disabled = true;
            _setAudioChapterStatus(`<i class="fas fa-info-circle"></i> No chapters available for this subject.`);
            return;
        }

        chEl.innerHTML = `<option value="">Select Chapter / Unit</option>` +
            chapters.map(c => `<option value="${c.id}" data-title="${escapeHtml(c.title)}">${escapeHtml(c.title)}</option>`).join("");
        chEl.disabled = false;
        _setAudioChapterStatus("");

        if (preselectTopicId && chapters.some(c => String(c.id) === String(preselectTopicId))) {
            chEl.value = String(preselectTopicId);
            handleAudioChapterChange();
        }
    } catch (err) {
        if (reqId !== AUDIO_STATE.chapterReqSeq) return;
        chEl.innerHTML = `<option value="">Unable to load chapters</option>`;
        chEl.disabled = true;
        _setAudioChapterStatus(
            `<i class="fas fa-exclamation-circle"></i> Unable to load data. Please try again. ` +
            `<button type="button" onclick="handleAudioSubjectChange()" class="underline font-bold text-rose-700 hover:text-rose-900">Retry</button>`,
            "error"
        );
    }
}
window.handleAudioSubjectChange = handleAudioSubjectChange;

function handleAudioChapterChange() {
    const chEl = document.getElementById("audio-gen-chapter");
    const titleEl = document.getElementById("audio-gen-title");
    if (!chEl || !chEl.selectedOptions.length) return;
    const opt = chEl.selectedOptions[0];
    if (titleEl && opt.value && !titleEl.value.trim()) {
        titleEl.value = opt.dataset.title || opt.textContent.trim();
    }
}
window.handleAudioChapterChange = handleAudioChapterChange;

function handleAudioSourceTypeChange() {
    const t = document.getElementById("audio-gen-source-type")?.value || "custom";
    const pickerWrap = document.getElementById("audio-gen-source-picker-wrap");
    const picker = document.getElementById("audio-gen-source-id");
    if (t === "custom") {
        if (pickerWrap) pickerWrap.classList.add("hidden");
        return;
    }
    if (pickerWrap) pickerWrap.classList.remove("hidden");

    let list = [];
    if (t === "document") list = (AUDIO_STATE.sources.documents || []).map(d => ({ id: d.id, label: d.original_filename, sub: d.subject_id, topic: d.topic_id || "" }));
    else if (t === "memory") list = (AUDIO_STATE.sources.memories || []).map(m => ({ id: m.id, label: m.title, sub: m.subject_id, topic: m.topic_id || "" }));
    else if (t === "topic") list = (AUDIO_STATE.sources.topics || []).map(x => ({ id: x.id, label: x.title, sub: x.subject_id, topic: x.id }));

    if (picker) {
        picker.innerHTML = list.length
            ? list.map(i => `<option value="${i.id}" data-sub="${i.sub || ""}" data-topic="${i.topic || ""}">${escapeHtml(i.label)}</option>`).join("")
            : `<option value="">No items available yet</option>`;
        handleAudioSourceItemSelect();
    }
}

function handleAudioSourceItemSelect() {
    const picker = document.getElementById("audio-gen-source-id");
    if (!picker || !picker.selectedOptions.length) return;
    const opt = picker.selectedOptions[0];
    const titleEl = document.getElementById("audio-gen-title");
    const subEl = document.getElementById("audio-gen-subject");
    if (titleEl && opt.value) titleEl.value = opt.textContent.replace(/\.[^/.]+$/, "").replace(/_/g, " ").trim();
    if (subEl && opt.dataset.sub) {
        subEl.value = opt.dataset.sub;
        handleAudioSubjectChange(opt.dataset.topic || null);
    }
}

function _renderAudioCard(item) {
    const pct = item.duration_seconds > 0 ? Math.min(100, Math.round((item.last_position_seconds / item.duration_seconds) * 100)) : 0;
    const resumeLbl = item.last_position_seconds > 3 ? `Resume (${_audFmtTime(item.last_position_seconds)})` : "Play";
    const langBadge = item.language === "hi" ? "HI" : "EN";
    return `
        <div class="card-soft p-4 rounded-xl flex flex-col justify-between gap-3">
            <div class="space-y-2 min-w-0">
                <div class="flex items-start justify-between gap-2">
                    <div class="flex flex-wrap items-center gap-1.5 min-w-0">
                        <span class="px-2 py-0.5 rounded text-[10px] font-bold ${_audModeColor(item.revision_mode)}">${_audModeLabel(item.revision_mode)}</span>
                        <span class="px-2 py-0.5 rounded text-[10px] font-bold bg-slate-100 text-slate-700">${langBadge}</span>
                        <span class="px-2 py-0.5 rounded text-[10px] font-semibold text-white truncate max-w-[140px]" style="background:${escapeHtml(item.subject_color || "#2563eb")}">${escapeHtml(item.subject_name || "General")}</span>
                    </div>
                    <button type="button" onclick="toggleAudioSave(${item.id})" class="text-sm ${item.is_saved ? "text-amber-500" : "text-slate-300 hover:text-amber-500"} transition shrink-0" title="${item.is_saved ? "Remove from Saved" : "Save Audio"}">
                        <i class="${item.is_saved ? "fas" : "far"} fa-bookmark"></i>
                    </button>
                </div>
                <h4 class="font-bold text-sm text-slate-900 leading-snug break-words">${escapeHtml(item.title)}</h4>
                <div class="text-[11px] text-slate-500 flex flex-wrap items-center gap-x-3 gap-y-1">
                    ${item.chapter_title ? `<span><i class="fas fa-book mr-1"></i>${escapeHtml(item.chapter_title)}</span>` : ""}
                    <span><i class="fas fa-clock mr-1"></i>${_audFmtTime(item.duration_seconds)}</span>
                    <span><i class="fas fa-microchip mr-1"></i>${escapeHtml(item.tts_provider)}</span>
                </div>
                <div class="w-full h-1.5 bg-slate-100 rounded-full overflow-hidden">
                    <div class="h-full bg-gradient-to-r from-violet-500 to-blue-500 rounded-full" style="width:${pct}%"></div>
                </div>
            </div>
            <div class="flex flex-wrap items-center gap-2 pt-2 border-t border-slate-100">
                <button type="button" onclick="playAudioItem(${item.id})" class="flex-1 sm:flex-none px-3.5 py-2 bg-violet-600 hover:bg-violet-700 text-white rounded-lg text-xs font-bold flex items-center justify-center gap-1.5">
                    <i class="fas fa-play text-[10px]"></i> ${resumeLbl}
                </button>
                <button type="button" onclick="openAudioDetail(${item.id})" class="px-3 py-2 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-lg text-xs font-semibold">
                    <i class="fas fa-align-left mr-1"></i> Script
                </button>
                <button type="button" onclick="regenerateAudioItem(${item.id})" title="Regenerate" class="w-8 h-8 rounded-lg hover:bg-blue-50 text-slate-400 hover:text-blue-600 flex items-center justify-center">
                    <i class="fas fa-sync-alt text-xs"></i>
                </button>
                <button type="button" onclick="deleteAudioItem(${item.id})" title="Delete" class="w-8 h-8 rounded-lg hover:bg-rose-50 text-slate-400 hover:text-rose-600 flex items-center justify-center">
                    <i class="fas fa-trash text-xs"></i>
                </button>
            </div>
        </div>`;
}

function _renderAudioEmpty(el, icon, title, desc) {
    if (!el) return;
    el.innerHTML = `
        <div class="col-span-full card-soft p-8 rounded-2xl text-center space-y-2">
            <i class="fas ${icon} text-3xl text-violet-300"></i>
            <h4 class="font-bold text-slate-800 text-sm">${escapeHtml(title)}</h4>
            <p class="text-xs text-slate-500 max-w-md mx-auto">${escapeHtml(desc)}</p>
        </div>`;
}

async function loadAudioLibrary() {
    const q = encodeURIComponent(document.getElementById("audio-filter-search")?.value || "");
    const sub = encodeURIComponent(document.getElementById("audio-filter-subject")?.value || "");
    const mode = encodeURIComponent(document.getElementById("audio-filter-mode")?.value || "");
    const lang = encodeURIComponent(document.getElementById("audio-filter-lang")?.value || "");
    try {
        const res = await audioRequest(`/library?search=${q}&subject_id=${sub}&revision_mode=${mode}&language=${lang}`);
        AUDIO_STATE.items = res.items || [];
        const st = res.stats || {};
        const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
        set("audio-stat-total", st.total_audio || 0);
        set("audio-stat-saved", st.saved_count || 0);
        set("audio-stat-duration", `${Math.max(0, Math.round((st.total_duration_seconds || 0) / 60))}m`);
        set("audio-stat-plays", st.total_plays || 0);

        const list = document.getElementById("audio-library-list");
        if (!AUDIO_STATE.items.length) {
            _renderAudioEmpty(list, "fa-headphones", "Your audio library is empty", "Switch to 'Generate AI Revision' to turn your notes, PDFs, or chapters into natural English or Hindi audio.");
        } else if (list) {
            list.innerHTML = AUDIO_STATE.items.map(_renderAudioCard).join("");
        }
    } catch (e) {
        showToast("Failed to load audio library: " + e.message, "error");
    }
}

async function loadAudioFiltered(kind) {
    const qs = kind === "saved" ? "saved_only=true" : "recent_only=true";
    const container = document.getElementById(kind === "saved" ? "audio-saved-list" : "audio-recent-list");
    try {
        const res = await audioRequest(`/library?${qs}`);
        const items = res.items || [];
        if (!items.length) {
            _renderAudioEmpty(
                container,
                kind === "saved" ? "fa-bookmark" : "fa-clock-rotate-left",
                kind === "saved" ? "No saved audio yet" : "No recently played audio",
                kind === "saved" ? "Tap the bookmark icon on any lesson to pin it here." : "Play any audio lesson and your progress will appear here."
            );
        } else if (container) {
            container.innerHTML = items.map(_renderAudioCard).join("");
        }
    } catch (e) {}
}

async function loadAudioChapters() {
    const container = document.getElementById("audio-chapters-list");
    try {
        const res = await audioRequest("/chapters");
        const chapters = res.chapters || [];
        if (!chapters.length) {
            _renderAudioEmpty(container, "fa-book-open", "No chapters organized yet", "Generate audio revisions tagged with a chapter name to group them here.");
            return;
        }
        if (container) {
            container.innerHTML = chapters.map(ch => `
                <div class="card-soft p-4 rounded-xl space-y-3">
                    <div class="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-slate-100">
                        <div class="flex items-center gap-2 min-w-0">
                            <span class="w-3 h-3 rounded-full shrink-0" style="background:${escapeHtml(ch.subject_color || "#2563eb")}"></span>
                            <h4 class="font-bold text-sm text-slate-900 truncate">${escapeHtml(ch.chapter_title)}</h4>
                            <span class="text-xs text-slate-500">• ${escapeHtml(ch.subject_name)}</span>
                        </div>
                        <span class="text-[11px] font-semibold text-slate-500">${ch.items.length} lesson(s)</span>
                    </div>
                    <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
                        ${ch.items.map(_renderAudioCard).join("")}
                    </div>
                </div>`).join("");
        }
    } catch (e) {}
}

async function loadAudioHistory() {
    const tbody = document.getElementById("audio-history-tbody");
    if (!tbody) return;
    try {
        const res = await audioRequest("/history");
        const rows = res.history || [];
        if (!rows.length) {
            tbody.innerHTML = `<tr><td colspan="6" class="py-8 text-center text-xs text-slate-500">No listening history yet.</td></tr>`;
            return;
        }
        tbody.innerHTML = rows.map(h => `
            <tr class="border-b border-slate-100 text-xs hover:bg-slate-50">
                <td class="py-2.5 px-4 font-semibold text-slate-900">${escapeHtml(h.title)}</td>
                <td class="py-2.5 px-4"><span class="px-2 py-0.5 rounded text-[10px] font-bold ${_audModeColor(h.revision_mode)}">${_audModeLabel(h.revision_mode)}</span></td>
                <td class="py-2.5 px-4 font-mono">${_audFmtTime(h.position_seconds)} / ${_audFmtTime(h.duration_seconds)}</td>
                <td class="py-2.5 px-4">${h.playback_speed}x</td>
                <td class="py-2.5 px-4 text-slate-500">${escapeHtml((h.played_at || "").slice(0, 16).replace("T", " "))}</td>
                <td class="py-2.5 px-4"><button type="button" onclick="playAudioItem(${h.audio_id})" class="text-violet-600 hover:text-violet-800 font-bold">Resume</button></td>
            </tr>`).join("");
    } catch (e) {}
}

function _setGenProgress(label, pct, tone = "progress") {
    const box = document.getElementById("audio-gen-progress-box");
    const lbl = document.getElementById("audio-gen-progress-label");
    const pctEl = document.getElementById("audio-gen-progress-pct");
    const bar = document.getElementById("audio-gen-progress-bar");
    if (!box) return;
    box.classList.remove("hidden");
    const icon = tone === "done"
        ? `<i class="fas fa-check-circle text-emerald-600 mr-1.5"></i>`
        : tone === "error"
        ? `<i class="fas fa-exclamation-circle text-rose-600 mr-1.5"></i>`
        : tone === "partial"
        ? `<i class="fas fa-exclamation-triangle text-amber-600 mr-1.5"></i>`
        : `<i class="fas fa-spinner fa-spin mr-1.5"></i>`;
    if (lbl) lbl.innerHTML = `${icon}${escapeHtml(label)}`;
    if (pctEl) pctEl.textContent = `${pct}%`;
    if (bar) {
        bar.style.width = `${pct}%`;
        bar.className = tone === "done"
            ? "h-1.5 rounded-full bg-emerald-500 transition-all duration-500"
            : tone === "error"
            ? "h-1.5 rounded-full bg-rose-500 transition-all duration-500"
            : tone === "partial"
            ? "h-1.5 rounded-full bg-amber-500 transition-all duration-500"
            : "h-1.5 rounded-full bg-gradient-to-r from-violet-600 to-blue-600 transition-all duration-500";
    }
}

async function handleGenerateAudio(e) {
    e.preventDefault();
    const btn = document.getElementById("audio-gen-submit-btn");
    const origHtml = btn ? btn.innerHTML : "";
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = `<i class="fas fa-spinner fa-spin"></i> Generating...`;
    }
    if (AUDIO_STATE.progressTimer) clearInterval(AUDIO_STATE.progressTimer);
    let stepIdx = 0;
    const stages = [
        ["Preparing study material...", 20],
        ["Processing educational content & sections...", 48],
        ["Generating natural AI audio...", 75],
    ];
    _setGenProgress(stages[0][0], stages[0][1], "progress");
    AUDIO_STATE.progressTimer = setInterval(() => {
        if (stepIdx < stages.length - 1) {
            stepIdx++;
            _setGenProgress(stages[stepIdx][0], stages[stepIdx][1], "progress");
        }
    }, 2200);
    try {
        const sourceType = document.getElementById("audio-gen-source-type").value;
        const sourceId = sourceType === "custom" ? null : (parseInt(document.getElementById("audio-gen-source-id").value, 10) || null);
        const subjectId = parseInt(document.getElementById("audio-gen-subject").value, 10) || null;
        const chEl = document.getElementById("audio-gen-chapter");
        const chapterId = chEl && chEl.value ? (parseInt(chEl.value, 10) || null) : null;
        const chapterTitle = chEl && chEl.value && chEl.selectedOptions.length
            ? (chEl.selectedOptions[0].dataset.title || chEl.selectedOptions[0].textContent.trim())
            : "";

        if (sourceType === "custom" && !subjectId) {
            clearInterval(AUDIO_STATE.progressTimer);
            _setGenProgress("Please select a Subject first.", 0, "error");
            showToast("Please select a Subject first.", "warning");
            return;
        }
        if (sourceType === "custom" && AUDIO_STATE.chaptersForSubject.length > 0 && !chapterId) {
            clearInterval(AUDIO_STATE.progressTimer);
            _setGenProgress("Please select a Chapter / Unit for this subject.", 0, "error");
            showToast("Please select a Chapter / Unit for this subject.", "warning");
            return;
        }
        if (chapterId && !AUDIO_STATE.chaptersForSubject.some(c => Number(c.id) === chapterId)) {
            clearInterval(AUDIO_STATE.progressTimer);
            _setGenProgress("Selected chapter does not belong to the selected subject.", 0, "error");
            showToast("Selected chapter does not belong to the selected subject.", "error");
            return;
        }

        const res = await audioRequest("/generate", {
            method: "POST",
            body: JSON.stringify({
                source_type: sourceType,
                source_id: sourceId,
                title: document.getElementById("audio-gen-title").value.trim(),
                chapter_title: chapterTitle,
                subject_id: subjectId,
                topic_id: chapterId,
                chapter_id: chapterId,
                revision_mode: document.getElementById("audio-gen-mode").value,
                duration_tier: document.getElementById("audio-gen-duration").value,
                language: document.getElementById("audio-gen-language").value,
                voice_name: document.getElementById("audio-gen-voice").value,
                force_regenerate: document.getElementById("audio-gen-force").checked,
            }),
        });
        clearInterval(AUDIO_STATE.progressTimer);
        if (res.status === "partial") {
            _setGenProgress(res.message || "Partial generation completed.", 70, "partial");
            showToast(res.message, "warning");
        } else if (res.status === "failed") {
            _setGenProgress(res.message || "Audio generation failed.", 100, "error");
            showToast(res.message, "error");
        } else {
            _setGenProgress(res.reused ? "Reused existing identical audio lesson." : "Audio generation completed!", 100, "done");
            showToast(res.message || "Audio revision ready!", res.reused ? "info" : "success");
        }
        switchAudioSubTab("library");
        if (res.audio && res.audio.id) playAudioItem(res.audio.id);
    } catch (err) {
        clearInterval(AUDIO_STATE.progressTimer);
        _setGenProgress(err.message || "Audio generation failed.", 100, "error");
        showToast(err.message || "Could not generate audio revision.", "error");
    } finally {
        if (AUDIO_STATE.progressTimer) {
            clearInterval(AUDIO_STATE.progressTimer);
            AUDIO_STATE.progressTimer = null;
        }
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = origHtml;
        }
    }
}

async function toggleAudioSave(id) {
    try {
        const res = await audioRequest(`/${id}/save`, { method: "POST", body: JSON.stringify({}) });
        showToast(res.is_saved ? "Saved to your audio bookmarks." : "Removed from saved audio.", "info");
        switchAudioSubTab(AUDIO_STATE.activeSubTab);
    } catch (err) {
        showToast(err.message, "error");
    }
}

async function regenerateAudioItem(id) {
    try {
        showToast("Regenerating audio revision...", "info");
        await audioRequest(`/${id}/regenerate`, { method: "POST", body: JSON.stringify({}) });
        showToast("Audio revision regenerated!", "success");
        switchAudioSubTab(AUDIO_STATE.activeSubTab);
    } catch (err) {
        showToast(err.message, "error");
    }
}

async function deleteAudioItem(id) {
    if (!confirm("Delete this audio revision and its bookmarks from your workspace?")) return;
    try {
        await audioRequest(`/${id}`, { method: "DELETE" });
        if (AUDIO_STATE.current && AUDIO_STATE.current.id === id) closeAudioPlayer();
        showToast("Audio revision deleted.", "info");
        switchAudioSubTab(AUDIO_STATE.activeSubTab);
    } catch (err) {
        showToast(err.message, "error");
    }
}

// -------------------------------------------------------------------------
// PERSISTENT AUDIO PLAYER (MP3 Stream Blob + Browser Web Speech Fallback)
// -------------------------------------------------------------------------
function _updateMediaSession(item) {
    if (!("mediaSession" in navigator) || !item) return;
    try {
        const iconUrl = window.location.pathname.includes("/AI-digital-memory-/")
            ? "./static/media/icon-192.png"
            : "/static/media/icon-192.png";
        navigator.mediaSession.metadata = new MediaMetadata({
            title: item.title,
            artist: `${item.subject_name || "Study"} • ${_audModeLabel(item.revision_mode)}`,
            album: "AI Digital Memory Audio Revision",
            artwork: [{ src: iconUrl, sizes: "192x192", type: "image/png" }],
        });
        navigator.mediaSession.setActionHandler("play", () => toggleAudioPlayPause());
        navigator.mediaSession.setActionHandler("pause", () => toggleAudioPlayPause());
        navigator.mediaSession.setActionHandler("seekbackward", () => skipAudio(-15));
        navigator.mediaSession.setActionHandler("seekforward", () => skipAudio(15));
    } catch (e) {}
}

function _setPlayBtnIcon(isPlaying) {
    const btn = document.getElementById("ap-play-btn");
    if (btn) btn.innerHTML = `<i class="fas fa-${isPlaying ? "pause" : "play"} text-sm"></i>`;
}

function _saveProgressThrottled(force = false, logHistory = false, completed = false) {
    const cur = AUDIO_STATE.current;
    if (!cur) return;
    const now = Date.now();
    if (!force && now - AUDIO_STATE.lastProgressSentAt < 6000) return;
    AUDIO_STATE.lastProgressSentAt = now;
    const pos = AUDIO_STATE.usingBrowserTts
        ? AUDIO_STATE.speechElapsed
        : (AUDIO_STATE.audioEl ? AUDIO_STATE.audioEl.currentTime : 0);
    const speed = parseFloat(document.getElementById("ap-speed")?.value || "1") || 1;
    audioRequest(`/${cur.id}/progress`, {
        method: "POST",
        body: JSON.stringify({ position_seconds: pos, playback_speed: speed, completed, log_history: logHistory }),
    }).catch(() => {});
}

function _updatePlayerStatusPill(status) {
    const pill = document.getElementById("ap-status-pill");
    if (!pill) return;
    if (status === "completed") {
        pill.className = "shrink-0 px-1.5 py-0.5 rounded text-[9px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-500/30";
        pill.textContent = "Ready";
    } else if (status === "partial") {
        pill.className = "shrink-0 px-1.5 py-0.5 rounded text-[9px] font-bold bg-amber-500/20 text-amber-300 border border-amber-500/30";
        pill.textContent = "Partial";
    } else if (status === "failed") {
        pill.className = "shrink-0 px-1.5 py-0.5 rounded text-[9px] font-bold bg-rose-500/20 text-rose-300 border border-rose-500/30";
        pill.textContent = "Failed";
    } else {
        pill.className = "shrink-0 px-1.5 py-0.5 rounded text-[9px] font-bold bg-sky-500/20 text-sky-300 border border-sky-500/30";
        pill.textContent = "Speech";
    }
    pill.classList.remove("hidden");
}

function _updateSegmentBar(item, segIdx) {
    const bar = document.getElementById("ap-segment-bar");
    const lbl = document.getElementById("ap-segment-label");
    const segs = Array.isArray(item?.segments) ? item.segments : [];
    if (!bar || !lbl) return;
    if (segs.length <= 1) {
        bar.classList.add("hidden");
        return;
    }
    const seg = segs[segIdx] || segs[0];
    lbl.textContent = `Section ${segIdx + 1}/${segs.length}: ${seg.section_title || ""}`;
    bar.classList.remove("hidden");
}

function playAdjacentSegment(delta) {
    const cur = AUDIO_STATE.current;
    const segs = Array.isArray(cur?.segments) ? cur.segments : [];
    if (segs.length <= 1) return;
    const nextIdx = AUDIO_STATE.currentSegmentIndex + delta;
    if (nextIdx < 0 || nextIdx >= segs.length) return;
    playAudioItem(cur.id, 0, nextIdx);
}
window.playAdjacentSegment = playAdjacentSegment;

function restartAudioPlayer() {
    if (!AUDIO_STATE.current) return;
    if (AUDIO_STATE.usingBrowserTts) {
        playAudioItem(AUDIO_STATE.current.id, 0, AUDIO_STATE.currentSegmentIndex);
        return;
    }
    if (AUDIO_STATE.audioEl) {
        AUDIO_STATE.audioEl.currentTime = 0;
        AUDIO_STATE.audioEl.play().catch(() => {});
        _setPlayBtnIcon(true);
    }
}
window.restartAudioPlayer = restartAudioPlayer;

function setAudioVolume(val) {
    const v = Math.max(0, Math.min(1, parseFloat(val)));
    AUDIO_STATE.volume = v;
    AUDIO_STATE.isMuted = v === 0;
    if (AUDIO_STATE.audioEl) {
        AUDIO_STATE.audioEl.volume = v;
        AUDIO_STATE.audioEl.muted = AUDIO_STATE.isMuted;
    }
    const btn = document.getElementById("ap-mute-btn");
    if (btn) btn.innerHTML = `<i class="fas fa-${v === 0 ? "volume-mute text-rose-400" : (v < 0.5 ? "volume-down" : "volume-up")}"></i>`;
}
window.setAudioVolume = setAudioVolume;

function toggleAudioMute() {
    AUDIO_STATE.isMuted = !AUDIO_STATE.isMuted;
    if (AUDIO_STATE.audioEl) AUDIO_STATE.audioEl.muted = AUDIO_STATE.isMuted;
    const volSlider = document.getElementById("ap-volume");
    const btn = document.getElementById("ap-mute-btn");
    if (volSlider) volSlider.value = AUDIO_STATE.isMuted ? "0" : String(AUDIO_STATE.volume || 1);
    if (btn) btn.innerHTML = `<i class="fas fa-${AUDIO_STATE.isMuted ? "volume-mute text-rose-400" : "volume-up"}"></i>`;
}
window.toggleAudioMute = toggleAudioMute;

async function playAudioItem(id, seekTo = null, segmentIndex = 0) {
    stopAudioPlayer(true);
    try {
        const res = await audioRequest(`/${id}`);
        const item = res.audio;
        AUDIO_STATE.current = item;
        const segs = Array.isArray(item.segments) ? item.segments : [];
        const safeIdx = segs.length ? Math.max(0, Math.min(segs.length - 1, segmentIndex || 0)) : 0;
        AUDIO_STATE.currentSegmentIndex = safeIdx;
        const activeSeg = segs.length ? segs[safeIdx] : null;

        const dock = document.getElementById("audio-player-dock");
        if (dock) dock.classList.remove("hidden");
        const titleEl = document.getElementById("ap-title");
        const metaEl = document.getElementById("ap-meta");
        if (titleEl) titleEl.textContent = item.title;
        if (metaEl) metaEl.textContent = `${item.subject_name || "General"} • ${_audModeLabel(item.revision_mode)} • ${_audLangLabel(item.language)}`;
        _updatePlayerStatusPill(item.generation_status || (item.has_audio_file ? "completed" : "browser-tts"));
        _updateSegmentBar(item, safeIdx);
        const speedSel = document.getElementById("ap-speed");
        if (speedSel) speedSel.value = String(item.playback_speed || 1);
        _updateMediaSession(item);

        const startPos = seekTo !== null ? seekTo : (activeSeg ? (activeSeg.last_position_seconds || 0) : (item.last_position_seconds || 0));
        const streamUrl = activeSeg && activeSeg.has_audio_file
            ? `${API_BASE}/audio/${item.id}/segments/${activeSeg.id}/stream`
            : `${API_BASE}/audio/${item.id}/stream`;
        const canStreamMp3 = ((activeSeg && activeSeg.has_audio_file) || item.has_audio_file) && !(typeof IS_STATIC_HOST !== "undefined" && IS_STATIC_HOST);

        if (canStreamMp3) {
            AUDIO_STATE.usingBrowserTts = false;
            const resp = await fetch(streamUrl, {
                headers: state.token ? { Authorization: `Bearer ${state.token}` } : {},
            });
            if (!resp.ok) throw new Error("Could not stream audio file.");
            const blob = await resp.blob();
            AUDIO_STATE.blobUrl = URL.createObjectURL(blob);
            const audio = new Audio(AUDIO_STATE.blobUrl);
            audio.playbackRate = parseFloat(speedSel?.value || "1") || 1;
            audio.volume = AUDIO_STATE.isMuted ? 0 : (AUDIO_STATE.volume ?? 1);
            audio.muted = AUDIO_STATE.isMuted;
            AUDIO_STATE.audioEl = audio;

            const estDur = activeSeg ? activeSeg.duration_seconds : item.duration_seconds;
            audio.addEventListener("loadedmetadata", () => {
                if (startPos > 0 && startPos < (audio.duration - 2)) audio.currentTime = startPos;
                const totalEl = document.getElementById("ap-total-time");
                if (totalEl) totalEl.textContent = _audFmtTime(audio.duration || estDur);
            });
            audio.addEventListener("timeupdate", () => {
                const dur = audio.duration || estDur || 1;
                const pct = Math.min(100, Math.round((audio.currentTime / dur) * 100));
                const seek = document.getElementById("ap-seek");
                if (seek) seek.value = String(pct);
                const curEl = document.getElementById("ap-cur-time");
                if (curEl) curEl.textContent = _audFmtTime(audio.currentTime);
                _saveProgressThrottled(false, false, false);
            });
            audio.addEventListener("ended", () => {
                _setPlayBtnIcon(false);
                _saveProgressThrottled(true, true, true);
                // Auto-advance seamlessly to next ready segment in multi-segment lessons
                if (segs.length > 1 && safeIdx + 1 < segs.length) {
                    const nextIdx = segs.findIndex((s, i) => i > safeIdx && s.has_audio_file);
                    if (nextIdx !== -1) {
                        playAudioItem(item.id, 0, nextIdx);
                    }
                }
            });
            await audio.play();
            _setPlayBtnIcon(true);
            _saveProgressThrottled(true, true, false);
        } else {
            // Genuine Browser Web Speech API fallback (static GitHub Pages / offline)
            AUDIO_STATE.usingBrowserTts = true;
            if (!("speechSynthesis" in window)) {
                showToast("Speech playback is not supported in this browser.", "warning");
                return;
            }
            const rawText = activeSeg ? (activeSeg.script_text || item.title) : (item.script_text || item.title);
            const cleanScript = String(rawText).replace(/^(?:Host|Mentor)\s*:\s*/gim, "");
            const utter = new SpeechSynthesisUtterance(cleanScript);
            utter.lang = _audBcp47(item.language);
            utter.rate = parseFloat(speedSel?.value || "1") || 1;
            utter.volume = AUDIO_STATE.isMuted ? 0 : (AUDIO_STATE.volume ?? 1);
            AUDIO_STATE.speechElapsed = startPos || 0;
            AUDIO_STATE.speechPlaying = true;
            AUDIO_STATE.speechPaused = false;
            const est = (activeSeg ? activeSeg.duration_seconds : item.duration_seconds) || 60;
            const totalEl = document.getElementById("ap-total-time");
            if (totalEl) totalEl.textContent = _audFmtTime(est);

            utter.onend = () => {
                AUDIO_STATE.speechPlaying = false;
                clearInterval(AUDIO_STATE.speechTimer);
                _setPlayBtnIcon(false);
                _saveProgressThrottled(true, true, true);
            };
            window.speechSynthesis.cancel();
            window.speechSynthesis.speak(utter);
            _setPlayBtnIcon(true);
            _saveProgressThrottled(true, true, false);
            AUDIO_STATE.speechTimer = setInterval(() => {
                if (AUDIO_STATE.speechPlaying && !AUDIO_STATE.speechPaused) {
                    AUDIO_STATE.speechElapsed = Math.min(est, AUDIO_STATE.speechElapsed + 1);
                    const curEl = document.getElementById("ap-cur-time");
                    if (curEl) curEl.textContent = _audFmtTime(AUDIO_STATE.speechElapsed);
                    const seek = document.getElementById("ap-seek");
                    if (seek) seek.value = String(Math.round((AUDIO_STATE.speechElapsed / est) * 100));
                }
            }, 1000);
        }
    } catch (err) {
        showToast("Playback error: " + err.message, "error");
    }
}

function toggleAudioPlayPause() {
    if (!AUDIO_STATE.current) return;
    if (AUDIO_STATE.usingBrowserTts && "speechSynthesis" in window) {
        if (AUDIO_STATE.speechPlaying && !AUDIO_STATE.speechPaused) {
            window.speechSynthesis.pause();
            AUDIO_STATE.speechPaused = true;
            _setPlayBtnIcon(false);
            _saveProgressThrottled(true, false, false);
        } else if (AUDIO_STATE.speechPaused) {
            window.speechSynthesis.resume();
            AUDIO_STATE.speechPaused = false;
            _setPlayBtnIcon(true);
        } else {
            playAudioItem(AUDIO_STATE.current.id, AUDIO_STATE.speechElapsed);
        }
        return;
    }
    const audio = AUDIO_STATE.audioEl;
    if (!audio) return;
    if (audio.paused) {
        audio.play();
        _setPlayBtnIcon(true);
    } else {
        audio.pause();
        _setPlayBtnIcon(false);
        _saveProgressThrottled(true, false, false);
    }
}

function stopAudioPlayer(silent = false) {
    if (!silent) _saveProgressThrottled(true, false, false);
    if (AUDIO_STATE.audioEl) {
        try { AUDIO_STATE.audioEl.pause(); } catch (e) {}
        AUDIO_STATE.audioEl = null;
    }
    if (AUDIO_STATE.blobUrl) {
        try { URL.revokeObjectURL(AUDIO_STATE.blobUrl); } catch (e) {}
        AUDIO_STATE.blobUrl = null;
    }
    if ("speechSynthesis" in window) {
        try { window.speechSynthesis.cancel(); } catch (e) {}
    }
    if (AUDIO_STATE.speechTimer) {
        clearInterval(AUDIO_STATE.speechTimer);
        AUDIO_STATE.speechTimer = null;
    }
    AUDIO_STATE.speechPlaying = false;
    AUDIO_STATE.speechPaused = false;
    _setPlayBtnIcon(false);
}

function closeAudioPlayer() {
    stopAudioPlayer(false);
    const dock = document.getElementById("audio-player-dock");
    if (dock) dock.classList.add("hidden");
    AUDIO_STATE.current = null;
}

function seekAudioPlayer(pct) {
    const audio = AUDIO_STATE.audioEl;
    if (!audio || !audio.duration) return;
    audio.currentTime = (Number(pct) / 100) * audio.duration;
}

function skipAudio(deltaSec) {
    const audio = AUDIO_STATE.audioEl;
    if (!audio) return;
    audio.currentTime = Math.max(0, Math.min(audio.duration || 0, audio.currentTime + deltaSec));
}

function changeAudioSpeed(val) {
    const speed = parseFloat(val) || 1;
    if (AUDIO_STATE.audioEl) AUDIO_STATE.audioEl.playbackRate = speed;
    _saveProgressThrottled(true, false, false);
}

async function addQuickAudioBookmark() {
    if (!AUDIO_STATE.current) return;
    const pos = AUDIO_STATE.usingBrowserTts
        ? AUDIO_STATE.speechElapsed
        : (AUDIO_STATE.audioEl ? AUDIO_STATE.audioEl.currentTime : 0);
    const label = prompt(`Bookmark label at ${_audFmtTime(pos)}:`, `Key Point (${_audFmtTime(pos)})`);
    if (!label) return;
    try {
        await audioRequest(`/${AUDIO_STATE.current.id}/bookmarks`, {
            method: "POST",
            body: JSON.stringify({ position_seconds: pos, label: label.trim() }),
        });
        showToast("Timestamp bookmark saved!", "success");
    } catch (err) {
        showToast(err.message, "error");
    }
}

function openCurrentAudioDetail() {
    if (AUDIO_STATE.current) openAudioDetail(AUDIO_STATE.current.id);
}

async function openAudioDetail(id) {
    try {
        const res = await audioRequest(`/${id}`);
        const a = res.audio;
        const body = document.getElementById("audio-detail-body");
        if (!body) return;
        const bmHtml = (a.bookmarks || []).length
            ? a.bookmarks.map(b => `
                <div class="flex items-center justify-between gap-2 py-1.5 px-2.5 rounded-lg bg-amber-50 border border-amber-100 text-xs">
                    <button type="button" onclick="closeModal('audio-detail-modal'); playAudioItem(${a.id}, ${b.position_seconds})" class="font-semibold text-amber-800 hover:underline text-left">
                        <i class="fas fa-bookmark mr-1"></i>${_audFmtTime(b.position_seconds)} — ${escapeHtml(b.label)}
                    </button>
                    <button type="button" onclick="deleteAudioBookmark(${b.id}, ${a.id})" class="text-slate-400 hover:text-rose-600"><i class="fas fa-times"></i></button>
                </div>`).join("")
            : `<p class="text-xs text-slate-400">No bookmarks yet. Tap the bookmark icon in the player while listening.</p>`;
        const segs = Array.isArray(a.segments) ? a.segments : [];
        const segHtml = segs.length
            ? `<div class="space-y-2">
                <h4 class="text-xs font-bold uppercase tracking-wider text-slate-500">Chapter Audio Sections (${segs.length})</h4>
                <div class="space-y-1.5 max-h-56 overflow-y-auto pr-1">
                    ${segs.map((s, idx) => `
                        <div class="flex items-center justify-between gap-2 p-2.5 rounded-lg border ${s.status === "failed" ? "bg-rose-50 border-rose-200" : "bg-slate-50 border-slate-200"} text-xs">
                            <div class="min-w-0">
                                <div class="font-semibold text-slate-900 truncate">${escapeHtml(s.section_title)}</div>
                                <div class="text-[10px] ${s.status === "failed" ? "text-rose-600" : "text-slate-500"}">
                                    ${s.status === "failed" ? `Failed: ${escapeHtml(s.error_message || "TTS error")}` : `${_audFmtTime(s.duration_seconds)} • ${escapeHtml(s.tts_provider)}`}
                                </div>
                            </div>
                            <div class="flex items-center gap-1 shrink-0">
                                ${s.status === "failed"
                                    ? `<button type="button" onclick="retryAudioSegment(${a.id}, ${s.id})" class="px-2.5 py-1 rounded bg-rose-600 hover:bg-rose-700 text-white text-[10px] font-bold">Retry</button>`
                                    : `<button type="button" onclick="closeModal('audio-detail-modal'); playAudioItem(${a.id}, 0, ${idx})" class="px-2.5 py-1 rounded bg-violet-600 hover:bg-violet-700 text-white text-[10px] font-bold"><i class="fas fa-play mr-1"></i>Play</button>`}
                            </div>
                        </div>`).join("")}
                </div>
            </div>`
            : "";

        body.innerHTML = `
            <div class="space-y-1 pr-6">
                <div class="flex flex-wrap gap-1.5">
                    <span class="px-2 py-0.5 rounded text-[10px] font-bold ${_audModeColor(a.revision_mode)}">${_audModeLabel(a.revision_mode)}</span>
                    <span class="px-2 py-0.5 rounded text-[10px] font-bold bg-slate-100 text-slate-700">${escapeHtml(_audLangLabel(a.language))}</span>
                    <span class="px-2 py-0.5 rounded text-[10px] font-semibold bg-blue-50 text-blue-700">${escapeHtml(a.tts_provider)}</span>
                    <span class="px-2 py-0.5 rounded text-[10px] font-bold ${a.generation_status === "partial" ? "bg-amber-100 text-amber-800" : a.generation_status === "failed" ? "bg-rose-100 text-rose-700" : "bg-emerald-100 text-emerald-700"}">${escapeHtml(a.generation_status || "ready")}</span>
                </div>
                <h3 class="text-lg font-extrabold text-slate-900">${escapeHtml(a.title)}</h3>
                <p class="text-xs text-slate-500">${escapeHtml(a.subject_name || "General")} • ${escapeHtml(a.chapter_title || "General")} • ${_audFmtTime(a.duration_seconds)}</p>
            </div>
            ${segHtml}
            <div class="space-y-2">
                <h4 class="text-xs font-bold uppercase tracking-wider text-slate-500">Bookmarks</h4>
                <div class="space-y-1.5">${bmHtml}</div>
            </div>
            <div class="space-y-2">
                <h4 class="text-xs font-bold uppercase tracking-wider text-slate-500">Spoken Script / Transcript</h4>
                <div class="p-3.5 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-700 leading-relaxed whitespace-pre-wrap max-h-72 overflow-y-auto">${escapeHtml(a.script_text || "")}</div>
            </div>
            <div class="flex flex-wrap justify-end gap-2 pt-2 border-t border-slate-100">
                <button type="button" onclick="closeModal('audio-detail-modal'); playAudioItem(${a.id}, 0, 0)" class="px-4 py-2 bg-violet-600 hover:bg-violet-700 text-white rounded-lg text-xs font-bold">
                    <i class="fas fa-play mr-1"></i> ${segs.length > 1 ? "Play Full Chapter" : "Play Now"}
                </button>
            </div>`;
        const modal = document.getElementById("audio-detail-modal");
        if (modal) modal.classList.remove("hidden");
    } catch (err) {
        showToast(err.message, "error");
    }
}

async function retryAudioSegment(audioId, segmentId) {
    try {
        showToast("Retrying failed audio section...", "info");
        const res = await audioRequest(`/${audioId}/segments/${segmentId}/retry`, { method: "POST", body: JSON.stringify({}) });
        showToast(res.message || "Section regenerated!", "success");
        openAudioDetail(audioId);
        switchAudioSubTab(AUDIO_STATE.activeSubTab);
    } catch (err) {
        showToast(err.message || "Retry failed.", "error");
    }
}
window.retryAudioSegment = retryAudioSegment;

async function deleteAudioBookmark(bookmarkId, audioId) {
    try {
        await audioRequest(`/bookmarks/${bookmarkId}`, { method: "DELETE" });
        openAudioDetail(audioId);
    } catch (err) {
        showToast(err.message, "error");
    }
}
