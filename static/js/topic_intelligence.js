/**
 * AI Topic Intelligence & Smart Gist Generator — Frontend Controller
 * ==================================================================
 * - Connects strictly to FastAPI backend endpoints (/api/topic-intelligence/*)
 *   powered by the student's uploaded workspace sources + real Gemini API.
 * - Never fabricates fake AI output when the backend or GEMINI_API_KEY is unavailable.
 * - Integrates seamlessly with Digital Memory, Revision Planner, Quiz Center,
 *   and Audio Revision (plus instant Web Speech Read Aloud).
 */

const TI_STATE = {
    initialized: false,
    length: "medium",
    subjects: [],
    knowledgeCounts: { documents: 0, memories: 0, topics: 0 },
    geminiConfigured: true,
    currentResult: null,
    currentFollowup: null,
    mcqAnswers: {},
    flippedCards: {},
    speechActive: false,
};

function resetTopicIntelligenceState() {
    stopTopicIntelSpeech();
    TI_STATE.initialized = false;
    TI_STATE.subjects = [];
    TI_STATE.knowledgeCounts = { documents: 0, memories: 0, topics: 0 };
    TI_STATE.currentResult = null;
    TI_STATE.currentFollowup = null;
    TI_STATE.mcqAnswers = {};
    TI_STATE.flippedCards = {};
    const subjSel = document.getElementById("ti-subject-select");
    if (subjSel) subjSel.innerHTML = `<option value="">Auto-detect across all subjects</option>`;
    const input = document.getElementById("ti-query-input");
    if (input) input.value = "";
    const results = document.getElementById("ti-results");
    if (results) results.classList.add("hidden");
    const followup = document.getElementById("ti-followup-panel");
    if (followup) followup.classList.add("hidden");
    const err = document.getElementById("ti-error");
    if (err) err.classList.add("hidden");
    const loading = document.getElementById("ti-loading");
    if (loading) loading.classList.add("hidden");
    const empty = document.getElementById("ti-empty");
    if (empty) empty.classList.remove("hidden");
}
window.resetTopicIntelligenceState = resetTopicIntelligenceState;

function _tiEsc(str) {
    return typeof escapeHtml === "function"
        ? escapeHtml(str)
        : String(str || "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function _tiHighlightCitations(text) {
    const safe = _tiEsc(text || "");
    return safe.replace(/\[Source\s+(\d+)\]/gi, (m, num) => {
        return `<span class="inline-flex items-center px-1.5 py-0.5 rounded bg-blue-50 text-blue-700 border border-blue-200 text-[10px] font-bold align-baseline mx-0.5">Source ${num}</span>`;
    });
}

function _tiBasisBadge(basis) {
    const b = (basis || "ai_suggestion").toLowerCase();
    if (b === "source_supported") {
        return `<span class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200"><i class="fas fa-file-alt text-[9px]"></i> Source-Supported</span>`;
    }
    if (b === "syllabus_based") {
        return `<span class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-indigo-50 text-indigo-700 border border-indigo-200"><i class="fas fa-book text-[9px]"></i> Syllabus-Based</span>`;
    }
    return `<span class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-50 text-amber-700 border border-amber-200"><i class="fas fa-lightbulb text-[9px]"></i> AI Study Suggestion</span>`;
}

function _tiSourceModeBanner(mode) {
    if (mode === "source_based") {
        return {
            cls: "bg-emerald-50 text-emerald-800 border-emerald-200",
            icon: "fa-check-circle text-emerald-600",
            label: "Grounded in Your Uploaded Materials",
        };
    }
    if (mode === "hybrid") {
        return {
            cls: "bg-blue-50 text-blue-800 border-blue-200",
            icon: "fa-layer-group text-blue-600",
            label: "Hybrid: Your Sources + General AI Knowledge",
        };
    }
    return {
        cls: "bg-slate-100 text-slate-700 border-slate-200",
        icon: "fa-globe text-slate-500",
        label: "General AI Knowledge (No Matching Student File Found)",
    };
}

function selectTopicIntelLength(len) {
    if (!["short", "medium", "detailed"].includes(len)) return;
    TI_STATE.length = len;
    document.querySelectorAll(".ti-len-btn").forEach(btn => {
        const active = btn.dataset.length === len;
        btn.className = active
            ? "ti-len-btn px-3 py-1.5 rounded-lg text-xs font-bold bg-blue-600 text-white shadow-sm transition"
            : "ti-len-btn px-3 py-1.5 rounded-lg text-xs font-semibold text-slate-600 hover:bg-slate-200/70 transition";
    });
}
window.selectTopicIntelLength = selectTopicIntelLength;

function setTopicIntelPrompt(promptText) {
    const input = document.getElementById("ti-query-input");
    if (!input) return;
    input.value = promptText;
    input.focus();
}
window.setTopicIntelPrompt = setTopicIntelPrompt;

async function loadTopicIntelligence() {
    selectTopicIntelLength(TI_STATE.length);

    if (typeof IS_STATIC_HOST !== "undefined" && IS_STATIC_HOST) {
        const badge = document.getElementById("ti-source-count-badge");
        if (badge) badge.textContent = "Backend required for live Gemini AI";
        const warn = document.getElementById("ti-static-notice");
        if (warn) warn.classList.remove("hidden");
        return;
    }

    try {
        const res = await apiRequest("/topic-intelligence/subjects");
        TI_STATE.subjects = res.subjects || [];
        TI_STATE.knowledgeCounts = res.knowledge_counts || { documents: 0, memories: 0, topics: 0 };
        TI_STATE.geminiConfigured = Boolean(res.gemini_configured);

        const sel = document.getElementById("ti-subject-select");
        if (sel) {
            const prev = sel.value;
            sel.innerHTML = `<option value="">Auto-detect across all subjects</option>` +
                TI_STATE.subjects.map(s => `<option value="${s.id}">${_tiEsc(s.name)}${s.code ? ` (${_tiEsc(s.code)})` : ""}</option>`).join("");
            if (prev) sel.value = prev;
        }

        const badge = document.getElementById("ti-source-count-badge");
        if (badge) {
            const c = TI_STATE.knowledgeCounts;
            badge.innerHTML = `<i class="fas fa-database text-blue-500 mr-1"></i> ${c.documents} docs • ${c.memories} memories • ${c.topics} topics`;
        }

        const warn = document.getElementById("ti-static-notice");
        if (warn) {
            if (!TI_STATE.geminiConfigured) {
                warn.innerHTML = `<i class="fas fa-exclamation-triangle mr-1.5"></i> <strong>GEMINI_API_KEY is not configured on the backend.</strong> Set it in backend <code>.env</code> to enable real AI Topic Intelligence (no fake responses are used).`;
                warn.classList.remove("hidden");
            } else {
                warn.classList.add("hidden");
            }
        }
        TI_STATE.initialized = true;
    } catch (e) {
        console.error("Failed loading topic intelligence context:", e);
    }
}
window.loadTopicIntelligence = loadTopicIntelligence;

async function handleTopicIntelSubmit(e) {
    if (e) e.preventDefault();
    const input = document.getElementById("ti-query-input");
    const query = (input?.value || "").trim();
    if (query.length < 3) {
        showToast("Please enter a topic, concept, or question to analyze.", "warning");
        input?.focus();
        return;
    }

    if (typeof IS_STATIC_HOST !== "undefined" && IS_STATIC_HOST) {
        showToast("Live AI Topic Intelligence requires the FastAPI backend with GEMINI_API_KEY. No fake responses are shown.", "warning");
        _tiShowError("Static hosting mode cannot reach the backend Gemini API. Run the FastAPI server (`python run.py`) with GEMINI_API_KEY configured to generate real source-grounded topic guides.");
        return;
    }

    const subjVal = document.getElementById("ti-subject-select")?.value || "";
    const subjectId = subjVal ? parseInt(subjVal, 10) : null;

    stopTopicIntelSpeech();
    TI_STATE.currentFollowup = null;
    TI_STATE.mcqAnswers = {};
    TI_STATE.flippedCards = {};
    document.getElementById("ti-followup-panel")?.classList.add("hidden");
    document.getElementById("ti-empty")?.classList.add("hidden");
    document.getElementById("ti-error")?.classList.add("hidden");
    document.getElementById("ti-results")?.classList.add("hidden");
    document.getElementById("ti-loading")?.classList.remove("hidden");

    const btn = document.getElementById("ti-generate-btn");
    if (btn) {
        btn.disabled = true;
        btn.classList.add("opacity-60", "cursor-not-allowed");
    }

    try {
        const res = await apiRequest("/topic-intelligence/generate", {
            method: "POST",
            body: JSON.stringify({
                query,
                subject_id: subjectId,
                length: TI_STATE.length,
            }),
        });
        TI_STATE.currentResult = res.result;
        renderTopicIntelResult(res.result);
    } catch (err) {
        _tiShowError(err.message || "Failed to generate topic intelligence.");
        showToast(err.message || "AI generation failed", "error");
    } finally {
        document.getElementById("ti-loading")?.classList.add("hidden");
        if (btn) {
            btn.disabled = false;
            btn.classList.remove("opacity-60", "cursor-not-allowed");
        }
    }
}
window.handleTopicIntelSubmit = handleTopicIntelSubmit;

function _tiShowError(msg) {
    const errEl = document.getElementById("ti-error");
    const msgEl = document.getElementById("ti-error-msg");
    if (msgEl) msgEl.textContent = msg;
    if (errEl) errEl.classList.remove("hidden");
}

function renderTopicIntelResult(r) {
    if (!r) return;
    document.getElementById("ti-empty")?.classList.add("hidden");
    document.getElementById("ti-error")?.classList.add("hidden");
    const wrap = document.getElementById("ti-results");
    if (!wrap) return;

    // Header
    document.getElementById("ti-res-title").textContent = r.title || r.query;
    const meta = document.getElementById("ti-res-meta");
    if (meta) {
        meta.textContent = `${(r.explanation_length || "medium").toUpperCase()} • ${(r.detected_intent || "explain").toUpperCase()} • Model: ${r.ai_model || "Gemini"}`;
    }
    const modeInfo = _tiSourceModeBanner(r.source_mode);
    const modeBadge = document.getElementById("ti-source-mode-badge");
    if (modeBadge) {
        modeBadge.className = `inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-bold border ${modeInfo.cls}`;
        modeBadge.innerHTML = `<i class="fas ${modeInfo.icon}"></i> ${modeInfo.label}`;
    }
    const covNote = document.getElementById("ti-source-coverage-note");
    if (covNote) covNote.textContent = r.source_coverage_note || "";

    // Short Gist
    document.getElementById("ti-res-gist").innerHTML = _tiHighlightCitations(r.short_gist || "");

    // Explanation (paragraph-formatted)
    const explEl = document.getElementById("ti-res-explanation");
    if (explEl) {
        const paras = (r.explanation || "").split(/\n\s*\n/).map(p => p.trim()).filter(Boolean);
        explEl.innerHTML = paras.length
            ? paras.map(p => `<p class="mb-3 last:mb-0 leading-relaxed">${_tiHighlightCitations(p).replace(/\n/g, "<br>")}</p>`).join("")
            : `<p class="text-slate-500 italic">No detailed explanation returned.</p>`;
    }

    // Dedicated Dynamic Important Points Section (all 8 categories rendered only when non-empty)
    const ipCard = document.getElementById("ti-res-important-points-card");
    const ipBody = document.getElementById("ti-res-important-points-body");
    const ip = r.important_points || {};
    if (ipCard && ipBody) {
        const blocks = [];

        if (Array.isArray(ip.key_concepts) && ip.key_concepts.length) {
            blocks.push(`
                <div class="p-4 rounded-xl bg-indigo-50/50 border border-indigo-100">
                    <h5 class="text-xs font-bold uppercase tracking-wide text-indigo-800 mb-2 flex items-center gap-1.5">
                        <i class="fas fa-key text-indigo-600 text-[10px]"></i> Key Concepts
                    </h5>
                    <ul class="space-y-2 text-xs text-slate-700">
                        ${ip.key_concepts.map(c => `
                            <li class="flex items-start gap-2">
                                <span class="w-1.5 h-1.5 rounded-full bg-indigo-500 mt-1.5 shrink-0"></span>
                                <div>${c.title ? `<strong class="text-slate-900">${_tiEsc(c.title)}:</strong> ` : ""}${_tiHighlightCitations(c.explanation || "")}</div>
                            </li>
                        `).join("")}
                    </ul>
                </div>
            `);
        }

        if (Array.isArray(ip.important_definitions) && ip.important_definitions.length) {
            blocks.push(`
                <div class="p-4 rounded-xl bg-blue-50/50 border border-blue-100">
                    <h5 class="text-xs font-bold uppercase tracking-wide text-blue-800 mb-2 flex items-center gap-1.5">
                        <i class="fas fa-book text-blue-600 text-[10px]"></i> Important Definitions
                    </h5>
                    <div class="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                        ${ip.important_definitions.map(d => `
                            <div class="p-2.5 rounded-lg bg-white border border-blue-100 text-xs">
                                <strong class="text-blue-950 block mb-0.5">${_tiEsc(d.term)}</strong>
                                <span class="text-slate-700 leading-relaxed">${_tiHighlightCitations(d.definition)}</span>
                            </div>
                        `).join("")}
                    </div>
                </div>
            `);
        }

        if (Array.isArray(ip.important_formulas) && ip.important_formulas.length) {
            blocks.push(`
                <div class="p-4 rounded-xl bg-amber-50/60 border border-amber-200">
                    <h5 class="text-xs font-bold uppercase tracking-wide text-amber-900 mb-2 flex items-center gap-1.5">
                        <i class="fas fa-square-root-alt text-amber-600 text-[10px]"></i> Important Formulas
                    </h5>
                    <div class="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                        ${ip.important_formulas.map(f => `
                            <div class="p-3 rounded-lg bg-white border border-amber-200 text-xs">
                                <div class="font-bold text-amber-950 mb-1">${_tiEsc(f.name)}</div>
                                <div class="px-2.5 py-1.5 rounded bg-amber-50 border border-amber-200 font-mono text-[11px] sm:text-xs text-amber-950 overflow-x-auto mb-1">${_tiEsc(f.formula)}</div>
                                ${f.explanation ? `<p class="text-slate-700 leading-relaxed">${_tiEsc(f.explanation)}</p>` : ""}
                            </div>
                        `).join("")}
                    </div>
                </div>
            `);
        }

        const twoColA = [];
        if (Array.isArray(ip.exam_oriented_points) && ip.exam_oriented_points.length) {
            twoColA.push(`
                <div class="p-4 rounded-xl bg-violet-50/50 border border-violet-100">
                    <h5 class="text-xs font-bold uppercase tracking-wide text-violet-800 mb-2 flex items-center gap-1.5">
                        <i class="fas fa-graduation-cap text-violet-600 text-[10px]"></i> Exam-Oriented Points
                    </h5>
                    <ul class="space-y-1.5 text-xs text-slate-700">
                        ${ip.exam_oriented_points.map(p => `<li class="flex items-start gap-2"><i class="fas fa-check text-violet-600 mt-0.5 text-[10px]"></i><span>${_tiHighlightCitations(p)}</span></li>`).join("")}
                    </ul>
                </div>
            `);
        }
        if (Array.isArray(ip.must_remember_topics) && ip.must_remember_topics.length) {
            twoColA.push(`
                <div class="p-4 rounded-xl bg-emerald-50/50 border border-emerald-100">
                    <h5 class="text-xs font-bold uppercase tracking-wide text-emerald-800 mb-2 flex items-center gap-1.5">
                        <i class="fas fa-thumbtack text-emerald-600 text-[10px]"></i> Must-Remember Topics
                    </h5>
                    <ul class="space-y-1.5 text-xs text-slate-700">
                        ${ip.must_remember_topics.map(m => `<li class="flex items-start gap-2"><i class="fas fa-star text-emerald-600 mt-0.5 text-[10px]"></i><span>${_tiHighlightCitations(m)}</span></li>`).join("")}
                    </ul>
                </div>
            `);
        }
        if (twoColA.length) {
            blocks.push(`<div class="grid grid-cols-1 ${twoColA.length > 1 ? "md:grid-cols-2" : ""} gap-3">${twoColA.join("")}</div>`);
        }

        if (Array.isArray(ip.important_differences) && ip.important_differences.length) {
            blocks.push(`
                <div class="p-4 rounded-xl bg-slate-50 border border-slate-200">
                    <h5 class="text-xs font-bold uppercase tracking-wide text-slate-800 mb-2 flex items-center gap-1.5">
                        <i class="fas fa-balance-scale text-slate-600 text-[10px]"></i> Important Differences
                    </h5>
                    <div class="space-y-2">
                        ${ip.important_differences.map(df => `
                            <div class="p-3 rounded-lg bg-white border border-slate-200 text-xs">
                                ${(df.topic_a || df.topic_b) ? `<div class="font-bold text-slate-900 mb-1">${_tiEsc(df.topic_a || "Concept A")} <span class="text-slate-400 font-semibold mx-1">vs</span> ${_tiEsc(df.topic_b || "Concept B")}</div>` : ""}
                                <p class="text-slate-700 leading-relaxed">${_tiHighlightCitations(df.difference)}</p>
                            </div>
                        `).join("")}
                    </div>
                </div>
            `);
        }

        const twoColB = [];
        if (Array.isArray(ip.common_mistakes) && ip.common_mistakes.length) {
            twoColB.push(`
                <div class="p-4 rounded-xl bg-rose-50/50 border border-rose-100">
                    <h5 class="text-xs font-bold uppercase tracking-wide text-rose-800 mb-2 flex items-center gap-1.5">
                        <i class="fas fa-exclamation-triangle text-rose-600 text-[10px]"></i> Common Mistakes to Avoid
                    </h5>
                    <ul class="space-y-1.5 text-xs text-slate-700">
                        ${ip.common_mistakes.map(cm => `<li class="flex items-start gap-2"><i class="fas fa-times-circle text-rose-500 mt-0.5 text-[10px]"></i><span>${_tiHighlightCitations(cm)}</span></li>`).join("")}
                    </ul>
                </div>
            `);
        }
        if (Array.isArray(ip.practical_applications) && ip.practical_applications.length) {
            twoColB.push(`
                <div class="p-4 rounded-xl bg-sky-50/50 border border-sky-100">
                    <h5 class="text-xs font-bold uppercase tracking-wide text-sky-800 mb-2 flex items-center gap-1.5">
                        <i class="fas fa-globe text-sky-600 text-[10px]"></i> Practical Applications
                    </h5>
                    <ul class="space-y-1.5 text-xs text-slate-700">
                        ${ip.practical_applications.map(ap => `<li class="flex items-start gap-2"><i class="fas fa-rocket text-sky-600 mt-0.5 text-[10px]"></i><span>${_tiHighlightCitations(ap)}</span></li>`).join("")}
                    </ul>
                </div>
            `);
        }
        if (twoColB.length) {
            blocks.push(`<div class="grid grid-cols-1 ${twoColB.length > 1 ? "md:grid-cols-2" : ""} gap-3">${twoColB.join("")}</div>`);
        }

        if (blocks.length) {
            ipBody.innerHTML = blocks.join("");
            ipCard.classList.remove("hidden");
        } else {
            ipBody.innerHTML = "";
            ipCard.classList.add("hidden");
        }
    }

    // Important Concepts with honest basis badge
    const conceptsEl = document.getElementById("ti-res-concepts");
    const concepts = Array.isArray(r.important_concepts) ? r.important_concepts : [];
    if (conceptsEl) {
        conceptsEl.innerHTML = concepts.length
            ? concepts.map(c => `
                <div class="p-3 rounded-xl bg-white border border-slate-200">
                    <div class="flex flex-wrap items-start justify-between gap-2 mb-1.5">
                        <strong class="text-xs font-bold text-slate-900">${_tiEsc(c.name)}</strong>
                        ${_tiBasisBadge(c.importance_basis)}
                    </div>
                    ${c.description ? `<p class="text-xs text-slate-700 mb-1">${_tiHighlightCitations(c.description)}</p>` : ""}
                    ${c.reason ? `<p class="text-[11px] text-slate-500 italic">${_tiEsc(c.reason)}</p>` : ""}
                </div>
            `).join("")
            : `<p class="text-xs text-slate-500 italic col-span-full">No specific concepts extracted.</p>`;
    }

    // Subtopics & Prerequisites
    const subWrap = document.getElementById("ti-res-subtopics-card");
    const subList = document.getElementById("ti-res-subtopics");
    const subtopics = Array.isArray(r.subtopics) ? r.subtopics : [];
    if (subtopics.length && subList) {
        subList.innerHTML = subtopics.map(s => `<span class="px-2.5 py-1 rounded-lg bg-slate-100 text-slate-700 text-xs font-medium">${_tiEsc(s)}</span>`).join("");
        subWrap?.classList.remove("hidden");
    } else {
        subWrap?.classList.add("hidden");
    }

    const preWrap = document.getElementById("ti-res-prereq-card");
    const preList = document.getElementById("ti-res-prereqs");
    const prereqs = Array.isArray(r.prerequisites) ? r.prerequisites : [];
    if (prereqs.length && preList) {
        preList.innerHTML = prereqs.map(p => `<span class="px-2.5 py-1 rounded-lg bg-purple-50 text-purple-700 border border-purple-100 text-xs font-medium">${_tiEsc(p)}</span>`).join("");
        preWrap?.classList.remove("hidden");
    } else {
        preWrap?.classList.add("hidden");
    }

    // Definitions
    const defWrap = document.getElementById("ti-res-defs-card");
    const defList = document.getElementById("ti-res-defs");
    const defs = Array.isArray(r.definitions) ? r.definitions : [];
    if (defs.length && defList) {
        defList.innerHTML = defs.map(d => `
            <div class="p-3 rounded-lg bg-indigo-50/50 border border-indigo-100">
                <div class="flex flex-wrap items-center justify-between gap-2 mb-0.5">
                    <strong class="text-xs font-bold text-indigo-950">${_tiEsc(d.term)}</strong>
                    <span class="text-[10px] font-medium text-indigo-600">${_tiEsc(d.source_ref || "")}</span>
                </div>
                <p class="text-xs text-slate-700">${_tiHighlightCitations(d.definition)}</p>
            </div>
        `).join("");
        defWrap?.classList.remove("hidden");
    } else {
        defWrap?.classList.add("hidden");
    }

    // Formulas
    const formWrap = document.getElementById("ti-res-formulas-card");
    const formList = document.getElementById("ti-res-formulas");
    const formulas = Array.isArray(r.formulas) ? r.formulas : [];
    if (formulas.length && formList) {
        formList.innerHTML = formulas.map(f => `
            <div class="p-3 rounded-lg bg-amber-50/70 border border-amber-200">
                <div class="text-xs font-bold text-amber-950 mb-1">${_tiEsc(f.name)}</div>
                <div class="px-2.5 py-1.5 rounded bg-white border border-amber-200 font-mono text-xs text-amber-900 overflow-x-auto mb-1.5">${_tiEsc(f.formula)}</div>
                ${f.meaning ? `<p class="text-xs text-slate-700">${_tiEsc(f.meaning)}</p>` : ""}
                ${f.variables ? `<p class="text-[11px] text-slate-500 mt-0.5"><strong>Variables:</strong> ${_tiEsc(f.variables)}</p>` : ""}
            </div>
        `).join("");
        formWrap?.classList.remove("hidden");
    } else {
        formWrap?.classList.add("hidden");
    }

    // Examples
    const exWrap = document.getElementById("ti-res-examples-card");
    const exList = document.getElementById("ti-res-examples");
    const examples = Array.isArray(r.examples) ? r.examples : [];
    if (examples.length && exList) {
        exList.innerHTML = examples.map(ex => `
            <div class="p-3 rounded-lg bg-slate-50 border border-slate-200">
                <div class="text-xs font-bold text-slate-900 mb-1">${_tiEsc(ex.title)}</div>
                <p class="text-xs text-slate-700 leading-relaxed whitespace-pre-line">${_tiHighlightCitations(ex.content)}</p>
            </div>
        `).join("");
        exWrap?.classList.remove("hidden");
    } else {
        exWrap?.classList.add("hidden");
    }

    // Advantages & Disadvantages
    const prosConsWrap = document.getElementById("ti-res-proscons-card");
    const prosEl = document.getElementById("ti-res-pros");
    const consEl = document.getElementById("ti-res-cons");
    const pros = Array.isArray(r.advantages) ? r.advantages : [];
    const cons = Array.isArray(r.disadvantages) ? r.disadvantages : [];
    if ((pros.length || cons.length) && prosEl && consEl) {
        prosEl.innerHTML = pros.length
            ? pros.map(p => `<li class="flex items-start gap-1.5"><i class="fas fa-plus-circle text-emerald-500 mt-0.5 text-[10px]"></i><span>${_tiEsc(p)}</span></li>`).join("")
            : `<li class="text-slate-400 italic">Not specified</li>`;
        consEl.innerHTML = cons.length
            ? cons.map(c => `<li class="flex items-start gap-1.5"><i class="fas fa-minus-circle text-rose-500 mt-0.5 text-[10px]"></i><span>${_tiEsc(c)}</span></li>`).join("")
            : `<li class="text-slate-400 italic">Not specified</li>`;
        prosConsWrap?.classList.remove("hidden");
    } else {
        prosConsWrap?.classList.add("hidden");
    }

    // Key Points & Quick Revision Notes
    const keyList = document.getElementById("ti-res-keypoints");
    if (keyList) {
        const pts = Array.isArray(r.key_points) ? r.key_points : [];
        keyList.innerHTML = pts.length
            ? pts.map(p => `<li class="flex items-start gap-2"><i class="fas fa-check text-blue-600 mt-0.5 text-[10px]"></i><span>${_tiHighlightCitations(p)}</span></li>`).join("")
            : `<li class="text-slate-400 italic">No extra points listed.</li>`;
    }
    const revList = document.getElementById("ti-res-revision-notes");
    if (revList) {
        const notes = Array.isArray(r.quick_revision_notes) ? r.quick_revision_notes : [];
        revList.innerHTML = notes.length
            ? notes.map(n => `<li class="flex items-start gap-2"><i class="fas fa-bolt text-amber-500 mt-0.5 text-[10px]"></i><span>${_tiHighlightCitations(n)}</span></li>`).join("")
            : `<li class="text-slate-400 italic">No quick notes listed.</li>`;
    }

    // Related Topics & Study Priority Notes
    const relWrap = document.getElementById("ti-res-related-card");
    const relEl = document.getElementById("ti-res-related");
    const rels = Array.isArray(r.related_topics) ? r.related_topics : [];
    if (rels.length && relEl) {
        relEl.innerHTML = rels.map(rt => `
            <div class="p-2.5 rounded-lg bg-slate-50 border border-slate-200 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                <div class="min-w-0">
                    <div class="text-xs font-bold text-slate-900">${_tiEsc(rt.topic)}</div>
                    ${rt.connection ? `<div class="text-[11px] text-slate-600">${_tiEsc(rt.connection)}</div>` : ""}
                </div>
                <button type="button" onclick="setTopicIntelPrompt('${_tiEsc(rt.topic).replace(/'/g, "\\'")}'); handleTopicIntelSubmit();" class="self-start sm:self-center px-2.5 py-1 rounded-md bg-white border border-slate-200 hover:bg-blue-50 hover:text-blue-700 text-[11px] font-semibold text-slate-600 transition shrink-0">
                    Explore
                </button>
            </div>
        `).join("");
        relWrap?.classList.remove("hidden");
    } else {
        relWrap?.classList.add("hidden");
    }

    const prioWrap = document.getElementById("ti-res-priority-card");
    const prioEl = document.getElementById("ti-res-priority-notes");
    const prios = Array.isArray(r.study_priority_notes) ? r.study_priority_notes : [];
    if (prios.length && prioEl) {
        prioEl.innerHTML = prios.map(p => `<li class="flex items-start gap-2"><i class="fas fa-compass text-indigo-500 mt-0.5 text-[10px]"></i><span>${_tiEsc(p)}</span></li>`).join("");
        prioWrap?.classList.remove("hidden");
    } else {
        prioWrap?.classList.add("hidden");
    }

    // Source Citations
    const srcWrap = document.getElementById("ti-res-sources-card");
    const srcList = document.getElementById("ti-res-sources");
    const sources = Array.isArray(r.sources) ? r.sources : [];
    if (sources.length && srcList) {
        srcList.innerHTML = sources.map(s => `
            <div class="p-3 rounded-lg bg-white border border-slate-200">
                <div class="flex flex-wrap items-center justify-between gap-2 mb-1">
                    <div class="flex items-center gap-2 min-w-0">
                        <span class="px-1.5 py-0.5 rounded bg-blue-600 text-white text-[10px] font-bold shrink-0">${_tiEsc(s.citation_tag || "Source")}</span>
                        <strong class="text-xs text-slate-900 truncate">${_tiEsc(s.title)}</strong>
                        <span class="text-[10px] text-slate-500 shrink-0">${_tiEsc(s.section_label || "")}</span>
                    </div>
                    <span class="text-[10px] font-bold text-emerald-700 bg-emerald-50 border border-emerald-200 px-2 py-0.5 rounded-full shrink-0">${Math.round((Number(s.relevance_score) || 0) * 100)}% match</span>
                </div>
                <p class="text-[11px] text-slate-600 line-clamp-3">${_tiEsc(s.excerpt || "")}</p>
            </div>
        `).join("");
        srcWrap?.classList.remove("hidden");
    } else {
        srcWrap?.classList.add("hidden");
    }

    wrap.classList.remove("hidden");
    wrap.scrollIntoView({ behavior: "smooth", block: "start" });
}

function _tiFormatImportantPointsPlain(ip) {
    if (!ip || typeof ip !== "object") return "";
    const out = [];
    if (ip.key_concepts?.length) out.push("Key Concepts:\n" + ip.key_concepts.map(c => `- ${c.title ? c.title + ": " : ""}${c.explanation}`).join("\n"));
    if (ip.important_definitions?.length) out.push("Important Definitions:\n" + ip.important_definitions.map(d => `- ${d.term}: ${d.definition}`).join("\n"));
    if (ip.important_formulas?.length) out.push("Important Formulas:\n" + ip.important_formulas.map(f => `- ${f.name}: ${f.formula} — ${f.explanation}`).join("\n"));
    if (ip.exam_oriented_points?.length) out.push("Exam-Oriented Points:\n" + ip.exam_oriented_points.map(p => `- ${p}`).join("\n"));
    if (ip.must_remember_topics?.length) out.push("Must-Remember Topics:\n" + ip.must_remember_topics.map(m => `- ${m}`).join("\n"));
    if (ip.important_differences?.length) out.push("Important Differences:\n" + ip.important_differences.map(d => `- ${d.topic_a} vs ${d.topic_b}: ${d.difference}`).join("\n"));
    if (ip.common_mistakes?.length) out.push("Common Mistakes to Avoid:\n" + ip.common_mistakes.map(m => `- ${m}`).join("\n"));
    if (ip.practical_applications?.length) out.push("Practical Applications:\n" + ip.practical_applications.map(a => `- ${a}`).join("\n"));
    return out.join("\n\n");
}

function _tiBuildSaveContent(section) {
    const r = TI_STATE.currentResult;
    if (!r) return null;
    const subjectId = r.subject_info?.id || (document.getElementById("ti-subject-select")?.value ? parseInt(document.getElementById("ti-subject-select").value, 10) : null);

    if (section === "important_points") {
        const ipTxt = _tiFormatImportantPointsPlain(r.important_points);
        return {
            title: `${r.title} — Important Points`,
            memory_type: "Important Questions",
            subject_id: subjectId,
            summary: `Key concepts, definitions, formulas, exam points, differences, mistakes & applications for ${r.title}`,
            content: ipTxt || r.short_gist,
            tags: ["Important Points", r.title],
            sources: r.sources || [],
        };
    }
    if (section === "gist") {
        return {
            title: `${r.title} — Quick Gist`,
            memory_type: "Notes",
            subject_id: subjectId,
            summary: r.short_gist,
            content: `${r.short_gist}\n\nQuick Revision Notes:\n${(r.quick_revision_notes || []).map(x => "- " + x).join("\n")}`,
            tags: ["Gist", r.title],
            sources: r.sources || [],
        };
    }
    if (section === "definitions") {
        const lines = (r.definitions || []).map(d => `${d.term}: ${d.definition} (${d.source_ref || "AI"})`);
        return {
            title: `${r.title} — Definitions`,
            memory_type: "Concepts",
            subject_id: subjectId,
            summary: `Key definitions for ${r.title}`,
            content: lines.join("\n\n") || r.short_gist,
            tags: ["Definitions", r.title],
            sources: r.sources || [],
        };
    }
    if (section === "formulas") {
        const lines = (r.formulas || []).map(f => `${f.name}: ${f.formula}\nMeaning: ${f.meaning}${f.variables ? "\nVariables: " + f.variables : ""}`);
        return {
            title: `${r.title} — Formulas`,
            memory_type: "Formulas",
            subject_id: subjectId,
            summary: `Important formulas for ${r.title}`,
            content: lines.join("\n\n") || "No mathematical formulas apply to this topic.",
            tags: ["Formulas", r.title],
            sources: r.sources || [],
        };
    }
    // full pack
    const parts = [
        `Gist:\n${r.short_gist}`,
        `Explanation:\n${r.explanation}`,
    ];
    const ipPlain = _tiFormatImportantPointsPlain(r.important_points);
    if (ipPlain) parts.push("Important Points:\n" + ipPlain);
    if (r.definitions?.length) parts.push("Key Definitions:\n" + r.definitions.map(d => `- ${d.term}: ${d.definition}`).join("\n"));
    if (r.formulas?.length) parts.push("Formulas:\n" + r.formulas.map(f => `- ${f.name}: ${f.formula} (${f.meaning})`).join("\n"));
    if (r.key_points?.length) parts.push("Key Points:\n" + r.key_points.map(k => `- ${k}`).join("\n"));
    if (r.quick_revision_notes?.length) parts.push("Quick Revision:\n" + r.quick_revision_notes.map(n => `- ${n}`).join("\n"));
    return {
        title: r.title,
        memory_type: "Concepts",
        subject_id: subjectId,
        summary: r.short_gist,
        content: parts.join("\n\n"),
        tags: ["Smart Study Guide", r.title],
        sources: r.sources || [],
    };
}

async function saveTopicIntelToMemory(section = "full") {
    const payload = _tiBuildSaveContent(section);
    if (!payload) {
        showToast("Generate a topic explanation first.", "warning");
        return;
    }
    try {
        const res = await apiRequest("/topic-intelligence/save-memory", {
            method: "POST",
            body: JSON.stringify(payload),
        });
        showToast(res.message, res.duplicate ? "info" : "success");
    } catch (err) {
        showToast(err.message || "Could not save to Digital Memory.", "error");
    }
}
window.saveTopicIntelToMemory = saveTopicIntelToMemory;

async function addTopicIntelToRevision() {
    const r = TI_STATE.currentResult;
    if (!r) {
        showToast("Generate a topic explanation first.", "warning");
        return;
    }
    const selVal = document.getElementById("ti-subject-select")?.value || "";
    const subjectId = r.subject_info?.id || (selVal ? parseInt(selVal, 10) : null);
    try {
        const res = await apiRequest("/topic-intelligence/add-to-revision", {
            method: "POST",
            body: JSON.stringify({
                title: r.title,
                subject_id: subjectId,
                subject_name: r.subject_info?.name || "",
                difficulty: "Medium",
                notes: `${r.short_gist}\n\n${(r.quick_revision_notes || []).map(n => "• " + n).join("\n")}`.trim(),
            }),
        });
        showToast(res.message, res.duplicate ? "info" : "success");
    } catch (err) {
        showToast(err.message || "Could not add topic to revision.", "error");
    }
}
window.addTopicIntelToRevision = addTopicIntelToRevision;

// Instant Browser Read Aloud + Full Audio Revision MP3 Integration
function toggleTopicIntelReadAloud(mode = "gist") {
    const r = TI_STATE.currentResult;
    if (!r) {
        showToast("Generate a topic explanation first.", "warning");
        return;
    }
    if (TI_STATE.speechActive) {
        stopTopicIntelSpeech();
        return;
    }
    if (!("speechSynthesis" in window)) {
        showToast("Browser speech synthesis is unavailable. Use 'Save to Audio Revision' instead.", "warning");
        return;
    }
    let text = "";
    if (mode === "gist") text = `${r.title}. ${r.short_gist}`;
    else if (mode === "definitions") text = (r.definitions || []).map(d => `${d.term}: ${d.definition}`).join(". ") || r.short_gist;
    else if (mode === "quick_revision") text = (r.quick_revision_notes || r.key_points || []).join(". ") || r.short_gist;
    else text = `${r.title}. ${r.short_gist}. ${r.explanation}`;

    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.lang = "en-IN";
    utter.rate = 1.0;
    utter.onend = () => {
        TI_STATE.speechActive = false;
        _tiUpdateSpeakBtn();
    };
    utter.onerror = () => {
        TI_STATE.speechActive = false;
        _tiUpdateSpeakBtn();
    };
    TI_STATE.speechActive = true;
    _tiUpdateSpeakBtn();
    window.speechSynthesis.speak(utter);
}
window.toggleTopicIntelReadAloud = toggleTopicIntelReadAloud;

function stopTopicIntelSpeech() {
    if ("speechSynthesis" in window) {
        window.speechSynthesis.cancel();
    }
    TI_STATE.speechActive = false;
    _tiUpdateSpeakBtn();
}
window.stopTopicIntelSpeech = stopTopicIntelSpeech;

function _tiUpdateSpeakBtn() {
    const btn = document.getElementById("ti-read-aloud-btn");
    if (!btn) return;
    if (TI_STATE.speechActive) {
        btn.innerHTML = `<i class="fas fa-stop mr-1"></i> Stop Reading`;
        btn.className = "px-3 py-1.5 rounded-lg text-xs font-semibold bg-rose-600 hover:bg-rose-700 text-white transition";
    } else {
        btn.innerHTML = `<i class="fas fa-volume-up mr-1"></i> Read Aloud`;
        btn.className = "px-3 py-1.5 rounded-lg text-xs font-semibold bg-violet-50 hover:bg-violet-100 text-violet-700 border border-violet-200 transition";
    }
}

async function sendTopicIntelToAudioRevision(contentMode = "full_explanation") {
    const r = TI_STATE.currentResult;
    if (!r) {
        showToast("Generate a topic explanation first.", "warning");
        return;
    }
    const lang = document.getElementById("ti-audio-lang")?.value || "en";
    const selVal = document.getElementById("ti-subject-select")?.value || "";
    const subjectId = r.subject_info?.id || (selVal ? parseInt(selVal, 10) : null);

    showToast("Generating AI audio revision in Audio Revision Library...", "info");
    try {
        const res = await apiRequest("/topic-intelligence/audio", {
            method: "POST",
            body: JSON.stringify({
                content_mode: contentMode,
                language: lang,
                subject_id: subjectId,
                payload: r,
            }),
        });
        showToast(res.message || "Audio revision ready in Audio Revision Library!", "success");
        if (typeof switchTab === "function" && res.audio?.id) {
            switchTab("audio");
            setTimeout(() => {
                if (typeof playAudioItem === "function") playAudioItem(res.audio.id);
            }, 350);
        }
    } catch (err) {
        showToast(err.message || "Could not generate audio revision.", "error");
    }
}
window.sendTopicIntelToAudioRevision = sendTopicIntelToAudioRevision;

// Smart Follow-Up Learning Actions
async function runTopicFollowUp(action) {
    const r = TI_STATE.currentResult;
    if (!r) {
        showToast("Generate a topic explanation first.", "warning");
        return;
    }
    const panel = document.getElementById("ti-followup-panel");
    const loading = document.getElementById("ti-followup-loading");
    const body = document.getElementById("ti-followup-body");
    const titleEl = document.getElementById("ti-followup-title");
    if (!panel || !loading || !body) return;

    panel.classList.remove("hidden");
    loading.classList.remove("hidden");
    body.innerHTML = "";
    TI_STATE.mcqAnswers = {};
    TI_STATE.flippedCards = {};
    if (titleEl) titleEl.textContent = "Generating follow-up...";
    panel.scrollIntoView({ behavior: "smooth", block: "nearest" });

    try {
        const context = `${r.short_gist || ""}\n\n${r.explanation || ""}`;
        const res = await apiRequest("/topic-intelligence/followup", {
            method: "POST",
            body: JSON.stringify({
                action,
                topic_title: r.title,
                topic_context: context,
                sources: r.sources || [],
            }),
        });
        TI_STATE.currentFollowup = res.result;
        renderTopicFollowUp(res.result);
    } catch (err) {
        body.innerHTML = `<div class="p-3 rounded-lg bg-rose-50 border border-rose-200 text-xs text-rose-700">${_tiEsc(err.message || "Follow-up request failed.")}</div>`;
    } finally {
        loading.classList.add("hidden");
    }
}
window.runTopicFollowUp = runTopicFollowUp;

function renderTopicFollowUp(fu) {
    const titleEl = document.getElementById("ti-followup-title");
    const body = document.getElementById("ti-followup-body");
    if (!body || !fu) return;
    const d = fu.data || {};
    if (titleEl) titleEl.textContent = d.title || "Follow-Up Learning";

    if (fu.action === "mcqs" && Array.isArray(d.mcqs)) {
        body.innerHTML = `
            <div class="space-y-3 mb-3">
                ${d.mcqs.map((q, idx) => `
                    <div class="p-3.5 rounded-xl bg-white border border-slate-200" id="ti-mcq-${idx}">
                        <div class="text-xs font-bold text-slate-900 mb-2">Q${idx + 1}. ${_tiEsc(q.question_text)}</div>
                        <div class="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
                            ${["A", "B", "C", "D"].map(opt => {
                                const txt = q["option_" + opt.toLowerCase()] || "";
                                return `<button type="button" onclick="checkTopicMcq(${idx}, '${opt}', '${_tiEsc(q.correct_option)}')" class="ti-mcq-opt-${idx} text-left px-3 py-2 rounded-lg border border-slate-200 hover:bg-blue-50 text-xs transition" data-opt="${opt}"><strong>${opt}.</strong> ${_tiEsc(txt)}</button>`;
                            }).join("")}
                        </div>
                        <div id="ti-mcq-exp-${idx}" class="hidden mt-2 p-2.5 rounded-lg bg-slate-50 border border-slate-200 text-[11px] text-slate-700"></div>
                    </div>
                `).join("")}
            </div>
            <div class="flex flex-wrap gap-2">
                <button type="button" onclick="saveFollowUpMcqsToQuiz()" class="px-3.5 py-2 bg-emerald-600 hover:bg-emerald-700 text-white rounded-lg text-xs font-bold transition">
                    <i class="fas fa-graduation-cap mr-1"></i> Save MCQs to Quiz Center
                </button>
            </div>
        `;
        return;
    }

    if (fu.action === "flashcards" && Array.isArray(d.flashcards)) {
        body.innerHTML = `
            <p class="text-[11px] text-slate-500 mb-2.5">Tap any flashcard to flip between question and answer.</p>
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
                ${d.flashcards.map((fc, idx) => `
                    <button type="button" onclick="toggleTopicFlashcard(${idx})" id="ti-fc-${idx}" class="text-left p-4 rounded-xl bg-white border border-indigo-200 hover:border-indigo-400 shadow-sm transition min-h-[110px] flex flex-col justify-between">
                        <span class="text-[10px] font-bold uppercase tracking-wide text-indigo-600">Card ${idx + 1} • Question (Tap to flip)</span>
                        <div class="text-xs font-semibold text-slate-900 my-2">${_tiEsc(fc.front)}</div>
                        ${fc.hint ? `<span class="text-[10px] text-slate-400 italic">Hint: ${_tiEsc(fc.hint)}</span>` : `<span></span>`}
                    </button>
                `).join("")}
            </div>
        `;
        return;
    }

    if (fu.action === "questions" && Array.isArray(d.questions)) {
        body.innerHTML = `
            <div class="space-y-2.5 mb-3">
                ${d.questions.map((q, idx) => `
                    <div class="p-3 rounded-xl bg-white border border-slate-200">
                        <div class="flex flex-wrap items-center justify-between gap-2 mb-1">
                            <span class="text-xs font-bold text-slate-900">Q${idx + 1}. ${_tiEsc(q.question)}</span>
                            <span class="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-slate-100 text-slate-600">${_tiEsc(q.type || "Study Question")}</span>
                        </div>
                        ${q.hint ? `<p class="text-[11px] text-slate-600"><strong>Cover:</strong> ${_tiEsc(q.hint)}</p>` : ""}
                    </div>
                `).join("")}
            </div>
            <button type="button" onclick="saveFollowUpAsMemory('Important Questions')" class="px-3.5 py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-bold transition">
                <i class="fas fa-bookmark mr-1"></i> Save Questions to Digital Memory
            </button>
        `;
        return;
    }

    if (fu.action === "diagram") {
        body.innerHTML = `
            <pre class="p-4 rounded-xl bg-slate-900 text-emerald-300 text-[11px] sm:text-xs font-mono overflow-x-auto leading-relaxed whitespace-pre">${_tiEsc(d.content || "")}</pre>
            <div class="mt-3 flex flex-wrap gap-2">
                <button type="button" onclick="saveFollowUpAsMemory('Concepts')" class="px-3 py-1.5 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-semibold transition">
                    <i class="fas fa-bookmark mr-1"></i> Save Diagram to Memory
                </button>
            </div>
        `;
        return;
    }

    // Text follow-ups: simpler, example, exam_answer
    body.innerHTML = `
        <div class="p-4 rounded-xl bg-white border border-slate-200 text-xs text-slate-700 leading-relaxed whitespace-pre-line">${_tiHighlightCitations(d.content || "")}</div>
        <div class="mt-3 flex flex-wrap gap-2">
            <button type="button" onclick="saveFollowUpAsMemory('Notes')" class="px-3 py-1.5 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-semibold transition">
                <i class="fas fa-bookmark mr-1"></i> Save to Digital Memory
            </button>
        </div>
    `;
}

function checkTopicMcq(idx, chosen, correct) {
    const expEl = document.getElementById(`ti-mcq-exp-${idx}`);
    const q = TI_STATE.currentFollowup?.data?.mcqs?.[idx];
    if (!q) return;
    document.querySelectorAll(`.ti-mcq-opt-${idx}`).forEach(btn => {
        const opt = btn.dataset.opt;
        btn.disabled = true;
        if (opt === correct) {
            btn.className = `ti-mcq-opt-${idx} text-left px-3 py-2 rounded-lg border border-emerald-400 bg-emerald-50 text-emerald-900 text-xs font-bold`;
        } else if (opt === chosen && chosen !== correct) {
            btn.className = `ti-mcq-opt-${idx} text-left px-3 py-2 rounded-lg border border-rose-400 bg-rose-50 text-rose-900 text-xs`;
        } else {
            btn.className = `ti-mcq-opt-${idx} text-left px-3 py-2 rounded-lg border border-slate-100 bg-slate-50 text-slate-400 text-xs`;
        }
    });
    if (expEl) {
        const ok = chosen === correct;
        expEl.innerHTML = `<strong class="${ok ? "text-emerald-700" : "text-rose-700"}">${ok ? "Correct!" : `Incorrect — correct answer is ${correct}.`}</strong> ${_tiEsc(q.explanation || "")}`;
        expEl.classList.remove("hidden");
    }
}
window.checkTopicMcq = checkTopicMcq;

function toggleTopicFlashcard(idx) {
    const fc = TI_STATE.currentFollowup?.data?.flashcards?.[idx];
    const el = document.getElementById(`ti-fc-${idx}`);
    if (!fc || !el) return;
    const flipped = !TI_STATE.flippedCards[idx];
    TI_STATE.flippedCards[idx] = flipped;
    if (flipped) {
        el.className = "text-left p-4 rounded-xl bg-emerald-50 border border-emerald-300 shadow-sm transition min-h-[110px] flex flex-col justify-between";
        el.innerHTML = `
            <span class="text-[10px] font-bold uppercase tracking-wide text-emerald-700">Card ${idx + 1} • Answer (Tap to flip back)</span>
            <div class="text-xs font-semibold text-emerald-950 my-2">${_tiEsc(fc.back)}</div>
            <span></span>
        `;
    } else {
        el.className = "text-left p-4 rounded-xl bg-white border border-indigo-200 hover:border-indigo-400 shadow-sm transition min-h-[110px] flex flex-col justify-between";
        el.innerHTML = `
            <span class="text-[10px] font-bold uppercase tracking-wide text-indigo-600">Card ${idx + 1} • Question (Tap to flip)</span>
            <div class="text-xs font-semibold text-slate-900 my-2">${_tiEsc(fc.front)}</div>
            ${fc.hint ? `<span class="text-[10px] text-slate-400 italic">Hint: ${_tiEsc(fc.hint)}</span>` : `<span></span>`}
        `;
    }
}
window.toggleTopicFlashcard = toggleTopicFlashcard;

async function saveFollowUpMcqsToQuiz() {
    const r = TI_STATE.currentResult;
    const mcqs = TI_STATE.currentFollowup?.data?.mcqs || [];
    if (!r || !mcqs.length) return;
    try {
        const res = await apiRequest("/topic-intelligence/save-mcqs", {
            method: "POST",
            body: JSON.stringify({
                topic_title: r.title,
                subject_id: r.subject_info?.id || null,
                mcqs,
            }),
        });
        showToast(res.message, "success");
    } catch (err) {
        showToast(err.message || "Could not save MCQs.", "error");
    }
}
window.saveFollowUpMcqsToQuiz = saveFollowUpMcqsToQuiz;

async function saveFollowUpAsMemory(memType) {
    const r = TI_STATE.currentResult;
    const fu = TI_STATE.currentFollowup;
    if (!r || !fu) return;
    const d = fu.data || {};
    let content = d.content || "";
    if (fu.action === "questions" && Array.isArray(d.questions)) {
        content = d.questions.map((q, i) => `Q${i + 1}. ${q.question}\nCover: ${q.hint || ""}`).join("\n\n");
    }
    try {
        const res = await apiRequest("/topic-intelligence/save-memory", {
            method: "POST",
            body: JSON.stringify({
                title: `${r.title} — ${d.title || fu.action}`,
                memory_type: memType,
                subject_id: r.subject_info?.id || null,
                content,
                summary: `${d.title || fu.action} for ${r.title}`,
                tags: ["Topic Intelligence", fu.action, r.title],
                sources: r.sources || [],
            }),
        });
        showToast(res.message, res.duplicate ? "info" : "success");
    } catch (err) {
        showToast(err.message || "Could not save follow-up.", "error");
    }
}
window.saveFollowUpAsMemory = saveFollowUpAsMemory;
