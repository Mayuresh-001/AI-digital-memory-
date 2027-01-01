/**
 * AI Digital Memory Engine - Frontend Module & Client-Side Vector RAG Bridge
 * =========================================================================
 * Works seamlessly with the FastAPI + SQLite3 backend (/api/memory-engine/*)
 * and provides a genuine localStorage + vector-similarity engine for static
 * GitHub Pages hosting (zero fake answers, zero hardcoded memories).
 */

const ME_STATE = {
    activeSubTab: "memories",
    overview: null,
    memories: [],
    documents: [],
    subjects: [],
    topics: [],
    activeTag: "",
    activeSubjectPill: "",
    assistantHistory: [],
};

function resetMemoryEngineState() {
    ME_STATE.activeSubTab = "memories";
    ME_STATE.overview = null;
    ME_STATE.memories = [];
    ME_STATE.documents = [];
    ME_STATE.subjects = [];
    ME_STATE.topics = [];
    ME_STATE.activeTag = "";
    ME_STATE.activeSubjectPill = "";
    ME_STATE.assistantHistory = [];
    ["me-memories-list", "me-docs-list", "me-assistant-messages", "me-search-results"].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.innerHTML = "";
    });
    ["me-stat-memories", "me-stat-docs", "me-stat-chunks", "me-stat-embeddings"].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.textContent = "0";
    });
}
window.resetMemoryEngineState = resetMemoryEngineState;

const ME_ALLOWED_EXTS = [".pdf", ".docx", ".pptx", ".ppt", ".txt", ".md", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif"];
const ME_MAX_BYTES = 15 * 1024 * 1024;
const ME_VEC_DIMS = 384;

const ME_STOPWORDS = new Set([
    "a","an","the","is","are","was","were","be","been","being","have","has","had",
    "do","does","did","will","would","could","should","may","might","must","can",
    "to","of","in","for","on","with","at","by","from","as","into","and","but","or",
    "if","then","when","where","why","how","all","any","both","each","more","most",
    "some","such","no","not","only","same","so","than","too","very","that","this",
    "these","those","it","its","we","our","you","your","they","their","what","which",
    "who","about","also","used","using","use","explain","tell","give","show","find",
    "list","summarize","summary","compare","previous","new","document","notes","note",
    "saved","study","studied","remember","memory","memories","yesterday","today","last",
    "month","week","my","me","i","please","everything","concept","concepts","topic",
    "formulas","formula","definitions","definition","file","pdf","docx","pptx","txt"
]);

const ME_SYNONYMS = {
    ml: "machine learning supervised model",
    nn: "neural network backpropagation activation",
    backprop: "backpropagation chain rule gradient derivative",
    ols: "ordinary least squares linear regression beta",
    svm: "support vector machine hyperplane kernel",
    dp: "dynamic programming memoization knapsack",
    dbms: "database management system sql normalization acid transaction",
    db: "database dbms sql schema table",
    os: "operating system process thread deadlock scheduling paging",
    prob: "probability distribution bayes variance expectation",
    linalg: "linear algebra matrix vector eigenvalue determinant",
    grad: "gradient descent learning rate derivative",
};

// -------------------------------------------------------------------------
// SHARED VECTOR & NLP HELPERS (used in GitHub Pages static mode)
// -------------------------------------------------------------------------
function meHashToken(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i++) {
        h ^= str.charCodeAt(i);
        h = Math.imul(h, 16777619);
    }
    return Math.abs(h) % ME_VEC_DIMS;
}

function meExpandText(text) {
    const low = String(text || "").toLowerCase();
    const toks = low.match(/[a-z0-9]+/g) || [];
    const extra = [];
    toks.forEach(t => { if (ME_SYNONYMS[t]) extra.push(ME_SYNONYMS[t]); });
    return extra.length ? `${text} ${extra.join(" ")}` : String(text || "");
}

function meComputeEmbedding(text) {
    const vec = new Array(ME_VEC_DIMS).fill(0);
    const expanded = meExpandText(text).toLowerCase();
    const tokens = (expanded.match(/[a-z0-9_+\-]{2,}/g) || []).filter(t => !ME_STOPWORDS.has(t));
    if (!tokens.length) return vec;
    tokens.forEach((tok, idx) => {
        const addSigned = (key, weight) => {
            const h = meHashToken(key + ":val");
            const s = (meHashToken(key + ":sgn") % 2 === 0) ? 1 : -1;
            vec[h] += s * weight;
        };
        addSigned("w:" + tok, 1.0);
        if (idx + 1 < tokens.length) {
            addSigned("b:" + tok + "_" + tokens[idx + 1], 0.7);
        }
        if (tok.length >= 4) {
            for (let i = 0; i <= tok.length - 3; i++) {
                addSigned("c:" + tok.slice(i, i + 3), 0.25);
            }
        }
    });
    let norm = 0;
    for (let i = 0; i < vec.length; i++) norm += vec[i] * vec[i];
    norm = Math.sqrt(norm);
    if (norm > 0) for (let i = 0; i < vec.length; i++) vec[i] = Number((vec[i] / norm).toFixed(5));
    return vec;
}

function meCosineSim(a, b) {
    if (!a || !b || a.length !== b.length) return 0;
    let dot = 0, na = 0, nb = 0;
    for (let i = 0; i < a.length; i++) {
        dot += a[i] * b[i];
        na += a[i] * a[i];
        nb += b[i] * b[i];
    }
    if (!na || !nb) return 0;
    return dot / (Math.sqrt(na) * Math.sqrt(nb));
}

function meSplitSentences(text) {
    return String(text || "")
        .replace(/\r\n/g, "\n")
        .split(/\n+/)
        .flatMap(ln => ln.trim().split(/(?<=[.!?])\s+(?=[A-Z0-9])/))
        .map(s => s.trim())
        .filter(Boolean);
}

function meSummarize(text, maxSents = 3) {
    const sents = meSplitSentences(text).filter(s => s.length >= 25 && s.length <= 320);
    if (!sents.length) {
        const clean = String(text || "").replace(/\s+/g, " ").trim();
        return clean.slice(0, 320) + (clean.length > 320 ? "..." : "");
    }
    if (sents.length <= maxSents) return sents.join(" ");
    const freq = {};
    sents.forEach(s => {
        (s.toLowerCase().match(/[a-z]{3,}/g) || []).forEach(w => {
            if (!ME_STOPWORDS.has(w)) freq[w] = (freq[w] || 0) + 1;
        });
    });
    const scored = sents.map((s, idx) => {
        const ws = (s.toLowerCase().match(/[a-z]{3,}/g) || []).filter(w => !ME_STOPWORDS.has(w));
        let sc = ws.reduce((acc, w) => acc + (freq[w] || 0), 0) / Math.sqrt(ws.length + 2);
        if (idx < 2) sc *= 1.25;
        return { idx, s, sc };
    });
    return scored.sort((a, b) => b.sc - a.sc).slice(0, maxSents).sort((a, b) => a.idx - b.idx).map(x => x.s).join(" ");
}

function meExtractConcepts(text, maxItems = 8) {
    const counts = {};
    (String(text || "").toLowerCase().match(/[a-z][a-z0-9\-]{3,}/g) || []).forEach(w => {
        if (!ME_STOPWORDS.has(w)) counts[w] = (counts[w] || 0) + 1;
    });
    return Object.entries(counts)
        .sort((a, b) => b[1] - a[1])
        .slice(0, maxItems)
        .map(([w]) => w.charAt(0).toUpperCase() + w.slice(1));
}

function meExtractFormulas(text, maxItems = 8) {
    const eqs = [];
    const seen = new Set();
    String(text || "").split(/\r?\n/).forEach(raw => {
        const line = raw.replace(/^[•*\-\s]+/, "").trim();
        if (line.length < 5 || line.length > 160 || /https?:\/\//i.test(line)) return;
        if (/[=∑∫∂√±≈≤≥βθλσ]|\bO\([^)]+\)|\^[A-Za-z0-9]/.test(line)) {
            const k = line.toLowerCase();
            if (!seen.has(k) && eqs.length < maxItems) {
                seen.add(k);
                eqs.push(line);
            }
        }
    });
    return eqs;
}

function meExtractDefinitions(text, maxItems = 6) {
    const defs = [];
    const seen = new Set();
    meSplitSentences(text).forEach(s => {
        if (defs.length >= maxItems || s.length < 20 || s.length > 260) return;
        const m = s.match(/^([A-Z][A-Za-z0-9\s\-]{2,42}?)\s+(?:is defined as|refers to|is a method|is an algorithm|measures|represents)\s+([^.]{12,200}\.?)/i);
        if (m) {
            const term = m[1].trim();
            if (!seen.has(term.toLowerCase())) {
                seen.add(term.toLowerCase());
                defs.push({ term, definition: m[2].trim() });
            }
        }
    });
    return defs;
}

function meChunkText(text, maxChars = 580) {
    const paras = String(text || "").split(/\n{2,}/).map(p => p.trim()).filter(Boolean);
    const chunks = [];
    let buf = "";
    const flush = () => {
        if (buf.trim()) chunks.push({ chunk_index: chunks.length, chunk_label: `Section ${chunks.length + 1}`, content: buf.trim() });
        buf = "";
    };
    paras.forEach(p => {
        if ((buf + "\n\n" + p).length <= maxChars) {
            buf = buf ? `${buf}\n\n${p}` : p;
        } else {
            flush();
            if (p.length <= maxChars) buf = p;
            else {
                for (let i = 0; i < p.length; i += maxChars - 80) {
                    chunks.push({ chunk_index: chunks.length, chunk_label: `Section ${chunks.length + 1}`, content: p.slice(i, i + maxChars).trim() });
                }
            }
        }
    });
    flush();
    return chunks;
}

function meParseTemporal(query) {
    const q = String(query || "").toLowerCase();
    const now = new Date();
    const fmt = d => d.toISOString().split("T")[0];
    if (q.includes("today")) return { start: fmt(now), end: fmt(now), label: "today" };
    if (q.includes("yesterday")) {
        const y = new Date(now.getTime() - 86400000);
        return { start: fmt(y), end: fmt(y), label: "yesterday" };
    }
    if (q.includes("last week") || q.includes("past week")) {
        return { start: fmt(new Date(now.getTime() - 7 * 86400000)), end: fmt(now), label: "last week" };
    }
    if (q.includes("last month") || q.includes("past month")) {
        return { start: fmt(new Date(now.getTime() - 35 * 86400000)), end: fmt(now), label: "last month" };
    }
    if (q.includes("this month")) {
        return { start: fmt(new Date(now.getFullYear(), now.getMonth(), 1)), end: fmt(now), label: "this month" };
    }
    return { start: null, end: null, label: "" };
}

function meExtractTextFromDataUrlClient(name, dataUrl) {
    const ext = (name.slice(name.lastIndexOf(".")) || "").toLowerCase();
    const base64 = dataUrl.includes(",") ? dataUrl.split(",", 2)[1] : dataUrl;
    const bin = atob(base64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);

    if (ext === ".txt" || ext === ".md") {
        return { text: new TextDecoder("utf-8", { fatal: false }).decode(bytes).trim(), extractor: "browser-text" };
    }
    if (ext === ".pdf") {
        // Lightweight browser text-stream extractor for uncompressed/selectable PDF text
        const latin = new TextDecoder("latin1").decode(bytes);
        const matches = [];
        const re = /\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*Tj/g;
        let m;
        while ((m = re.exec(latin)) !== null) {
            const clean = m[1].replace(/\\n/g, "\n").replace(/\\r/g, " ").replace(/\\\(/g, "(").replace(/\\\)/g, ")").trim();
            if (clean.length > 1) matches.push(clean);
        }
        const extracted = matches.join(" ").replace(/\s+/g, " ").trim();
        if (extracted.length < 10) {
            throw new Error("Compressed or scanned PDFs require the FastAPI backend (python run.py) for full FlateDecode extraction. Plain TXT/MD and uncompressed PDFs work directly in static GitHub Pages mode.");
        }
        return { text: extracted, extractor: "browser-pdf-stream" };
    }
    throw new Error(`${ext.toUpperCase()} extraction requires running the FastAPI backend (python run.py). In GitHub Pages static mode, upload TXT/MD or uncompressed PDF files.`);
}

// -------------------------------------------------------------------------
// API WRAPPER (uses real FastAPI backend; authentic LocalDB fallback on static host)
// -------------------------------------------------------------------------
async function meRequest(path, options = {}) {
    if (typeof IS_STATIC_HOST !== "undefined" && IS_STATIC_HOST) {
        return meLocalHandle(path, options);
    }
    try {
        return await apiRequest(`/memory-engine${path}`, options);
    } catch (err) {
        if (err && err.isHttpError) throw err;
        return meLocalHandle(path, options);
    }
}

function _meLoad(key) {
    try { return JSON.parse(localStorage.getItem(key) || "[]"); } catch { return []; }
}
function _meSave(key, val) {
    localStorage.setItem(key, JSON.stringify(val));
}

function meLocalHandle(rawPath, options = {}) {
    const sid = state.student ? state.student.id : null;
    if (!sid) throw new Error("Authentication required. Please log in.");
    const wid = state.student ? (state.student.workspace_id || sid) : null;
    const method = (options.method || "GET").toUpperCase();
    const [path, qs] = rawPath.split("?");
    const params = new URLSearchParams(qs || "");
    const body = options.body ? (typeof options.body === "string" ? JSON.parse(options.body) : options.body) : {};

    let memories = _meLoad("adm_me_memories");
    let docs = _meLoad("adm_me_documents");
    let chunks = _meLoad("adm_me_chunks");
    let embeddings = _meLoad("adm_me_embeddings");
    const sameTenant = (rec) => rec.student_id === sid && (rec.workspace_id === undefined || rec.workspace_id === null || rec.workspace_id === wid);
    const subjects = _meLoad("adm_subjects").filter(sameTenant);
    const topics = _meLoad("adm_topics").filter(sameTenant);
    const sessions = _meLoad("adm_sessions").filter(sameTenant);

    const enrichMem = (m) => {
        const sub = subjects.find(s => s.id === m.subject_id) || {};
        const top = topics.find(t => t.id === m.topic_id) || {};
        return { ...m, subject_name: sub.name || "General", subject_color: sub.color || "#2563eb", topic_title: top.title || "" };
    };

    const reindexMem = (mem) => {
        embeddings = embeddings.filter(e => !(e.student_id === sid && e.target_type === "memory" && e.target_id === mem.id));
        const vec = meComputeEmbedding(`${mem.title} ${mem.content} ${(mem.tags || []).join(" ")}`);
        embeddings.push({ student_id: sid, target_type: "memory", target_id: mem.id, model_name: "browser-hash-128", dimensions: ME_VEC_DIMS, vector: vec });
        _meSave("adm_me_embeddings", embeddings);
    };

    const myMems = memories.filter(sameTenant).map(enrichMem);
    const myDocs = docs.filter(sameTenant);
    const myChunks = chunks.filter(sameTenant);
    const myEmbeds = embeddings.filter(sameTenant);

    if (path === "/overview" && method === "GET") {
        const bySubMap = {};
        myMems.forEach(m => {
            const k = m.subject_id || 0;
            if (!bySubMap[k]) bySubMap[k] = { subject_id: k, subject_name: m.subject_name || "General / Unassigned", subject_color: m.subject_color || "#64748b", memory_count: 0 };
            bySubMap[k].memory_count++;
        });
        return {
            status: "success",
            stats: { total_memories: myMems.length, total_documents: myDocs.length, total_chunks: myChunks.length, total_embeddings: myEmbeds.length, embedding_model: "browser-hash-128", llm_mode: "local-grounded-rag" },
            by_subject: Object.values(bySubMap).sort((a, b) => b.memory_count - a.memory_count),
            recent_memories: myMems.slice(0, 6),
        };
    }

    if (path === "/memories" && method === "GET") {
        const s = (params.get("search") || "").toLowerCase();
        const subId = params.get("subject_id") ? parseInt(params.get("subject_id")) : null;
        const mType = params.get("memory_type") || "";
        const sem = (params.get("semester") || "").toLowerCase();
        const tag = (params.get("tag") || "").toLowerCase();
        const filtered = myMems.filter(m => {
            if (subId && m.subject_id !== subId) return false;
            if (mType && m.memory_type !== mType) return false;
            if (sem && (m.semester || "").toLowerCase() !== sem) return false;
            if (tag && !(m.tags || []).some(t => t.toLowerCase() === tag)) return false;
            if (s && !`${m.title} ${m.content} ${m.summary}`.toLowerCase().includes(s)) return false;
            return true;
        });
        const allTags = [...new Set(myMems.flatMap(m => m.tags || []))].sort();
        const allSems = [...new Set(myMems.map(m => m.semester).filter(Boolean))].sort();
        return { status: "success", memories: filtered, available_tags: allTags, available_semesters: allSems };
    }

    if (path === "/memories" && method === "POST") {
        const reqSubId = body.subject_id ? Number(body.subject_id) : null;
        const reqTopId = body.topic_id ? Number(body.topic_id) : null;
        const validSub = reqSubId ? subjects.find(s => s.id === reqSubId) : null;
        const validTop = reqTopId ? topics.find(t => t.id === reqTopId) : null;
        const id = Date.now();
        const mem = {
            id, student_id: sid, workspace_id: wid,
            subject_id: validSub ? validSub.id : null,
            topic_id: validTop ? validTop.id : null,
            semester: (body.semester || "").trim(),
            title: (body.title || "").trim(),
            content: (body.content || "").trim(),
            summary: meSummarize(body.content || "", 2),
            memory_type: body.memory_type || "Notes",
            tags: (body.tags || []).map(t => String(t).trim()).filter(Boolean),
            sources: [{ source_label: "Manual Entry", excerpt: String(body.content || "").slice(0, 200) }],
            study_date: body.study_date || new Date().toISOString().split("T")[0],
            created_at: new Date().toISOString(),
            updated_at: new Date().toISOString(),
        };
        memories.unshift(mem);
        _meSave("adm_me_memories", memories);
        reindexMem(mem);
        return { status: "success", message: "Academic memory saved and indexed.", memory: enrichMem(mem) };
    }

    if (path.startsWith("/memories/") && method === "GET") {
        const id = parseInt(path.split("/")[2]);
        const found = myMems.find(m => m.id === id);
        if (!found) throw new Error("Memory not found.");
        return { status: "success", memory: found };
    }

    if (path === "/memories/" + path.split("/")[2] && method === "PUT") {
        const id = parseInt(path.split("/")[2]);
        const idx = memories.findIndex(m => m.id === id && m.student_id === sid);
        if (idx === -1) throw new Error("Memory not found.");
        const safeSubId = body.subject_id !== undefined
            ? (subjects.find(s => s.id === Number(body.subject_id))?.id || null)
            : memories[idx].subject_id;
        const safeTopId = body.topic_id !== undefined
            ? (topics.find(t => t.id === Number(body.topic_id))?.id || null)
            : memories[idx].topic_id;
        const updated = { ...memories[idx], ...body, id: memories[idx].id, student_id: sid, subject_id: safeSubId, topic_id: safeTopId, summary: meSummarize(body.content ?? memories[idx].content, 2), updated_at: new Date().toISOString() };
        memories[idx] = updated;
        _meSave("adm_me_memories", memories);
        reindexMem(updated);
        return { status: "success", message: "Memory updated and re-indexed.", memory: enrichMem(updated) };
    }

    if (path.startsWith("/memories/") && method === "DELETE") {
        const id = parseInt(path.split("/")[2]);
        memories = memories.filter(m => !(m.id === id && m.student_id === sid));
        embeddings = embeddings.filter(e => !(e.student_id === sid && e.target_type === "memory" && e.target_id === id));
        _meSave("adm_me_memories", memories);
        _meSave("adm_me_embeddings", embeddings);
        return { status: "success", message: "Memory deleted." };
    }

    if (path === "/documents" && method === "GET") {
        return { status: "success", documents: myDocs.map(d => { const c = { ...d }; delete c.raw_data; return c; }) };
    }

    if (path === "/documents/upload" && method === "POST") {
        const name = String(body.name || "document.txt");
        const ext = (name.slice(name.lastIndexOf(".")) || "").toLowerCase();
        if (!ME_ALLOWED_EXTS.includes(ext)) throw new Error(`Unsupported file format '${ext}'. Allowed: PDF, DOCX, PPTX, PPT, TXT, MD.`);
        const docId = Date.now();
        try {
            const { text, extractor } = meExtractTextFromDataUrlClient(name, body.data || "");
            const summary = meSummarize(text, 4);
            const concepts = meExtractConcepts(text, 8);
            const definitions = meExtractDefinitions(text, 6);
            const formulas = meExtractFormulas(text, 8);
            const docChunks = meChunkText(text, 580);
            const validDocSub = body.subject_id ? subjects.find(s => s.id === Number(body.subject_id)) : null;
            const doc = {
                id: docId, student_id: sid, workspace_id: wid, subject_id: validDocSub ? validDocSub.id : null, semester: body.semester || "",
                original_filename: name, file_ext: ext, file_size: body.size || 0, raw_data: body.data || "",
                extracted_text: text, summary, key_concepts: concepts, definitions, formulas,
                processing_status: "completed", extractor_used: extractor, char_count: text.length,
                chunk_count: docChunks.length, memory_count: 1 + (definitions.length ? 1 : 0) + (formulas.length ? 1 : 0),
                uploaded_at: new Date().toISOString(),
            };
            docs.unshift(doc);
            _meSave("adm_me_documents", docs);

            const baseTitle = name.replace(/\.[^/.]+$/, "").replace(/_/g, " ");
            const today = new Date().toISOString().split("T")[0];
            const makeDocMem = (title, content, mType, extraTags) => {
                const mid = Date.now() + Math.floor(Math.random() * 10000);
                const m = {
                    id: mid, student_id: sid, subject_id: body.subject_id || null, semester: body.semester || "",
                    title, content, summary: meSummarize(content, 2), memory_type: mType,
                    tags: [...new Set([...(body.tags || []), ext.slice(1).toUpperCase(), ...extraTags])],
                    sources: [{ document_id: docId, original_filename: name, source_label: name, excerpt: content.slice(0, 200) }],
                    study_date: today, created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
                };
                memories.unshift(m);
                reindexMem(m);
            };
            makeDocMem(`${baseTitle} — Summary`, `${summary}\n\nKey Concepts: ${concepts.join(", ")}`, "Notes", ["Summary"]);
            if (definitions.length) makeDocMem(`${baseTitle} — Key Definitions`, definitions.map(d => `- ${d.term}: ${d.definition}`).join("\n"), "Concepts", ["Definitions"]);
            if (formulas.length) makeDocMem(`${baseTitle} — Formulas & Equations`, formulas.map(f => `- ${f}`).join("\n"), "Formulas", ["Formulas"]);
            _meSave("adm_me_memories", memories);

            docChunks.forEach((ch, idx) => {
                const cid = docId + idx + 1;
                chunks.push({ id: cid, student_id: sid, document_id: docId, ...ch });
                embeddings.push({ student_id: sid, target_type: "chunk", target_id: cid, model_name: "browser-hash-128", dimensions: ME_VEC_DIMS, vector: meComputeEmbedding(`${name} ${ch.content}`) });
            });
            _meSave("adm_me_chunks", chunks);
            _meSave("adm_me_embeddings", embeddings);
            return { status: "success", message: `Processed '${name}': extracted ${docChunks.length} chunks.`, document: doc };
        } catch (err) {
            const failDoc = { id: docId, student_id: sid, original_filename: name, file_ext: ext, file_size: body.size || 0, processing_status: "failed", error_message: err.message, uploaded_at: new Date().toISOString(), key_concepts: [], definitions: [], formulas: [], chunk_count: 0, memory_count: 0 };
            docs.unshift(failDoc);
            _meSave("adm_me_documents", docs);
            return { status: "partial_error", message: `Uploaded '${name}', processing note: ${err.message}`, document: failDoc };
        }
    }

    if (path.startsWith("/documents/") && method === "GET") {
        const id = parseInt(path.split("/")[2]);
        const d = myDocs.find(x => x.id === id);
        if (!d) throw new Error("Document not found.");
        const linked = myMems.filter(m => (m.sources || []).some(s => s.document_id === id));
        return { status: "success", document: { ...d, chunks: myChunks.filter(c => c.document_id === id), linked_memories: linked } };
    }

    if (path.startsWith("/documents/") && method === "DELETE") {
        const id = parseInt(path.split("/")[2]);
        const removedChunkIds = new Set(chunks.filter(c => c.document_id === id && c.student_id === sid).map(c => c.id));
        docs = docs.filter(d => !(d.id === id && d.student_id === sid));
        chunks = chunks.filter(c => !(c.document_id === id && c.student_id === sid));
        embeddings = embeddings.filter(e => !(e.student_id === sid && e.target_type === "chunk" && removedChunkIds.has(e.target_id)));
        _meSave("adm_me_documents", docs);
        _meSave("adm_me_chunks", chunks);
        _meSave("adm_me_embeddings", embeddings);
        return { status: "success", message: "Document deleted." };
    }

    if (path === "/search" && method === "POST") {
        const q = String(body.query || "").trim();
        const qv = meComputeEmbedding(q);
        const temp = meParseTemporal(q);
        const results = [];
        myMems.forEach(m => {
            const ev = myEmbeds.find(e => e.target_type === "memory" && e.target_id === m.id);
            let sim = meCosineSim(qv, ev ? ev.vector : meComputeEmbedding(`${m.title} ${m.content}`));
            const dt = m.study_date || (m.created_at || "").slice(0, 10);
            if (temp.start && dt >= temp.start && dt <= temp.end) sim = Math.min(0.99, sim + 0.2);
            results.push({ source_type: "memory", source_id: m.id, memory_id: m.id, document_id: (m.sources?.[0]?.document_id) || null, title: m.title, memory_type: m.memory_type, subject_name: m.subject_name, date: dt, excerpt: (m.summary || m.content).slice(0, 240), full_content: m.content, similarity: sim, similarity_pct: Math.round(sim * 100) });
        });
        myChunks.forEach(c => {
            const doc = myDocs.find(d => d.id === c.document_id);
            if (!doc) return;
            const ev = myEmbeds.find(e => e.target_type === "chunk" && e.target_id === c.id);
            const sim = meCosineSim(qv, ev ? ev.vector : meComputeEmbedding(c.content));
            results.push({ source_type: "document", source_id: doc.id, document_id: doc.id, memory_id: null, title: `${doc.original_filename} (${c.chunk_label})`, memory_type: "Document", subject_name: "Uploaded Document", date: (doc.uploaded_at || "").slice(0, 10), excerpt: c.content.slice(0, 240), full_content: c.content, similarity: sim, similarity_pct: Math.round(sim * 100) });
        });
        sessions.forEach(ss => {
            const top = topics.find(t => t.id === ss.topic_id) || {};
            const sub = subjects.find(s => s.id === top.subject_id) || {};
            let sim = meCosineSim(qv, meComputeEmbedding(`${top.title} ${sub.name} ${ss.notes} ${top.notes}`));
            if (temp.start && ss.study_date >= temp.start && ss.study_date <= temp.end) sim = Math.min(0.99, sim + 0.25);
            results.push({ source_type: "session", source_id: ss.id, title: `Study Session: ${top.title || "Topic"}`, memory_type: "Study Session", subject_name: sub.name || "General", date: ss.study_date, excerpt: `Studied ${ss.duration_minutes} mins • Score: ${ss.quiz_score}% • ${ss.notes || ""}`.slice(0, 240), full_content: `${top.title || ""}. ${ss.notes || ""} ${top.notes || ""}`, similarity: sim, similarity_pct: Math.round(sim * 100) });
        });
        results.sort((a, b) => b.similarity - a.similarity);
        return { status: "success", query: q, temporal_filter: temp.label, model: "browser-hash-384", results: results.filter(r => r.similarity >= 0.24).slice(0, body.limit || 12) };
    }

    if (path === "/assistant" && method === "POST") {
        const searchRes = meLocalHandle("/search", { method: "POST", body: { query: body.question, limit: 6 } });
        const hits = searchRes.results;
        if (!hits.length) {
            return { status: "success", found: false, mode: "local-grounded-rag", answer: "I could not find relevant information about that in your saved memories, study sessions, or uploaded documents.", citations: [] };
        }
        const lines = hits.slice(0, 4).map((h, i) => `**${i + 1}. ${h.title}** (${h.memory_type} • ${h.similarity_pct}% match)\n> ${meSummarize(h.full_content, 2)} [Source ${i + 1}]`);
        return { status: "success", found: true, mode: "local-grounded-rag", answer: `Here is what I found in your saved records:\n\n${lines.join("\n\n")}`, citations: hits.slice(0, 4) };
    }

    if (path === "/sync-sessions" && method === "POST") {
        let imported = 0;
        sessions.forEach(ss => {
            if (memories.some(m => m.student_id === sid && (m.sources || []).some(src => src.session_id === ss.id))) return;
            const top = topics.find(t => t.id === ss.topic_id) || {};
            const content = [ss.notes, top.notes].filter(Boolean).join("\n") || `Study session on ${ss.study_date}`;
            const mem = {
                id: Date.now() + imported + Math.floor(Math.random() * 1000),
                student_id: sid, subject_id: top.subject_id || null, topic_id: ss.topic_id || null, semester: "",
                title: `${top.title || "Topic"} (Session ${ss.study_date})`, content, summary: meSummarize(content, 2),
                memory_type: "Personal Study Insights", tags: ["Study Session", ss.difficulty || "Medium"],
                sources: [{ session_id: ss.id, source_label: `Study Session (${ss.study_date})`, excerpt: content.slice(0, 200) }],
                study_date: ss.study_date, created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
            };
            memories.unshift(mem);
            reindexMem(mem);
            imported++;
        });
        _meSave("adm_me_memories", memories);
        return { status: "success", imported_count: imported, message: imported ? `Imported ${imported} study session(s).` : "All study sessions are already synced." };
    }

    throw new Error(`Unsupported Memory Engine route: ${method} ${path}`);
}

// -------------------------------------------------------------------------
// UI LOADERS & CONTROLLERS
// -------------------------------------------------------------------------
async function loadMemoryEngine() {
    try {
        const [subRes, topRes] = await Promise.all([apiRequest("/subjects"), apiRequest("/topics")]);
        ME_STATE.subjects = subRes.subjects || [];
        ME_STATE.topics = topRes.topics || [];
        populateMeSubjectSelects();
    } catch (e) {}
    await loadMeOverview();
    switchMemorySubTab(ME_STATE.activeSubTab || "memories");
}

function populateMeSubjectSelects() {
    const opts = ME_STATE.subjects.map(s => `<option value="${s.id}">${escapeHtml(s.name)}</option>`).join("");
    const filterEl = document.getElementById("me-filter-subject");
    if (filterEl) {
        const prev = filterEl.value;
        filterEl.innerHTML = `<option value="">All Subjects</option>${opts}`;
        filterEl.value = prev;
    }
    const docEl = document.getElementById("me-doc-subject");
    if (docEl) docEl.innerHTML = `<option value="">Auto-detect Subject</option>${opts}`;
    const formEl = document.getElementById("me-form-subject");
    if (formEl) formEl.innerHTML = `<option value="">General</option>${opts}`;
}

function populateMeTopicOptions(subjectId, selectedTopicId = "") {
    const topicEl = document.getElementById("me-form-topic");
    if (!topicEl) return;
    const list = subjectId ? ME_STATE.topics.filter(t => String(t.subject_id) === String(subjectId)) : ME_STATE.topics;
    topicEl.innerHTML = `<option value="">None</option>` + list.map(t => `<option value="${t.id}">${escapeHtml(t.title)}</option>`).join("");
    if (selectedTopicId) topicEl.value = String(selectedTopicId);
}

function switchMemorySubTab(tab) {
    ME_STATE.activeSubTab = tab;
    document.querySelectorAll(".me-subtab-btn").forEach(btn => {
        if (btn.dataset.meTab === tab) {
            btn.className = "me-subtab-btn whitespace-nowrap px-3.5 py-2 rounded-lg text-xs font-bold bg-white text-blue-700 shadow-sm flex items-center gap-1.5 transition";
        } else {
            btn.className = "me-subtab-btn whitespace-nowrap px-3.5 py-2 rounded-lg text-xs font-semibold text-slate-600 hover:text-slate-900 flex items-center gap-1.5 transition";
        }
    });
    document.querySelectorAll(".me-panel").forEach(p => p.classList.add("hidden"));
    const target = document.getElementById(`me-panel-${tab}`);
    if (target) target.classList.remove("hidden");

    if (tab === "memories") loadMemoriesList();
    else if (tab === "documents") loadMeDocuments();
    else if (tab === "assistant") loadMeAssistantDocsDropdown();
    else if (tab === "sessions") loadMemorySessions();
}

async function loadMeOverview() {
    try {
        const res = await meRequest("/overview");
        ME_STATE.overview = res;
        const st = res.stats || {};
        const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
        set("me-stat-memories", st.total_memories || 0);
        set("me-stat-docs", st.total_documents || 0);
        set("me-stat-chunks", st.total_chunks || 0);
        set("me-stat-embeddings", st.total_embeddings || 0);

        const badge = document.getElementById("me-mode-badge");
        if (badge) {
            badge.innerHTML = st.llm_mode === "gemini-rag"
                ? '<i class="fas fa-sparkles mr-1"></i> Gemini + Vector RAG'
                : '<i class="fas fa-vector-square mr-1"></i> Local Vector RAG';
        }

        const pillWrap = document.getElementById("me-subject-pills");
        if (pillWrap) {
            const bySub = res.by_subject || [];
            if (!bySub.length) {
                pillWrap.innerHTML = "";
            } else {
                const allActive = !ME_STATE.activeSubjectPill;
                pillWrap.innerHTML = `
                    <button onclick="filterMeBySubjectPill('')" class="px-3 py-1 rounded-full text-xs font-semibold transition ${allActive ? "bg-blue-600 text-white" : "bg-white text-slate-600 border border-slate-200 hover:bg-slate-50"}">
                        All (${st.total_memories || 0})
                    </button>` + bySub.map(s => `
                    <button onclick="filterMeBySubjectPill('${s.subject_id || ""}')" class="px-3 py-1 rounded-full text-xs font-semibold transition flex items-center gap-1.5 ${String(ME_STATE.activeSubjectPill) === String(s.subject_id || "") ? "bg-blue-600 text-white" : "bg-white text-slate-600 border border-slate-200 hover:bg-slate-50"}">
                        <span class="w-2 h-2 rounded-full" style="background:${escapeHtml(s.subject_color || "#64748b")}"></span>
                        ${escapeHtml(s.subject_name)} (${s.memory_count})
                    </button>`).join("");
            }
        }
    } catch (e) {}
}

function filterMeBySubjectPill(subId) {
    ME_STATE.activeSubjectPill = subId;
    const sel = document.getElementById("me-filter-subject");
    if (sel) sel.value = subId;
    loadMeOverview();
    loadMemoriesList();
}

function filterMeByTag(tag) {
    ME_STATE.activeTag = ME_STATE.activeTag === tag ? "" : tag;
    loadMemoriesList();
}

function meTypeBadgeClass(type) {
    const map = {
        "Notes": "bg-blue-50 text-blue-700 border-blue-200",
        "Concepts": "bg-purple-50 text-purple-700 border-purple-200",
        "Formulas": "bg-amber-50 text-amber-800 border-amber-200",
        "Important Questions": "bg-rose-50 text-rose-700 border-rose-200",
        "Personal Study Insights": "bg-emerald-50 text-emerald-700 border-emerald-200",
    };
    return map[type] || "bg-slate-100 text-slate-700 border-slate-200";
}

async function loadMemoriesList() {
    const grid = document.getElementById("me-memories-grid");
    if (!grid) return;
    grid.innerHTML = `<div class="col-span-full py-10 text-center text-xs text-slate-400"><i class="fas fa-spinner fa-spin mr-1.5"></i> Loading memories...</div>`;

    const params = new URLSearchParams();
    const search = document.getElementById("me-filter-search")?.value || "";
    const subject_id = document.getElementById("me-filter-subject")?.value || "";
    const memory_type = document.getElementById("me-filter-type")?.value || "";
    const semester = document.getElementById("me-filter-semester")?.value || "";
    if (search) params.set("search", search);
    if (subject_id) params.set("subject_id", subject_id);
    if (memory_type) params.set("memory_type", memory_type);
    if (semester) params.set("semester", semester);
    if (ME_STATE.activeTag) params.set("tag", ME_STATE.activeTag);

    try {
        const res = await meRequest(`/memories?${params.toString()}`);
        ME_STATE.memories = res.memories || [];

        const semEl = document.getElementById("me-filter-semester");
        if (semEl) {
            const cur = semEl.value;
            semEl.innerHTML = `<option value="">All Semesters</option>` + (res.available_semesters || []).map(s => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`).join("");
            semEl.value = cur;
        }

        const tagWrap = document.getElementById("me-tag-pills");
        if (tagWrap) {
            const tags = res.available_tags || [];
            if (tags.length) {
                tagWrap.classList.remove("hidden");
                tagWrap.innerHTML = `<span class="text-[11px] font-semibold text-slate-400 mr-1">Tags:</span>` + tags.slice(0, 18).map(t => `
                    <button onclick="filterMeByTag('${escapeHtml(t).replace(/'/g, "\\'")}')" class="px-2 py-0.5 rounded-full text-[11px] font-medium transition ${ME_STATE.activeTag === t ? "bg-indigo-600 text-white" : "bg-slate-100 text-slate-600 hover:bg-indigo-50 hover:text-indigo-700"}">#${escapeHtml(t)}</button>
                `).join("");
            } else {
                tagWrap.classList.add("hidden");
            }
        }

        if (!ME_STATE.memories.length) {
            grid.innerHTML = `
                <div class="col-span-full card-soft rounded-xl p-10 text-center space-y-3">
                    <div class="w-12 h-12 rounded-full bg-blue-50 text-blue-500 flex items-center justify-center text-xl mx-auto"><i class="fas fa-brain"></i></div>
                    <div class="text-sm font-bold text-slate-800">No academic memories found</div>
                    <p class="text-xs text-slate-500 max-w-md mx-auto">Create your first memory, upload a lecture PDF/DOCX/PPTX in the Document Library, or click <strong>Sync Sessions</strong> to import your existing study history.</p>
                    <div class="flex flex-wrap justify-center gap-2 pt-1">
                        <button onclick="openMemoryModal()" class="px-3.5 py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-bold">+ New Memory</button>
                        <button onclick="syncSessionsToMemoryEngine()" class="px-3.5 py-2 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-lg text-xs font-semibold">Sync Study Sessions</button>
                    </div>
                </div>`;
            return;
        }

        grid.innerHTML = ME_STATE.memories.map(m => {
            const srcBadge = (m.sources && m.sources[0]?.document_id)
                ? `<span class="text-[10px] font-semibold text-indigo-600 flex items-center gap-1 truncate max-w-[160px]"><i class="fas fa-file-pdf"></i> ${escapeHtml(m.sources[0].original_filename || m.sources[0].source_label)}</span>`
                : `<span class="text-[10px] text-slate-400">${escapeHtml(m.study_date || (m.created_at || "").slice(0, 10))}</span>`;
            return `
                <div class="card-soft rounded-xl p-4 flex flex-col justify-between gap-3 border border-slate-200">
                    <div class="space-y-2">
                        <div class="flex items-start justify-between gap-2">
                            <span class="text-[10px] font-bold px-2 py-0.5 rounded-full border ${meTypeBadgeClass(m.memory_type)}">${escapeHtml(m.memory_type)}</span>
                            <span class="text-[10px] font-semibold px-2 py-0.5 rounded-md bg-slate-100 text-slate-600 truncate max-w-[130px]">${escapeHtml(m.subject_name || "General")}</span>
                        </div>
                        <h4 onclick="openMemoryDetailModal(${m.id})" class="font-bold text-sm text-slate-900 hover:text-blue-600 cursor-pointer line-clamp-2">${escapeHtml(m.title)}</h4>
                        <p class="text-xs text-slate-600 line-clamp-3">${escapeHtml(m.summary || m.content)}</p>
                        ${(m.tags && m.tags.length) ? `<div class="flex flex-wrap gap-1 pt-1">${m.tags.slice(0, 4).map(t => `<span class="px-1.5 py-0.5 rounded bg-slate-100 text-[10px] text-slate-500">#${escapeHtml(t)}</span>`).join("")}</div>` : ""}
                    </div>
                    <div class="pt-2.5 border-t border-slate-100 flex items-center justify-between gap-2">
                        ${srcBadge}
                        <div class="flex items-center gap-1 shrink-0">
                            <button onclick="openMemoryDetailModal(${m.id})" class="p-1.5 text-slate-500 hover:text-blue-600 rounded" title="View details & sources"><i class="fas fa-eye text-xs"></i></button>
                            <button onclick="openMemoryModal(${m.id})" class="p-1.5 text-slate-500 hover:text-indigo-600 rounded" title="Edit memory"><i class="fas fa-edit text-xs"></i></button>
                            <button onclick="deleteMeMemory(${m.id})" class="p-1.5 text-slate-500 hover:text-rose-600 rounded" title="Delete memory"><i class="fas fa-trash-alt text-xs"></i></button>
                        </div>
                    </div>
                </div>`;
        }).join("");
    } catch (err) {
        grid.innerHTML = `<div class="col-span-full p-6 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-700">${escapeHtml(err.message)}</div>`;
    }
}

function openMemoryModal(memoryId = null) {
    populateMeSubjectSelects();
    document.getElementById("me-form-id").value = "";
    document.getElementById("me-form-title").value = "";
    document.getElementById("me-form-type").value = "Notes";
    document.getElementById("me-form-date").value = new Date().toISOString().split("T")[0];
    document.getElementById("me-form-subject").value = "";
    populateMeTopicOptions("");
    document.getElementById("me-form-semester").value = "";
    document.getElementById("me-form-content").value = "";
    document.getElementById("me-form-tags").value = "";
    document.getElementById("me-memory-modal-title").textContent = "Create Academic Memory";

    if (memoryId) {
        const m = ME_STATE.memories.find(x => x.id === memoryId);
        if (m) {
            document.getElementById("me-memory-modal-title").textContent = "Edit Academic Memory";
            document.getElementById("me-form-id").value = m.id;
            document.getElementById("me-form-title").value = m.title || "";
            document.getElementById("me-form-type").value = m.memory_type || "Notes";
            document.getElementById("me-form-date").value = m.study_date || "";
            document.getElementById("me-form-subject").value = m.subject_id || "";
            populateMeTopicOptions(m.subject_id || "", m.topic_id || "");
            document.getElementById("me-form-semester").value = m.semester || "";
            document.getElementById("me-form-content").value = m.content || "";
            document.getElementById("me-form-tags").value = (m.tags || []).join(", ");
        }
    }
    openModal("me-memory-modal");
}

async function handleSaveMemorySubmit(e) {
    e.preventDefault();
    const id = document.getElementById("me-form-id").value;
    const btn = document.getElementById("me-form-save-btn");
    if (btn) { btn.disabled = true; btn.textContent = "Saving..."; }
    const payload = {
        title: document.getElementById("me-form-title").value.trim(),
        memory_type: document.getElementById("me-form-type").value,
        study_date: document.getElementById("me-form-date").value || null,
        subject_id: document.getElementById("me-form-subject").value ? parseInt(document.getElementById("me-form-subject").value) : null,
        topic_id: document.getElementById("me-form-topic").value ? parseInt(document.getElementById("me-form-topic").value) : null,
        semester: document.getElementById("me-form-semester").value.trim(),
        content: document.getElementById("me-form-content").value.trim(),
        tags: document.getElementById("me-form-tags").value.split(",").map(s => s.trim()).filter(Boolean),
    };
    try {
        const res = await meRequest(id ? `/memories/${id}` : "/memories", {
            method: id ? "PUT" : "POST",
            body: JSON.stringify(payload),
        });
        showToast(res.message || "Memory saved.", "success");
        closeModal("me-memory-modal");
        await loadMeOverview();
        await loadMemoriesList();
    } catch (err) {
        showToast(err.message || "Failed to save memory.", "error");
    } finally {
        if (btn) { btn.disabled = false; btn.textContent = "Save Memory"; }
    }
}

async function deleteMeMemory(id) {
    if (!confirm("Delete this academic memory and its search embeddings?")) return;
    try {
        const res = await meRequest(`/memories/${id}`, { method: "DELETE" });
        showToast(res.message || "Memory deleted.", "success");
        await loadMeOverview();
        await loadMemoriesList();
    } catch (err) {
        showToast(err.message, "error");
    }
}

async function openMemoryDetailModal(id) {
    const body = document.getElementById("me-memory-detail-body");
    if (!body) return;
    body.innerHTML = `<div class="py-8 text-center text-xs text-slate-400"><i class="fas fa-spinner fa-spin mr-1"></i> Loading memory...</div>`;
    openModal("me-memory-detail-modal");
    try {
        const res = await meRequest(`/memories/${id}`);
        const m = res.memory;
        body.innerHTML = `
            <div class="flex flex-wrap items-center gap-2 pr-8">
                <span class="text-xs font-bold px-2.5 py-0.5 rounded-full border ${meTypeBadgeClass(m.memory_type)}">${escapeHtml(m.memory_type)}</span>
                <span class="text-xs font-semibold px-2.5 py-0.5 rounded-md bg-slate-100 text-slate-700">${escapeHtml(m.subject_name || "General")}</span>
                ${m.semester ? `<span class="text-xs px-2 py-0.5 rounded bg-indigo-50 text-indigo-700">${escapeHtml(m.semester)}</span>` : ""}
                <span class="text-xs text-slate-400 ml-auto">${escapeHtml(m.study_date || (m.created_at || "").slice(0, 10))}</span>
            </div>
            <h3 class="text-xl font-extrabold text-slate-900">${escapeHtml(m.title)}</h3>
            ${m.summary ? `<div class="p-3 rounded-xl bg-blue-50 border border-blue-100 text-xs text-blue-900"><strong>Summary:</strong> ${escapeHtml(m.summary)}</div>` : ""}
            <div class="p-4 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-800 whitespace-pre-wrap leading-relaxed max-h-72 overflow-y-auto">${escapeHtml(m.content)}</div>
            ${(m.tags && m.tags.length) ? `<div class="flex flex-wrap gap-1.5">${m.tags.map(t => `<span class="px-2 py-0.5 rounded-full bg-slate-100 text-slate-600 text-[11px] font-medium">#${escapeHtml(t)}</span>`).join("")}</div>` : ""}
            ${(m.sources && m.sources.length) ? `
                <div class="pt-3 border-t border-slate-200 space-y-2">
                    <div class="text-xs font-bold text-slate-700"><i class="fas fa-link mr-1 text-indigo-500"></i> Source References</div>
                    ${m.sources.map(s => `
                        <div class="p-2.5 rounded-lg bg-indigo-50/70 border border-indigo-100 flex items-center justify-between gap-2 text-xs">
                            <span class="font-medium text-indigo-900 truncate">${escapeHtml(s.original_filename || s.source_label || "Manual Entry")}</span>
                            ${s.document_id ? `<button onclick="closeModal('me-memory-detail-modal'); openMeDocumentDetail(${s.document_id})" class="px-2.5 py-1 bg-white border border-indigo-200 text-indigo-700 rounded-md font-semibold shrink-0 hover:bg-indigo-100">Open Document</button>` : ""}
                        </div>
                    `).join("")}
                </div>` : ""}
            <div class="flex justify-end gap-2 pt-2 border-t border-slate-100">
                <button onclick="closeModal('me-memory-detail-modal'); openMemoryModal(${m.id})" class="px-4 py-2 bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-bold rounded-lg">Edit Memory</button>
            </div>`;
    } catch (err) {
        body.innerHTML = `<div class="p-4 bg-rose-50 text-rose-700 rounded-lg text-xs">${escapeHtml(err.message)}</div>`;
    }
}

async function syncSessionsToMemoryEngine() {
    try {
        const res = await meRequest("/sync-sessions", { method: "POST" });
        showToast(res.message, "success");
        await loadMeOverview();
        if (ME_STATE.activeSubTab === "memories") await loadMemoriesList();
    } catch (err) {
        showToast(err.message || "Sync failed.", "error");
    }
}

// -------------------------------------------------------------------------
// DOCUMENT LIBRARY & UPLOAD HANDLERS
// -------------------------------------------------------------------------
function handleMeDocDragOver(e) {
    e.preventDefault(); e.stopPropagation();
    document.getElementById("me-doc-dropzone")?.classList.add("border-blue-500", "bg-blue-50");
}
function handleMeDocDragLeave(e) {
    e.preventDefault(); e.stopPropagation();
    document.getElementById("me-doc-dropzone")?.classList.remove("border-blue-500", "bg-blue-50");
}
function handleMeDocDrop(e) {
    e.preventDefault(); e.stopPropagation();
    document.getElementById("me-doc-dropzone")?.classList.remove("border-blue-500", "bg-blue-50");
    if (e.dataTransfer?.files?.length) uploadMeDocument(e.dataTransfer.files[0]);
}
function handleMeDocumentSelect(e) {
    if (e.target?.files?.length) {
        uploadMeDocument(e.target.files[0]);
        e.target.value = "";
    }
}

async function uploadMeDocument(file) {
    const dot = file.name.lastIndexOf(".");
    const ext = dot !== -1 ? file.name.slice(dot).toLowerCase() : "";
    if (!ME_ALLOWED_EXTS.includes(ext)) {
        showToast(`Unsupported file '${ext || "unknown"}'. Allowed: PDF, DOCX, PPTX, PPT, TXT, MD.`, "error");
        return;
    }
    if (file.size > ME_MAX_BYTES) {
        showToast("File exceeds maximum allowed size of 15 MB.", "error");
        return;
    }

    const idle = document.getElementById("me-doc-upload-idle");
    const loading = document.getElementById("me-doc-upload-loading");
    const statusTxt = document.getElementById("me-doc-upload-status");
    if (idle) idle.classList.add("hidden");
    if (loading) loading.classList.remove("hidden");
    if (statusTxt) statusTxt.textContent = `Processing '${file.name}' — extracting text, concepts, formulas & embeddings...`;

    try {
        const dataUrl = await readFileAsDataURL(file);
        const subject_id = document.getElementById("me-doc-subject")?.value ? parseInt(document.getElementById("me-doc-subject").value) : null;
        const semester = document.getElementById("me-doc-semester")?.value.trim() || "";
        const tags = (document.getElementById("me-doc-tags")?.value || "").split(",").map(s => s.trim()).filter(Boolean);

        const res = await meRequest("/documents/upload", {
            method: "POST",
            body: JSON.stringify({ name: file.name, mime_type: file.type || "application/octet-stream", size: file.size, data: dataUrl, subject_id, semester, tags }),
        });
        if (res.status === "partial_error") showToast(res.message, "warning");
        else showToast(res.message, "success");
        await loadMeOverview();
        await loadMeDocuments();
        if (res.document?.id && res.document?.processing_status === "completed") {
            openMeDocumentDetail(res.document.id);
        }
    } catch (err) {
        showToast(err.message || "Document upload failed.", "error");
    } finally {
        if (idle) idle.classList.remove("hidden");
        if (loading) loading.classList.add("hidden");
    }
}

async function loadMeDocuments() {
    const list = document.getElementById("me-documents-list");
    if (!list) return;
    list.innerHTML = `<div class="col-span-full py-8 text-center text-xs text-slate-400"><i class="fas fa-spinner fa-spin mr-1"></i> Loading document library...</div>`;
    try {
        const res = await meRequest("/documents");
        ME_STATE.documents = res.documents || [];
        loadMeAssistantDocsDropdown();

        if (!ME_STATE.documents.length) {
            list.innerHTML = `<div class="col-span-full card-soft rounded-xl p-8 text-center text-xs text-slate-500">No documents uploaded yet. Upload a PDF, DOCX, PPTX, or TXT file above to extract searchable knowledge.</div>`;
            return;
        }
        list.innerHTML = ME_STATE.documents.map(d => {
            const ok = d.processing_status === "completed";
            const badge = ok
                ? `<span class="text-[10px] font-bold px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200"><i class="fas fa-check-circle mr-1"></i>Processed</span>`
                : `<span class="text-[10px] font-bold px-2 py-0.5 rounded-full bg-rose-50 text-rose-700 border border-rose-200"><i class="fas fa-exclamation-triangle mr-1"></i>Failed</span>`;
            return `
                <div class="card-soft rounded-xl p-4 space-y-3 border border-slate-200">
                    <div class="flex items-start justify-between gap-2">
                        <div class="flex items-start gap-2.5 min-w-0">
                            <i class="${getFileIconClass(d.original_filename, d.mime_type)} text-xl mt-0.5 shrink-0"></i>
                            <div class="min-w-0">
                                <h4 onclick="openMeDocumentDetail(${d.id})" class="font-bold text-sm text-slate-900 hover:text-blue-600 cursor-pointer truncate">${escapeHtml(d.original_filename)}</h4>
                                <div class="text-[11px] text-slate-500">${formatFileSize(d.file_size)} • ${escapeHtml(d.subject_name || "Auto-assigned")} • ${(d.uploaded_at || "").slice(0, 10)}</div>
                            </div>
                        </div>
                        ${badge}
                    </div>
                    ${ok ? `
                        <p class="text-xs text-slate-600 line-clamp-2">${escapeHtml(d.summary || "No summary generated.")}</p>
                        <div class="flex flex-wrap gap-1.5 text-[10px] font-semibold text-slate-600">
                            <span class="px-2 py-0.5 rounded bg-slate-100">${d.chunk_count || 0} chunks</span>
                            <span class="px-2 py-0.5 rounded bg-blue-50 text-blue-700">${(d.key_concepts || []).length} concepts</span>
                            <span class="px-2 py-0.5 rounded bg-amber-50 text-amber-800">${(d.formulas || []).length} formulas</span>
                            <span class="px-2 py-0.5 rounded bg-purple-50 text-purple-700">${d.memory_count || 0} memories created</span>
                        </div>
                    ` : `<p class="text-xs text-rose-600 bg-rose-50 p-2 rounded-lg border border-rose-100">${escapeHtml(d.error_message || "Could not extract text.")}</p>`}
                    <div class="pt-2 border-t border-slate-100 flex flex-wrap items-center justify-between gap-2">
                        <div class="flex items-center gap-1.5">
                            <button onclick="openMeDocumentDetail(${d.id})" class="px-2.5 py-1 bg-blue-50 hover:bg-blue-100 text-blue-700 rounded-md text-xs font-semibold">Inspect</button>
                            <button onclick="askAboutDocument(${d.id})" class="px-2.5 py-1 bg-purple-50 hover:bg-purple-100 text-purple-700 rounded-md text-xs font-semibold">Ask AI</button>
                            <button onclick="downloadMeDocument(${d.id}, '${escapeHtml(d.original_filename).replace(/'/g, "\\'")}')" class="px-2.5 py-1 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-md text-xs font-semibold"><i class="fas fa-download mr-1"></i>File</button>
                        </div>
                        <button onclick="deleteMeDocument(${d.id})" class="text-slate-400 hover:text-rose-600 p-1" title="Delete document"><i class="fas fa-trash-alt text-xs"></i></button>
                    </div>
                </div>`;
        }).join("");
    } catch (err) {
        list.innerHTML = `<div class="col-span-full p-4 bg-rose-50 text-rose-700 rounded-xl text-xs">${escapeHtml(err.message)}</div>`;
    }
}

async function openMeDocumentDetail(docId) {
    const body = document.getElementById("me-document-detail-body");
    if (!body) return;
    body.innerHTML = `<div class="py-8 text-center text-xs text-slate-400"><i class="fas fa-spinner fa-spin mr-1"></i> Loading extracted knowledge...</div>`;
    openModal("me-document-detail-modal");
    try {
        const res = await meRequest(`/documents/${docId}`);
        const d = res.document;
        body.innerHTML = `
            <div class="flex items-start justify-between gap-3 pr-8">
                <div>
                    <h3 class="text-lg font-extrabold text-slate-900 break-all">${escapeHtml(d.original_filename)}</h3>
                    <p class="text-xs text-slate-500">${formatFileSize(d.file_size)} • Extractor: <code>${escapeHtml(d.extractor_used || "n/a")}</code> • ${d.char_count || 0} chars • ${d.chunk_count || 0} chunks</p>
                </div>
            </div>
            ${d.summary ? `<div class="p-3.5 rounded-xl bg-blue-50 border border-blue-200 text-xs text-blue-950"><strong>Concise Summary:</strong> ${escapeHtml(d.summary)}</div>` : ""}
            ${(d.key_concepts && d.key_concepts.length) ? `
                <div>
                    <div class="text-xs font-bold text-slate-700 mb-1.5">Identified Concepts & Topics</div>
                    <div class="flex flex-wrap gap-1.5">${d.key_concepts.map(c => `<span class="px-2.5 py-0.5 rounded-full bg-indigo-50 text-indigo-700 border border-indigo-200 text-xs font-medium">${escapeHtml(c)}</span>`).join("")}</div>
                </div>` : ""}
            ${(d.definitions && d.definitions.length) ? `
                <div>
                    <div class="text-xs font-bold text-slate-700 mb-1.5">Extracted Definitions</div>
                    <div class="space-y-1.5">${d.definitions.map(df => `<div class="p-2.5 rounded-lg bg-purple-50/70 border border-purple-100 text-xs"><strong>${escapeHtml(df.term)}:</strong> ${escapeHtml(df.definition)}</div>`).join("")}</div>
                </div>` : ""}
            ${(d.formulas && d.formulas.length) ? `
                <div>
                    <div class="text-xs font-bold text-slate-700 mb-1.5">Extracted Formulas & Equations</div>
                    <div class="space-y-1">${d.formulas.map(f => `<div class="px-3 py-1.5 rounded-lg bg-amber-50 border border-amber-200 font-mono text-xs text-amber-900">${escapeHtml(f)}</div>`).join("")}</div>
                </div>` : ""}
            ${(d.chunks && d.chunks.length) ? `
                <div>
                    <div class="text-xs font-bold text-slate-700 mb-1.5">Indexed Chunks (${d.chunks.length})</div>
                    <div class="space-y-2 max-h-56 overflow-y-auto">${d.chunks.slice(0, 8).map(c => `<div class="p-2.5 rounded-lg bg-slate-50 border border-slate-200 text-xs text-slate-700"><span class="font-bold text-slate-500">[${escapeHtml(c.chunk_label)}]</span> ${escapeHtml(c.content)}</div>`).join("")}</div>
                </div>` : ""}
            <div class="flex flex-wrap justify-end gap-2 pt-3 border-t border-slate-200">
                <button onclick="downloadMeDocument(${d.id}, '${escapeHtml(d.original_filename).replace(/'/g, "\\'")}')" class="px-3.5 py-2 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-lg text-xs font-semibold"><i class="fas fa-download mr-1"></i> Download Original</button>
                <button onclick="closeModal('me-document-detail-modal'); askAboutDocument(${d.id})" class="px-3.5 py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-bold"><i class="fas fa-robot mr-1"></i> Ask AI Assistant</button>
            </div>`;
    } catch (err) {
        body.innerHTML = `<div class="p-4 bg-rose-50 text-rose-700 rounded-lg text-xs">${escapeHtml(err.message)}</div>`;
    }
}

async function downloadMeDocument(docId, filename) {
    if (typeof IS_STATIC_HOST !== "undefined" && IS_STATIC_HOST) {
        const docs = _meLoad("adm_me_documents");
        const found = docs.find(d => d.id === docId && d.student_id === state.student?.id);
        if (!found || !found.raw_data) { showToast("Original file unavailable.", "error"); return; }
        const a = document.createElement("a");
        a.href = found.raw_data;
        a.download = filename;
        document.body.appendChild(a); a.click(); a.remove();
        return;
    }
    try {
        const res = await fetch(`${API_BASE}/memory-engine/documents/${docId}/download`, {
            headers: state.token ? { Authorization: `Bearer ${state.token}` } : {},
        });
        if (!res.ok) throw new Error("Failed to download document.");
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url; a.download = filename;
        document.body.appendChild(a); a.click(); a.remove();
        URL.revokeObjectURL(url);
    } catch (err) {
        showToast(err.message, "error");
    }
}

async function deleteMeDocument(docId) {
    if (!confirm("Delete this document and its indexed chunks?")) return;
    try {
        const res = await meRequest(`/documents/${docId}`, { method: "DELETE" });
        showToast(res.message || "Document deleted.", "success");
        await loadMeOverview();
        await loadMeDocuments();
    } catch (err) {
        showToast(err.message, "error");
    }
}

// -------------------------------------------------------------------------
// AI SEMANTIC SEARCH
// -------------------------------------------------------------------------
function runExampleSemanticSearch(q) {
    const input = document.getElementById("me-semantic-input");
    if (input) input.value = q;
    handleMeSemanticSearch(null, q);
}

async function handleMeSemanticSearch(e, overrideQuery = null) {
    if (e) e.preventDefault();
    const q = (overrideQuery || document.getElementById("me-semantic-input")?.value || "").trim();
    const resultsWrap = document.getElementById("me-semantic-results");
    const meta = document.getElementById("me-semantic-meta");
    if (!q || !resultsWrap) return;

    resultsWrap.innerHTML = `<div class="py-8 text-center text-xs text-slate-400"><i class="fas fa-spinner fa-spin mr-1.5"></i> Computing vector similarity...</div>`;
    try {
        const res = await meRequest("/search", { method: "POST", body: JSON.stringify({ query: q, limit: 12 }) });
        const hits = res.results || [];
        if (meta) {
            meta.classList.remove("hidden");
            meta.innerHTML = `Found <strong>${hits.length}</strong> semantically relevant match${hits.length === 1 ? "" : "es"} using <code>${escapeHtml(res.model || "")}</code>${res.temporal_filter ? ` • <span class="px-2 py-0.5 rounded-full bg-blue-50 text-blue-700 font-semibold">Time filter: ${escapeHtml(res.temporal_filter)}</span>` : ""}.`;
        }
        if (!hits.length) {
            resultsWrap.innerHTML = `<div class="card-soft rounded-xl p-8 text-center text-xs text-slate-500">No closely matching memories or documents found for that query. Try saving notes or uploading related files first.</div>`;
            return;
        }
        resultsWrap.innerHTML = hits.map(h => `
            <div class="card-soft rounded-xl p-4 space-y-2 border border-slate-200">
                <div class="flex flex-wrap items-center justify-between gap-2">
                    <div class="flex items-center gap-2 min-w-0">
                        <span class="text-[10px] font-bold px-2 py-0.5 rounded-full border ${meTypeBadgeClass(h.memory_type)}">${escapeHtml(h.memory_type)}</span>
                        <h4 class="font-bold text-sm text-slate-900 truncate">${escapeHtml(h.title)}</h4>
                    </div>
                    <span class="text-xs font-extrabold text-blue-700 shrink-0">${h.similarity_pct}% match</span>
                </div>
                <div class="w-full h-1.5 bg-slate-100 rounded-full overflow-hidden">
                    <div class="h-full bg-gradient-to-r from-blue-500 to-purple-500" style="width:${Math.min(100, Math.max(8, h.similarity_pct))}%"></div>
                </div>
                <p class="text-xs text-slate-600">${escapeHtml(h.excerpt)}</p>
                <div class="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
                    <span>${escapeHtml(h.subject_name || "General")} • ${escapeHtml(h.date || "")}</span>
                    <div class="flex gap-2">
                        ${h.memory_id ? `<button onclick="openMemoryDetailModal(${h.memory_id})" class="text-blue-600 hover:underline font-semibold">Open Memory</button>` : ""}
                        ${h.document_id ? `<button onclick="openMeDocumentDetail(${h.document_id})" class="text-indigo-600 hover:underline font-semibold">View Document</button>` : ""}
                    </div>
                </div>
            </div>`).join("");
    } catch (err) {
        resultsWrap.innerHTML = `<div class="p-4 rounded-xl bg-rose-50 text-rose-700 text-xs">${escapeHtml(err.message)}</div>`;
    }
}

// -------------------------------------------------------------------------
// AI MEMORY ASSISTANT (CONVERSATIONAL GROUNDED RAG)
// -------------------------------------------------------------------------
async function loadMeAssistantDocsDropdown() {
    const sel = document.getElementById("me-assistant-doc-select");
    if (!sel) return;
    try {
        const res = await meRequest("/documents");
        const prev = sel.value;
        sel.innerHTML = `<option value="">All Documents & Memories</option>` + (res.documents || []).map(d => `<option value="${d.id}">${escapeHtml(d.original_filename)}</option>`).join("");
        sel.value = prev;
    } catch (e) {}
}

function askAboutDocument(docId) {
    switchMemorySubTab("assistant");
    setTimeout(() => {
        const sel = document.getElementById("me-assistant-doc-select");
        if (sel) sel.value = String(docId);
        askAssistantPreset("Summarize the key concepts and formulas in this uploaded document.");
    }, 120);
}

function askAssistantPreset(q) {
    const inp = document.getElementById("me-assistant-input");
    if (inp) inp.value = q;
    handleMeAssistantSubmit(null, q);
}

function clearMeAssistantChat() {
    const box = document.getElementById("me-assistant-messages");
    if (!box) return;
    box.innerHTML = `
        <div class="flex items-start gap-3">
            <div class="w-8 h-8 rounded-full bg-indigo-600 text-white flex items-center justify-center text-xs shrink-0"><i class="fas fa-brain"></i></div>
            <div class="bg-white border border-slate-200 rounded-2xl rounded-tl-sm p-3.5 text-xs text-slate-700 shadow-sm max-w-2xl">
                Conversation cleared. Ask a question about your saved memories, uploaded documents, or study history.
            </div>
        </div>`;
}

function meFormatMarkdownLite(text) {
    return escapeHtml(text || "")
        .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
        .replace(/`([^`]+)`/g, '<code class="px-1 py-0.5 rounded bg-slate-100 text-slate-800 text-[11px]">$1</code>')
        .replace(/^### (.+)$/gm, '<div class="font-bold text-slate-900 mt-1 mb-1">$1</div>')
        .replace(/\n/g, "<br>");
}

async function handleMeAssistantSubmit(e, overrideQ = null) {
    if (e) e.preventDefault();
    const input = document.getElementById("me-assistant-input");
    const box = document.getElementById("me-assistant-messages");
    const sendBtn = document.getElementById("me-assistant-send-btn");
    const docSel = document.getElementById("me-assistant-doc-select");
    const q = (overrideQ || input?.value || "").trim();
    if (!q || !box) return;
    if (input) input.value = "";

    box.innerHTML += `
        <div class="flex items-start justify-end gap-2">
            <div class="bg-blue-600 text-white rounded-2xl rounded-tr-sm px-3.5 py-2.5 text-xs shadow-sm max-w-xl">${escapeHtml(q)}</div>
        </div>`;
    const loadingId = `me-chat-load-${Date.now()}`;
    box.innerHTML += `
        <div id="${loadingId}" class="flex items-start gap-3">
            <div class="w-8 h-8 rounded-full bg-indigo-600 text-white flex items-center justify-center text-xs shrink-0"><i class="fas fa-spinner fa-spin"></i></div>
            <div class="bg-white border border-slate-200 rounded-2xl rounded-tl-sm p-3 text-xs text-slate-500">Searching your academic memories...</div>
        </div>`;
    box.scrollTop = box.scrollHeight;
    if (sendBtn) sendBtn.disabled = true;

    try {
        const res = await meRequest("/assistant", {
            method: "POST",
            body: JSON.stringify({ question: q, compare_document_id: docSel?.value ? parseInt(docSel.value) : null }),
        });
        document.getElementById(loadingId)?.remove();

        const cites = res.citations || [];
        const citeHtml = cites.length ? `
            <div class="mt-2.5 pt-2 border-t border-slate-100 flex flex-wrap gap-1.5">
                <span class="text-[10px] font-bold uppercase text-slate-400 mr-1 self-center">Sources:</span>
                ${cites.map((c, idx) => {
                    const onclick = c.document_id
                        ? `openMeDocumentDetail(${c.document_id})`
                        : (c.memory_id ? `openMemoryDetailModal(${c.memory_id})` : `switchMemorySubTab('sessions')`);
                    return `<button type="button" onclick="${onclick}" class="px-2 py-0.5 rounded-full bg-indigo-50 hover:bg-indigo-100 text-indigo-700 border border-indigo-200 text-[10px] font-semibold transition">[Source ${idx + 1}] ${escapeHtml(c.title).slice(0, 32)}</button>`;
                }).join("")}
            </div>` : "";

        box.innerHTML += `
            <div class="flex items-start gap-3">
                <div class="w-8 h-8 rounded-full ${res.found ? "bg-indigo-600" : "bg-amber-500"} text-white flex items-center justify-center text-xs shrink-0"><i class="fas ${res.found ? "fa-brain" : "fa-search"}"></i></div>
                <div class="bg-white border border-slate-200 rounded-2xl rounded-tl-sm p-3.5 text-xs text-slate-700 shadow-sm max-w-2xl leading-relaxed">
                    ${meFormatMarkdownLite(res.answer)}
                    ${citeHtml}
                </div>
            </div>`;
        box.scrollTop = box.scrollHeight;
    } catch (err) {
        document.getElementById(loadingId)?.remove();
        box.innerHTML += `<div class="p-3 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-700">${escapeHtml(err.message)}</div>`;
    } finally {
        if (sendBtn) sendBtn.disabled = false;
    }
}
