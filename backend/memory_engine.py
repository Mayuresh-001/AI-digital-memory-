"""
AI Digital Memory Engine
========================
Real document extraction, semantic vector embeddings, hybrid temporal+vector
retrieval, document understanding (concepts, definitions, formulas, summaries),
and strictly grounded conversational RAG Q&A — built on the project's existing
scikit-learn / NumPy / SQLite3 stack with optional server-side Gemini LLM support.
"""

import base64
import io
import json
import math
import os
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections import Counter
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from sklearn.feature_extraction.text import HashingVectorizer

EMBEDDING_MODEL_NAME = "local-tfidf-hash-384-v1"
EMBEDDING_DIMS = 384
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif"}
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".pptx", ".ppt", ".txt", ".md"} | IMAGE_EXTENSIONS
MAX_FILE_BYTES = 15 * 1024 * 1024  # 15 MB


def get_ocr_capabilities() -> Dict[str, Any]:
    """Report which real OCR backends are currently available (never fabricates OCR)."""
    has_tesseract = False
    try:
        import shutil
        import pytesseract  # type: ignore
        has_tesseract = bool(shutil.which("tesseract") or os.path.isfile(r"C:\Program Files\Tesseract-OCR\tesseract.exe"))
    except Exception:
        has_tesseract = False
    has_gemini_vision = bool(os.environ.get("GEMINI_API_KEY", "").strip())
    return {
        "tesseract_available": has_tesseract,
        "gemini_vision_available": has_gemini_vision,
        "ocr_ready": has_tesseract or has_gemini_vision,
    }


def _preprocess_image_for_ocr(raw_bytes: bytes) -> bytes:
    """Enhance image contrast & grayscale via Pillow to improve OCR accuracy."""
    from PIL import Image, ImageOps, ImageFilter
    img = Image.open(io.BytesIO(raw_bytes)).convert("L")
    img = ImageOps.autocontrast(img)
    img = img.filter(ImageFilter.SHARPEN)
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def extract_text_with_ocr(raw_bytes: bytes, mime_type: str = "image/png") -> Tuple[str, str]:
    """Run real OCR on image bytes using Tesseract (preferred) or server-side Gemini Vision."""
    # 1. Try local Tesseract OCR if installed
    try:
        import shutil
        import pytesseract  # type: ignore
        from PIL import Image

        tess_path = shutil.which("tesseract") or (
            r"C:\Program Files\Tesseract-OCR\tesseract.exe"
            if os.path.isfile(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
            else None
        )
        if tess_path:
            pytesseract.pytesseract.tesseract_cmd = tess_path
            enhanced = _preprocess_image_for_ocr(raw_bytes)
            txt = (pytesseract.image_to_string(Image.open(io.BytesIO(enhanced))) or "").strip()
            if txt:
                return txt, "tesseract-ocr"
    except Exception:
        pass

    # 2. Try server-side Gemini Vision OCR if GEMINI_API_KEY is configured
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if api_key:
        try:
            from google import genai  # type: ignore
            from google.genai import types  # type: ignore

            client = genai.Client(api_key=api_key)
            resp = client.models.generate_content(
                model=_get_gemini_model(),
                contents=[
                    types.Part.from_bytes(data=raw_bytes, mime_type=mime_type),
                    "Transcribe all readable text, headings, definitions, and mathematical formulas from this image faithfully. Do not add commentary.",
                ],
            )
            txt = (getattr(resp, "text", None) or "").strip()
            if txt:
                return txt, "gemini-vision-ocr"
        except Exception as exc:
            raise ValueError(f"Gemini Vision OCR failed: {_classify_gemini_error(exc)}") from exc

    raise ValueError(
        "OCR is required for this image/scanned PDF, but no OCR engine is configured. "
        "Install Tesseract OCR (and pytesseract) or set GEMINI_API_KEY in backend .env."
    )


def _extract_embedded_jpegs_from_pdf(raw_bytes: bytes) -> List[bytes]:
    """Extract embedded JPEG images (FFD8..FFD9) from a scanned PDF for OCR."""
    images = []
    start = 0
    while len(images) < 6:
        s_idx = raw_bytes.find(b"\xff\xd8\xff", start)
        if s_idx == -1:
            break
        e_idx = raw_bytes.find(b"\xff\xd9", s_idx + 3)
        if e_idx == -1:
            break
        candidate = raw_bytes[s_idx:e_idx + 2]
        if len(candidate) >= 2048:
            images.append(candidate)
        start = e_idx + 2
    return images

STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being", "have", "has", "had",
    "do", "does", "did", "will", "would", "could", "should", "may", "might", "must", "shall",
    "can", "to", "of", "in", "for", "on", "with", "at", "by", "from", "as", "into", "through",
    "during", "before", "after", "above", "below", "between", "out", "against", "over", "under",
    "and", "but", "or", "nor", "if", "then", "else", "when", "where", "why", "how", "all", "any",
    "both", "each", "few", "more", "most", "other", "some", "such", "no", "not", "only", "own",
    "same", "so", "than", "too", "very", "just", "that", "this", "these", "those", "it", "its",
    "we", "our", "you", "your", "they", "their", "them", "he", "she", "him", "her", "what",
    "which", "who", "whom", "about", "also", "used", "using", "use", "using", "one", "two",
    "three", "called", "known", "explain", "tell", "give", "show", "find", "list", "summarize",
    "summary", "compare", "previous", "new", "document", "notes", "note", "saved", "study",
    "studied", "remember", "memory", "memories", "yesterday", "today", "last", "month", "week",
    "year", "did", "my", "me", "i", "please", "everything", "concept", "concepts", "topic",
    "topics", "formulas", "formula", "questions", "question", "definitions", "definition",
    "slide", "page", "section", "chapter", "file", "pdf", "docx", "pptx", "txt",
}

# Academic synonym / acronym expansion to strengthen semantic recall beyond exact keywords
ACADEMIC_SYNONYMS = {
    "ml": "machine learning supervised model training",
    "ai": "artificial intelligence machine learning",
    "dl": "deep learning neural network",
    "nn": "neural network backpropagation activation",
    "ann": "neural network perceptron layer",
    "cnn": "convolutional neural network image",
    "rnn": "recurrent neural network sequence",
    "backprop": "backpropagation chain rule gradient derivative",
    "ols": "ordinary least squares linear regression beta",
    "lr": "linear regression logistic regression",
    "svm": "support vector machine hyperplane margin kernel",
    "dp": "dynamic programming memoization subproblem knapsack",
    "dsa": "data structures algorithms tree graph sorting",
    "bst": "binary search tree traversal log",
    "bfs": "breadth first search queue graph shortest path",
    "dfs": "depth first search stack graph recursion",
    "dbms": "database management system sql normalization acid transaction relational",
    "db": "database dbms sql table schema query",
    "os": "operating system process thread deadlock scheduling memory paging",
    "cn": "computer networks tcp ip routing protocol packet",
    "prob": "probability distribution bayes variance expectation random variable",
    "stats": "statistics mean variance regression probability",
    "linalg": "linear algebra matrix vector eigenvalue eigenvector determinant",
    "calc": "calculus derivative integral gradient chain rule",
    "grad": "gradient descent optimization learning rate derivative",
    "eigen": "eigenvalue eigenvector characteristic determinant matrix",
    "bio": "biology cell respiration glycolysis atp krebs",
}

_word_vectorizer = HashingVectorizer(
    n_features=EMBEDDING_DIMS,
    ngram_range=(1, 2),
    alternate_sign=True,
    norm=None,
    lowercase=True,
    token_pattern=r"(?u)\b[a-zA-Z0-9_+\-]{2,}\b",
)
_char_vectorizer = HashingVectorizer(
    n_features=EMBEDDING_DIMS,
    analyzer="char_wb",
    ngram_range=(3, 5),
    alternate_sign=True,
    norm=None,
    lowercase=True,
)


def _expand_academic_text(text: str) -> str:
    lowered = (text or "").lower()
    raw_tokens = re.findall(r"[a-zA-Z0-9_+\-]{2,}", lowered)
    tokens = [t for t in raw_tokens if t not in STOPWORDS]
    expansions = []
    seen = set()
    for tok in tokens:
        if tok in ACADEMIC_SYNONYMS and tok not in seen:
            expansions.append(ACADEMIC_SYNONYMS[tok])
            seen.add(tok)
    content = " ".join(tokens)
    if expansions:
        return f"{content} {' '.join(expansions)}"
    return content


def compute_embedding(text: str) -> List[float]:
    """Compute a 384-dim L2-normalized dense semantic embedding vector."""
    clean = _expand_academic_text((text or "").strip())
    if not clean:
        return [0.0] * EMBEDDING_DIMS
    w_vec = _word_vectorizer.transform([clean]).toarray()[0].astype(np.float32)
    c_vec = _char_vectorizer.transform([clean]).toarray()[0].astype(np.float32)

    w_norm = float(np.linalg.norm(w_vec))
    c_norm = float(np.linalg.norm(c_vec))
    if w_norm > 0:
        w_vec /= w_norm
    if c_norm > 0:
        c_vec /= c_norm

    combined = 0.65 * w_vec + 0.35 * c_vec
    total_norm = float(np.linalg.norm(combined))
    if total_norm > 0:
        combined /= total_norm
    return [round(float(x), 6) for x in combined.tolist()]


def cosine_similarity_vec(a: List[float], b: List[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    va = np.asarray(a, dtype=np.float32)
    vb = np.asarray(b, dtype=np.float32)
    na = float(np.linalg.norm(va))
    nb = float(np.linalg.norm(vb))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return float(np.dot(va, vb) / (na * nb))


# -------------------------------------------------------------------------
# DOCUMENT TEXT EXTRACTORS (PDF, DOCX, PPTX, PPT, TXT/MD)
# -------------------------------------------------------------------------
def _unescape_pdf_literal(s: str) -> str:
    """Decode PDF literal string escape sequences."""
    out = []
    i = 0
    n = len(s)
    escapes = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f", "(": "(", ")": ")", "\\": "\\"}
    while i < n:
        ch = s[i]
        if ch == "\\" and i + 1 < n:
            nxt = s[i + 1]
            if nxt in escapes:
                out.append(escapes[nxt])
                i += 2
                continue
            if nxt in ("\r", "\n"):
                i += 2
                if nxt == "\r" and i < n and s[i] == "\n":
                    i += 1
                continue
            if nxt.isdigit():
                oct_digits = nxt
                j = i + 2
                while j < n and len(oct_digits) < 3 and s[j].isdigit():
                    oct_digits += s[j]
                    j += 1
                try:
                    out.append(chr(int(oct_digits, 8)))
                except ValueError:
                    pass
                i = j
                continue
            out.append(nxt)
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _decode_pdf_hex_string(hex_str: str) -> str:
    cleaned = re.sub(r"\s+", "", hex_str)
    if len(cleaned) % 2 == 1:
        cleaned += "0"
    try:
        raw = bytes.fromhex(cleaned)
    except ValueError:
        return ""
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="ignore")
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le", errors="ignore")
    return raw.decode("latin-1", errors="ignore")


def _extract_text_from_pdf_stream(stream_text: str) -> List[str]:
    pieces: List[str] = []
    # Find BT ... ET text blocks; if none exist, scan entire stream
    blocks = re.findall(r"BT\b(.*?)\bET", stream_text, flags=re.DOTALL)
    if not blocks:
        blocks = [stream_text]

    for block in blocks:
        # Handle TJ arrays: [(Hello) -12 (World)] TJ
        for tj_match in re.finditer(r"\[(.*?)\]\s*TJ", block, flags=re.DOTALL):
            arr = tj_match.group(1)
            line_parts = []
            for tok in re.finditer(r"\((?:\\.|[^\\()])*\)|<([0-9A-Fa-f\s]+)>|(-?\d+(?:\.\d+)?)", arr):
                full = tok.group(0)
                if full.startswith("("):
                    line_parts.append(_unescape_pdf_literal(full[1:-1]))
                elif tok.group(1) is not None:
                    line_parts.append(_decode_pdf_hex_string(tok.group(1)))
                elif tok.group(2) is not None:
                    try:
                        kern = float(tok.group(2))
                        if kern < -150:
                            line_parts.append(" ")
                    except ValueError:
                        pass
            joined = "".join(line_parts).strip()
            if joined:
                pieces.append(joined)

        # Handle single string operators: (text) Tj / ' / "
        for lit_match in re.finditer(r"\((?:\\.|[^\\()])*\)\s*(?:Tj|'|\"|\")", block):
            raw = lit_match.group(0)
            inner = raw[: raw.rfind(")")][1:]
            txt = _unescape_pdf_literal(inner).strip()
            if txt:
                pieces.append(txt)

        # Handle hex string operators: <48656C6C6F> Tj
        for hex_match in re.finditer(r"<([0-9A-Fa-f\s]+)>\s*Tj", block):
            txt = _decode_pdf_hex_string(hex_match.group(1)).strip()
            if txt:
                pieces.append(txt)

        # Add line break cue between BT/ET blocks
        if pieces and pieces[-1] != "\n":
            pieces.append("\n")
    return pieces


def _extract_pdf_pure_python(raw_bytes: bytes) -> str:
    """Pure-Python PDF text extractor supporting uncompressed, ASCII85Decode, ASCIIHexDecode & FlateDecode streams."""
    stream_pattern = re.compile(rb"(<<[^>]*>>\s*)?stream\r?\n(.*?)\r?\n?endstream", re.DOTALL)
    collected: List[str] = []

    for m in stream_pattern.finditer(raw_bytes):
        header = m.group(1) or b""
        data = m.group(2)
        decoded_stream = data

        # Chain filters if declared in stream dictionary (e.g. [/ASCII85Decode /FlateDecode])
        if b"ASCII85Decode" in header or decoded_stream.rstrip().endswith(b"~>"):
            try:
                decoded_stream = base64.a85decode(decoded_stream.strip(), adobe=True)
            except Exception:
                pass
        elif b"ASCIIHexDecode" in header:
            try:
                cleaned = re.sub(rb"[^0-9A-Fa-f]", b"", decoded_stream.split(b">", 1)[0])
                if len(cleaned) % 2 == 1:
                    cleaned += b"0"
                decoded_stream = bytes.fromhex(cleaned.decode("ascii"))
            except Exception:
                pass

        for attempt in (decoded_stream, decoded_stream.rstrip(b"\r\n")):
            try:
                decoded_stream = zlib.decompress(attempt)
                break
            except zlib.error:
                continue

        stream_text = decoded_stream.decode("latin-1", errors="ignore")
        if "Tj" in stream_text or "TJ" in stream_text or ("BT" in stream_text and "ET" in stream_text):
            collected.extend(_extract_text_from_pdf_stream(stream_text))

    text = " ".join(p for p in collected if p != "\n")
    # Preserve newlines where BT/ET blocks separated paragraphs
    rebuilt_lines = []
    current = []
    for p in collected:
        if p == "\n":
            if current:
                rebuilt_lines.append(" ".join(current))
                current = []
        else:
            current.append(p)
    if current:
        rebuilt_lines.append(" ".join(current))

    final = "\n".join(line.strip() for line in rebuilt_lines if line.strip())
    # Remove stray control chars
    final = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", final)
    final = re.sub(r"[ \t]{2,}", " ", final)
    final = re.sub(r"\n{3,}", "\n\n", final)
    if not final.strip() and text.strip():
        return re.sub(r"\s+", " ", text).strip()
    return final.strip()


def _get_gemini_model() -> str:
    return os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"


def _classify_gemini_error(exc: Exception) -> str:
    """Classify Gemini API errors safely without ever echoing API keys."""
    msg = str(exc or "")
    low = msg.lower()
    if "503" in low or "unavailable" in low or "high demand" in low or "overloaded" in low:
        return "Gemini AI is temporarily experiencing high demand. Please try again in a moment."
    if "429" in low or "resource_exhausted" in low or "quota" in low or "rate limit" in low:
        return "Gemini API rate limit or quota exceeded. Please try again shortly."
    if "deadline" in low or "timeout" in low or "timed out" in low:
        return "Gemini API request timed out. Please retry."
    if "404" in low or "not_found" in low or "no longer available" in low:
        return f"Gemini model '{_get_gemini_model()}' is unavailable. Set GEMINI_MODEL in backend .env."
    if "api key" in low or "401" in low or "403" in low or "permission_denied" in low:
        return "Gemini API authentication failed. Verify GEMINI_API_KEY in backend .env."
    return "Gemini API request failed."


def _call_gemini(contents, timeout_ms: int = 30000, json_mode: bool = False) -> Tuple[Optional[str], Optional[str]]:
    """Server-side Gemini call returning (text, error_message). Never exposes keys or fakes answers."""
    import time as _time

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None, "GEMINI_API_KEY is not configured on the backend server."

    primary_model = _get_gemini_model()
    env_fallback = os.environ.get("GEMINI_FALLBACK_MODEL", "").strip()
    raw_candidates = [primary_model]
    if env_fallback:
        raw_candidates.append(env_fallback)
    raw_candidates.extend(["gemini-3.1-flash-lite", "gemini-3.5-flash-lite"])
    model_candidates = []
    for mc in raw_candidates:
        if mc and mc not in model_candidates:
            model_candidates.append(mc)

    last_err = None
    try:
        from google import genai  # type: ignore
        from google.genai import types  # type: ignore

        client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=timeout_ms))
        gen_cfg = (
            types.GenerateContentConfig(response_mime_type="application/json", max_output_tokens=8192)
            if json_mode
            else None
        )
        for idx, model_name in enumerate(model_candidates):
            max_attempts = 2
            for attempt in range(max_attempts):
                try:
                    kwargs = {"model": model_name, "contents": contents}
                    if gen_cfg is not None:
                        kwargs["config"] = gen_cfg
                    resp = client.models.generate_content(**kwargs)
                    text = (getattr(resp, "text", None) or "").strip()
                    if text:
                        return text, None
                    last_err = "Gemini API returned an empty response."
                except Exception as exc:
                    msg_low = str(exc or "").lower()
                    is_transient = any(tok in msg_low for tok in ("503", "504", "500", "unavailable", "high demand", "overloaded", "timeout", "timed out", "deadline", "internal"))
                    is_missing_model = ("404" in msg_low or "not_found" in msg_low)
                    last_err = _classify_gemini_error(exc)
                    if is_missing_model:
                        break  # Try next fallback model
                    if is_transient and attempt + 1 < max_attempts:
                        _time.sleep(0.5)
                        continue
                    if is_transient:
                        break  # Try next fallback model
                    return None, last_err
        return None, last_err or "Gemini API request failed."
    except Exception as exc:
        return None, _classify_gemini_error(exc)


def _extract_pdf_with_pypdf_and_ocr(raw_bytes: bytes) -> Tuple[str, str, Dict[str, int]]:
    """Per-page PDF inspector using pypdf: extracts selectable text or runs OCR on scanned pages."""
    import pypdf  # type: ignore

    reader = pypdf.PdfReader(io.BytesIO(raw_bytes))
    total_pages = len(reader.pages)
    selectable_pages = 0
    ocr_pages = 0
    failed_pages = 0
    page_outputs: List[str] = []
    ocr_used_name = ""

    for idx, page in enumerate(reader.pages, start=1):
        txt = (page.extract_text() or "").strip()
        if len(re.findall(r"[A-Za-z0-9]", txt)) >= 12:
            selectable_pages += 1
            page_outputs.append(f"[Page {idx}]\n{txt}")
            continue

        # Scanned/image-only page -> extract embedded images for OCR
        images_on_page = []
        try:
            for img_file in getattr(page, "images", []) or []:
                img_data = getattr(img_file, "data", None)
                if img_data:
                    ext = os.path.splitext(getattr(img_file, "name", "") or "")[1].lower()
                    mime = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png"
                    images_on_page.append((img_data, mime))
        except Exception:
            pass

        if not images_on_page:
            failed_pages += 1
            continue

        ocr_parts = []
        for img_bytes, mime in images_on_page:
            ocr_txt, engine_name = extract_text_with_ocr(img_bytes, mime_type=mime)
            ocr_used_name = engine_name
            if ocr_txt:
                ocr_parts.append(ocr_txt)
        if ocr_parts:
            ocr_pages += 1
            page_outputs.append(f"[Page {idx} - OCR]\n" + "\n".join(ocr_parts))
        else:
            failed_pages += 1

    stats = {
        "total_pages": total_pages,
        "selectable_pages": selectable_pages,
        "ocr_pages": ocr_pages,
        "failed_pages": failed_pages,
    }
    if not page_outputs:
        raise ValueError(
            f"Scanned/image-only PDF detected ({total_pages} page(s), 0 selectable text pages). "
            "No OCR engine is configured — install Tesseract OCR or set GEMINI_API_KEY in backend .env."
        )
    extractor = "pypdf" if ocr_pages == 0 else (f"pypdf+{ocr_used_name}" if selectable_pages > 0 else ocr_used_name)
    return "\n\n".join(page_outputs).strip(), extractor, stats


def extract_text_from_bytes(raw_bytes: bytes, ext: str) -> Tuple[str, str]:
    """Extract readable text from uploaded document or image bytes. Returns (text, extractor_name)."""
    ext = (ext or "").lower()

    if ext in IMAGE_EXTENSIONS:
        mime_map = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".bmp": "image/bmp",
            ".tiff": "image/tiff",
            ".tif": "image/tiff",
        }
        return extract_text_with_ocr(raw_bytes, mime_type=mime_map.get(ext, "image/png"))

    if ext in (".txt", ".md"):
        for enc in ("utf-8-sig", "utf-8", "latin-1"):
            try:
                return raw_bytes.decode(enc).strip(), f"text-{enc}"
            except UnicodeDecodeError:
                continue
        return raw_bytes.decode("utf-8", errors="ignore").strip(), "text-fallback"

    if ext == ".pdf":
        # Prefer per-page pypdf inspection (selectable text + scanned page OCR detection)
        pypdf_err = None
        try:
            txt, extractor, _ = _extract_pdf_with_pypdf_and_ocr(raw_bytes)
            if txt:
                return txt, extractor
        except ImportError:
            pass
        except ValueError as exc:
            # Propagate explicit scanned-PDF / OCR-unavailable error cleanly
            pypdf_err = exc
        except Exception as exc:
            pypdf_err = exc

        if pypdf_err and ("scanned/image-only" in str(pypdf_err).lower() or "ocr" in str(pypdf_err).lower()):
            raise ValueError(str(pypdf_err))

        try:
            import PyPDF2  # type: ignore
            reader = PyPDF2.PdfReader(io.BytesIO(raw_bytes))
            pages = [f"[Page {i+1}]\n{(p.extract_text() or '').strip()}" for i, p in enumerate(reader.pages)]
            txt = "\n\n".join(p for p in pages if p.strip()).strip()
            if txt:
                return txt, "PyPDF2"
        except Exception:
            pass
        txt = _extract_pdf_pure_python(raw_bytes)
        if not txt or len(re.findall(r"[a-zA-Z0-9]", txt)) < 5:
            # Attempt OCR on embedded page images for scanned/image-only PDFs
            embedded_imgs = _extract_embedded_jpegs_from_pdf(raw_bytes)
            if embedded_imgs:
                ocr_pages = []
                ocr_engine = "ocr"
                for idx, img_bytes in enumerate(embedded_imgs, start=1):
                    page_txt, ocr_engine = extract_text_with_ocr(img_bytes, mime_type="image/jpeg")
                    if page_txt:
                        ocr_pages.append(f"[Scanned Page {idx}]\n{page_txt}")
                combined = "\n\n".join(ocr_pages).strip()
                if combined:
                    return combined, f"pdf-{ocr_engine}"
            raise ValueError(
                "No selectable text could be extracted from this PDF. It may be a scanned/image-only PDF; "
                "install Tesseract OCR or configure GEMINI_API_KEY in backend .env to enable OCR."
            )
        return txt, "builtin-pdf-stream"

    if ext == ".docx":
        try:
            import docx  # type: ignore
            d = docx.Document(io.BytesIO(raw_bytes))
            parts = [p.text.strip() for p in d.paragraphs if p.text.strip()]
            for tbl in d.tables:
                for row in tbl.rows:
                    row_txt = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                    if row_txt:
                        parts.append(row_txt)
            txt = "\n".join(parts).strip()
            if txt:
                return txt, "python-docx"
        except ImportError:
            pass
        except Exception as exc:
            raise ValueError(f"Failed to parse DOCX document: {exc}") from exc

        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                if "word/document.xml" not in zf.namelist():
                    raise ValueError("Invalid DOCX archive: missing word/document.xml.")
                xml_bytes = zf.read("word/document.xml")
            root = ET.fromstring(xml_bytes)
            ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
            paragraphs = []
            for p_el in root.iter(f"{{{ns['w']}}}p"):
                texts = [t.text for t in p_el.iter(f"{{{ns['w']}}}t") if t.text]
                line = "".join(texts).strip()
                if line:
                    paragraphs.append(line)
            txt = "\n".join(paragraphs).strip()
            if not txt:
                raise ValueError("DOCX file contains no readable text.")
            return txt, "builtin-docx-xml"
        except zipfile.BadZipFile as exc:
            raise ValueError("Uploaded file is not a valid DOCX archive.") from exc

    if ext == ".pptx":
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                slide_files = sorted(
                    [n for n in zf.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)],
                    key=lambda s: int(re.findall(r"\d+", s)[0]),
                )
                if not slide_files:
                    raise ValueError("No slides found inside PPTX file.")
                slides_out = []
                ns_a = "http://schemas.openxmlformats.org/drawingml/2006/main"
                for idx, sname in enumerate(slide_files, start=1):
                    root = ET.fromstring(zf.read(sname))
                    texts = [t.text.strip() for t in root.iter(f"{{{ns_a}}}t") if t.text and t.text.strip()]
                    if texts:
                        slides_out.append(f"[Slide {idx}]\n" + " ".join(texts))
                txt = "\n\n".join(slides_out).strip()
                if not txt:
                    raise ValueError("PPTX file contains no extractable slide text.")
                return txt, "builtin-pptx-xml"
        except zipfile.BadZipFile as exc:
            raise ValueError("Uploaded file is not a valid PPTX presentation.") from exc

    if ext == ".ppt":
        # Legacy binary PowerPoint: extract readable ASCII/UTF-16 text runs best-effort
        ascii_runs = re.findall(rb"[A-Za-z0-9][A-Za-z0-9 ,.;:()\-+=/*%]{12,}", raw_bytes)
        decoded = [r.decode("latin-1", errors="ignore").strip() for r in ascii_runs]
        filtered = [d for d in decoded if not re.match(r"^(Root Entry|PowerPoint|Microsoft|Summary)", d, re.I)]
        txt = "\n".join(filtered[:200]).strip()
        if len(txt) < 40:
            raise ValueError(
                "Legacy binary .ppt files could not be fully parsed. Please convert to .pptx or .pdf and re-upload."
            )
        return txt, "builtin-ppt-fallback"

    raise ValueError(f"Unsupported file type '{ext}'. Allowed: PDF, DOCX, PPTX, PPT, TXT, MD.")


# -------------------------------------------------------------------------
# CHUNKING & DOCUMENT UNDERSTANDING (CONCEPTS, DEFINITIONS, FORMULAS, SUMMARY)
# -------------------------------------------------------------------------
def split_sentences(text: str) -> List[str]:
    text = re.sub(r"\r\n", "\n", text or "")
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
    sentences: List[str] = []
    for ln in lines:
        if ln.startswith("[Slide ") or ln.startswith("[Page "):
            sentences.append(ln)
            continue
        parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(\[])", ln)
        for p in parts:
            p = p.strip()
            if p:
                sentences.append(p)
    return sentences


def chunk_text(text: str, max_chars: int = 620, overlap_chars: int = 90) -> List[Dict[str, Any]]:
    """Split text into overlapping semantic chunks preserving section/slide/page labels."""
    clean = (text or "").strip()
    if not clean:
        return []
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", clean) if p.strip()]
    chunks: List[Dict[str, Any]] = []
    current_label = "Section 1"
    buffer = ""

    def flush(buf: str, label: str):
        buf = buf.strip()
        if buf:
            chunks.append({
                "chunk_index": len(chunks),
                "chunk_label": label,
                "content": buf,
            })

    for para in paragraphs:
        marker = re.match(r"^\[(Slide\s+\d+|Page\s+\d+)\]\s*(.*)$", para, flags=re.DOTALL)
        if marker:
            if buffer:
                flush(buffer, current_label)
                buffer = ""
            current_label = marker.group(1)
            para = marker.group(2).strip()
            if not para:
                continue

        if len(para) > max_chars:
            # Split long paragraph sentence by sentence
            for sent in split_sentences(para):
                if len(buffer) + len(sent) + 1 <= max_chars:
                    buffer = f"{buffer} {sent}".strip()
                else:
                    if buffer:
                        flush(buffer, current_label)
                        tail = buffer[-overlap_chars:] if overlap_chars > 0 else ""
                        buffer = f"{tail} {sent}".strip() if len(sent) < max_chars else sent
                    else:
                        for i in range(0, len(sent), max_chars - overlap_chars):
                            flush(sent[i: i + max_chars], current_label)
                        buffer = ""
        elif len(buffer) + len(para) + 2 <= max_chars:
            buffer = f"{buffer}\n\n{para}".strip()
        else:
            flush(buffer, current_label)
            tail = buffer[-overlap_chars:] if overlap_chars > 0 and len(buffer) > overlap_chars else ""
            buffer = f"{tail}\n{para}".strip() if tail else para

    if buffer:
        flush(buffer, current_label)
    return chunks


def extract_key_concepts(text: str, max_items: int = 10) -> List[str]:
    """Identify key academic concepts and phrases using frequency & technical phrase scoring."""
    if not text:
        return []
    candidates: Counter = Counter()

    # Bigrams / Title-case technical phrases
    for phrase in re.findall(r"\b(?:[A-Z][a-zA-Z0-9\-]+(?:\s+[A-Z][a-zA-Z0-9\-]+){1,2})\b", text):
        cleaned = phrase.strip()
        words = cleaned.lower().split()
        if any(w in STOPWORDS for w in words) or len(cleaned) < 4:
            continue
        candidates[cleaned] += 3

    # Meaningful content words & lowercase bigrams
    tokens = [w for w in re.findall(r"\b[a-zA-Z][a-zA-Z0-9\-]{2,}\b", text.lower()) if w not in STOPWORDS]
    uni_counts = Counter(tokens)
    for w, c in uni_counts.most_common(40):
        if len(w) >= 4 and not w.isdigit():
            candidates[w.title()] += c

    for i in range(len(tokens) - 1):
        w1, w2 = tokens[i], tokens[i + 1]
        if len(w1) >= 4 and len(w2) >= 4:
            bg = f"{w1.title()} {w2.title()}"
            if uni_counts[w1] >= 2 or uni_counts[w2] >= 2:
                candidates[bg] += 2

    # Deduplicate overlapping concepts (prefer longer phrases)
    selected: List[str] = []
    for concept, _ in candidates.most_common(60):
        low = concept.lower()
        if any(low == s.lower() for s in selected):
            continue
        if len(selected) < max_items:
            selected.append(concept)
    return selected


def extract_definitions(text: str, max_items: int = 8) -> List[Dict[str, str]]:
    """Extract term definitions using academic definition patterns."""
    defs: List[Dict[str, str]] = []
    seen = set()

    patterns = [
        re.compile(r"^([A-Z][A-Za-z0-9\s\-/()]{2,48}?)\s+(?:is defined as|refers to|is a method (?:that|for)|is an algorithm (?:that|for)|is a type of|is the process of|measures|represents)\s+([^.\n]{15,240}\.?)", re.I),
        re.compile(r"^(?:Definition|Def)\s*[:\-]\s*([A-Za-z0-9\s\-()]{2,48}?)\s*[:\-]\s*([^.\n]{12,240}\.?)", re.I),
        re.compile(r"^([A-Z][A-Za-z0-9\s\-]{2,36}):\s+([A-Z][^.\n]{18,220}\.?)$"),
    ]

    for sent in split_sentences(text):
        if sent.startswith("[Slide ") or sent.startswith("[Page "):
            continue
        if len(sent) < 20 or len(sent) > 300:
            continue
        for pat in patterns:
            m = pat.match(sent.strip())
            if m:
                term = re.sub(r"\s+", " ", m.group(1)).strip(" :-•*")
                meaning = re.sub(r"\s+", " ", m.group(2)).strip()
                if term.lower() in STOPWORDS or len(term.split()) > 6:
                    continue
                if term.lower() in ("note", "example", "summary", "page", "slide", "chapter", "table", "figure"):
                    continue
                key = term.lower()
                if key not in seen:
                    seen.add(key)
                    defs.append({"term": term, "definition": meaning})
                break
        if len(defs) >= max_items:
            break
    return defs


def extract_formulas(text: str, max_items: int = 10) -> List[str]:
    """Identify equations, mathematical formulas, and Big-O complexity expressions."""
    formulas: List[str] = []
    seen = set()
    math_symbols = re.compile(r"[=∑∫∂√±≈≠≤≥∈∀∃βθλσμπΔΩ]|->|=>|\^|\bO\([^)]+\)|\bdet\(|\bP\([A-Za-z]")

    for raw_line in (text or "").splitlines():
        line = raw_line.strip(" •*-–\t")
        if len(line) < 5 or len(line) > 180:
            continue
        if "http://" in line or "https://" in line:
            continue
        if not math_symbols.search(line):
            continue
        # Reject plain prose sentences containing just one '->'
        has_eq = "=" in line or any(sym in line for sym in ("∑", "∫", "∂", "√", "≤", "≥", "β", "θ", "λ", "σ", "π"))
        has_complexity = bool(re.search(r"\bO\([^)]+\)", line))
        has_prob = bool(re.search(r"\bP\([A-Za-z| ,]+\)\s*=", line))
        has_caret = bool(re.search(r"[A-Za-z0-9)]\^[A-Za-z0-9({\-]", line))
        if has_eq or has_complexity or has_prob or has_caret:
            norm = line.lower()
            if norm not in seen:
                seen.add(norm)
                formulas.append(line)
        if len(formulas) >= max_items:
            break
    return formulas


def _try_gemini_summarize(text: str, max_sentences: int = 4) -> Optional[str]:
    """Optional server-side Gemini summarization; returns None if GEMINI_API_KEY is unset or call fails."""
    if not text or len(text.strip()) < 60:
        return None
    out, err = _call_gemini(
        f"Write a concise {max_sentences}-sentence academic summary using ONLY the text below. "
        "Preserve key terms, definitions, and formulas faithfully.\n\n" + text[:8000]
    )
    return out if not err else None


def _try_gemini_expand_search_query(query: str) -> str:
    """Use Gemini to expand a student's natural-language query with academic synonyms when configured."""
    if not os.environ.get("GEMINI_API_KEY", "").strip() or not query:
        return query
    out, err = _call_gemini(
        "Return ONLY 5-8 comma-separated academic keywords/synonyms relevant to this study search query. "
        f"No explanation.\nQuery: {query}",
        timeout_ms=10000,
    )
    if err or not out:
        return query
    cleaned = re.sub(r"[^A-Za-z0-9 ,\-]", " ", out)[:180]
    return f"{query} {cleaned}".strip()


def generate_important_questions(text: str, doc_title: str = "Document", max_questions: int = 5) -> Dict[str, Any]:
    """Generate study questions strictly grounded in the document text (Gemini when configured, else definitions/formulas)."""
    clean_text = (text or "").strip()
    if not clean_text:
        return {"mode": "none", "questions": [], "note": "No extracted text available for question generation."}

    if os.environ.get("GEMINI_API_KEY", "").strip():
        prompt = (
            f"Generate {max_questions} important exam-style revision questions (with concise answers) strictly from the text below. "
            "Format each on two lines: 'Q: ...' and 'A: ...'. Do not invent facts outside the text.\n\n"
            + clean_text[:8000]
        )
        out, err = _call_gemini(prompt)
        if not err and out:
            parsed = []
            q_cur = None
            for ln in out.splitlines():
                s = ln.strip()
                if s.startswith("Q:"):
                    q_cur = s[2:].strip()
                elif s.startswith("A:") and q_cur:
                    parsed.append({"question": q_cur, "answer": s[2:].strip(), "source": doc_title})
                    q_cur = None
            if parsed:
                return {"mode": "gemini-generated", "questions": parsed[:max_questions], "note": ""}

    # Deterministic grounded fallback derived strictly from extracted definitions/formulas (never fabricated)
    defs = extract_definitions(clean_text, max_items=max_questions)
    eqs = extract_formulas(clean_text, max_items=max_questions)
    questions = []
    for d in defs:
        questions.append({
            "question": f"Define '{d['term']}' based on {doc_title}.",
            "answer": d["definition"],
            "source": doc_title,
        })
    for eq in eqs:
        if len(questions) >= max_questions:
            break
        questions.append({
            "question": f"Write and explain the formula from {doc_title}: {eq.split('=')[0].strip()} = ?",
            "answer": eq,
            "source": doc_title,
        })
    return {
        "mode": "grounded-extractive",
        "questions": questions[:max_questions],
        "note": "" if os.environ.get("GEMINI_API_KEY", "").strip() else "Derived directly from extracted definitions/formulas (set GEMINI_API_KEY for full Gemini question generation).",
    }


def generate_summary(text: str, max_sentences: int = 4) -> str:
    """Generate a concise summary using server-side Gemini (if configured) or extractive sentence centrality."""
    llm_sum = _try_gemini_summarize(text, max_sentences=max_sentences)
    if llm_sum:
        return llm_sum
    sentences = [
        s for s in split_sentences(text)
        if not s.startswith("[Slide ") and not s.startswith("[Page ") and 28 <= len(s) <= 320
    ]
    if not sentences:
        clean = re.sub(r"\s+", " ", (text or "")).strip()
        return clean[:380] + ("..." if len(clean) > 380 else "")
    if len(sentences) <= max_sentences:
        return " ".join(sentences)

    # Compute word frequencies for centrality scoring
    all_words = [w for w in re.findall(r"\b[a-zA-Z]{3,}\b", " ".join(sentences).lower()) if w not in STOPWORDS]
    if not all_words:
        return " ".join(sentences[:max_sentences])
    freq = Counter(all_words)
    max_f = max(freq.values()) or 1

    scored = []
    for idx, sent in enumerate(sentences):
        words = [w for w in re.findall(r"\b[a-zA-Z]{3,}\b", sent.lower()) if w not in STOPWORDS]
        if not words:
            continue
        score = sum(freq[w] / max_f for w in set(words)) / math.sqrt(len(words) + 2)
        if idx < 2:
            score *= 1.25  # Lead sentences often summarize the topic
        if re.search(r"\b(defined as|refers to|represents|formula|equation|theorem|key|summary|complexity)\b", sent, re.I):
            score *= 1.2
        scored.append((score, idx, sent))

    top = sorted(scored, key=lambda x: x[0], reverse=True)[:max_sentences]
    top_ordered = sorted(top, key=lambda x: x[1])
    return " ".join(x[2] for x in top_ordered)


# -------------------------------------------------------------------------
# TEMPORAL INTENT PARSING
# -------------------------------------------------------------------------
def parse_temporal_filter(query: str, now: Optional[datetime] = None) -> Tuple[Optional[str], Optional[str], str]:
    """Detect natural-language time windows in a student query."""
    now = now or datetime.now()
    q = (query or "").lower()

    if "today" in q:
        d = now.strftime("%Y-%m-%d")
        return d, d, "today"
    if "yesterday" in q:
        d = (now - timedelta(days=1)).strftime("%Y-%m-%d")
        return d, d, "yesterday"
    m = re.search(r"\b(?:past|last)\s+(\d{1,3})\s+days?\b", q)
    if m:
        days = max(1, min(365, int(m.group(1))))
        start = (now - timedelta(days=days)).strftime("%Y-%m-%d")
        end = now.strftime("%Y-%m-%d")
        return start, end, f"past {days} days"
    if "last week" in q or "past week" in q:
        return (now - timedelta(days=7)).strftime("%Y-%m-%d"), now.strftime("%Y-%m-%d"), "last week"
    if "last month" in q or "past month" in q:
        return (now - timedelta(days=35)).strftime("%Y-%m-%d"), now.strftime("%Y-%m-%d"), "last month"
    if "this month" in q:
        return now.replace(day=1).strftime("%Y-%m-%d"), now.strftime("%Y-%m-%d"), "this month"
    if "this week" in q:
        start_week = now - timedelta(days=now.weekday())
        return start_week.strftime("%Y-%m-%d"), now.strftime("%Y-%m-%d"), "this week"
    return None, None, ""


# -------------------------------------------------------------------------
# DATABASE PERSISTENCE HELPERS (EMBEDDINGS, CHUNKS, SEMANTIC SEARCH)
# -------------------------------------------------------------------------
def index_memory_record(
    cursor,
    student_id: int,
    memory_id: int,
    title: str,
    content: str,
    tags: List[str] = None,
    workspace_id: Optional[int] = None,
):
    """Create/refresh memory chunks and vector embeddings for a saved memory."""
    cursor.execute("DELETE FROM memory_embeddings WHERE student_id = ? AND target_type = 'memory' AND target_id = ?", (student_id, memory_id))
    cursor.execute("SELECT id FROM memory_chunks WHERE student_id = ? AND memory_id = ? AND document_id IS NULL", (student_id, memory_id))
    old_chunks = [r["id"] for r in cursor.fetchall()]
    for cid in old_chunks:
        cursor.execute("DELETE FROM memory_embeddings WHERE student_id = ? AND target_type = 'chunk' AND target_id = ?", (student_id, cid))
    cursor.execute("DELETE FROM memory_chunks WHERE student_id = ? AND memory_id = ? AND document_id IS NULL", (student_id, memory_id))

    tag_str = " ".join(tags or [])
    full_text = f"{title}\n{content}\n{tag_str}".strip()
    vec = compute_embedding(full_text)
    cursor.execute("""
    INSERT OR REPLACE INTO memory_embeddings (student_id, workspace_id, target_type, target_id, model_name, dimensions, vector_json, updated_at)
    VALUES (?, ?, 'memory', ?, ?, ?, ?, CURRENT_TIMESTAMP)
    """, (student_id, workspace_id, memory_id, EMBEDDING_MODEL_NAME, len(vec), json.dumps(vec)))

    # Also chunk long manual memories for fine-grained retrieval
    if len(content or "") > 700:
        for ch in chunk_text(content, max_chars=580, overlap_chars=80):
            cursor.execute("""
            INSERT INTO memory_chunks (student_id, workspace_id, memory_id, document_id, chunk_index, chunk_label, content)
            VALUES (?, ?, ?, NULL, ?, ?, ?)
            """, (student_id, workspace_id, memory_id, ch["chunk_index"], ch["chunk_label"], ch["content"]))
            cid = cursor.lastrowid
            cvec = compute_embedding(f"{title} {ch['content']}")
            cursor.execute("""
            INSERT OR REPLACE INTO memory_embeddings (student_id, workspace_id, target_type, target_id, model_name, dimensions, vector_json, updated_at)
            VALUES (?, ?, 'chunk', ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """, (student_id, workspace_id, cid, EMBEDDING_MODEL_NAME, len(cvec), json.dumps(cvec)))


def semantic_search_student_knowledge(
    conn,
    student_id: int,
    query: str,
    limit: int = 12,
    subject_id: Optional[int] = None,
    memory_type: Optional[str] = None,
    include_sessions: bool = True,
) -> Dict[str, Any]:
    """Perform vector similarity + temporal search across a student's memories, document chunks, and study sessions."""
    cursor = conn.cursor()
    expanded_query = _try_gemini_expand_search_query(query)
    q_vec = compute_embedding(expanded_query)
    q_tokens = {w for w in re.findall(r"\b[a-zA-Z0-9]{2,}\b", (query or "").lower()) if w not in STOPWORDS}
    start_date, end_date, temporal_label = parse_temporal_filter(query)

    results: List[Dict[str, Any]] = []

    # 1. Load saved memories + their stored embeddings
    cursor.execute("""
    SELECT m.*, s.name as subject_name, s.color as subject_color, t.title as topic_title,
           e.vector_json,
           (SELECT GROUP_CONCAT(mt.tag, ',') FROM memory_tags mt WHERE mt.memory_id = m.id AND mt.student_id = m.student_id) as tags_csv,
           (SELECT ms.document_id FROM memory_sources ms WHERE ms.memory_id = m.id AND ms.student_id = m.student_id AND ms.document_id IS NOT NULL LIMIT 1) as linked_document_id,
           (SELECT ms.source_label FROM memory_sources ms WHERE ms.memory_id = m.id AND ms.student_id = m.student_id LIMIT 1) as source_label
    FROM memories m
    LEFT JOIN subjects s ON m.subject_id = s.id
    LEFT JOIN topics t ON m.topic_id = t.id
    LEFT JOIN memory_embeddings e ON e.student_id = m.student_id AND e.target_type = 'memory' AND e.target_id = m.id
    WHERE m.student_id = ?
    """, (student_id,))
    for r in cursor.fetchall():
        d = dict(r)
        if subject_id and d.get("subject_id") != subject_id:
            continue
        if memory_type and d.get("memory_type") != memory_type:
            continue
        rec_date = (d.get("study_date") or (d.get("created_at") or "")[:10])
        in_window = True
        if start_date and end_date and rec_date:
            in_window = start_date <= rec_date <= end_date

        vec = json.loads(d["vector_json"]) if d.get("vector_json") else compute_embedding(f"{d['title']} {d['content']}")
        sim = cosine_similarity_vec(q_vec, vec)
        # Mild boost for exact topic/title overlap or matching temporal window
        hay = f"{d['title']} {d.get('subject_name','')} {d.get('topic_title','')} {d.get('tags_csv','')}".lower()
        overlap = sum(1 for tok in q_tokens if tok in hay)
        if overlap:
            sim = min(0.99, sim + min(0.22, overlap * 0.08))
        if start_date and in_window:
            sim = min(0.99, sim + 0.18)
        elif start_date and not in_window:
            sim *= 0.65

        excerpt = (d.get("summary") or d.get("content") or "").strip()
        if len(excerpt) > 260:
            excerpt = excerpt[:257] + "..."
        results.append({
            "source_type": "memory",
            "source_id": d["id"],
            "memory_id": d["id"],
            "document_id": d.get("linked_document_id"),
            "title": d["title"],
            "memory_type": d["memory_type"],
            "subject_id": d.get("subject_id"),
            "subject_name": d.get("subject_name") or "General",
            "subject_color": d.get("subject_color") or "#2563eb",
            "topic_title": d.get("topic_title") or "",
            "semester": d.get("semester") or "",
            "tags": [tg for tg in (d.get("tags_csv") or "").split(",") if tg],
            "source_label": d.get("source_label") or "Saved Memory",
            "date": rec_date,
            "excerpt": excerpt,
            "full_content": d.get("content") or "",
            "similarity": round(sim, 4),
            "similarity_pct": int(round(max(0.0, min(1.0, sim)) * 100)),
        })

    # 2. Load document chunks + stored embeddings
    if not memory_type:
        cursor.execute("""
        SELECT c.*, doc.original_filename, doc.subject_id, doc.semester, doc.uploaded_at,
               s.name as subject_name, s.color as subject_color, t.title as topic_title,
               e.vector_json
        FROM memory_chunks c
        JOIN documents doc ON c.document_id = doc.id
        LEFT JOIN subjects s ON doc.subject_id = s.id
        LEFT JOIN topics t ON doc.topic_id = t.id
        LEFT JOIN memory_embeddings e ON e.student_id = c.student_id AND e.target_type = 'chunk' AND e.target_id = c.id
        WHERE c.student_id = ? AND c.document_id IS NOT NULL
        """, (student_id,))
        for r in cursor.fetchall():
            d = dict(r)
            if subject_id and d.get("subject_id") != subject_id:
                continue
            rec_date = (d.get("uploaded_at") or "")[:10]
            in_window = True
            if start_date and end_date and rec_date:
                in_window = start_date <= rec_date <= end_date
            vec = json.loads(d["vector_json"]) if d.get("vector_json") else compute_embedding(d["content"])
            sim = cosine_similarity_vec(q_vec, vec)
            hay = f"{d['original_filename']} {d.get('subject_name','')} {d.get('topic_title','')}".lower()
            overlap = sum(1 for tok in q_tokens if tok in hay)
            if overlap:
                sim = min(0.99, sim + min(0.20, overlap * 0.07))
            if start_date and in_window:
                sim = min(0.99, sim + 0.16)
            elif start_date and not in_window:
                sim *= 0.65

            excerpt = d["content"].strip()
            if len(excerpt) > 260:
                excerpt = excerpt[:257] + "..."
            results.append({
                "source_type": "document",
                "source_id": d["document_id"],
                "memory_id": d.get("memory_id"),
                "document_id": d["document_id"],
                "chunk_id": d["id"],
                "title": f"{d['original_filename']} ({d.get('chunk_label') or 'Excerpt'})",
                "memory_type": "Document",
                "subject_id": d.get("subject_id"),
                "subject_name": d.get("subject_name") or "Uploaded Document",
                "subject_color": d.get("subject_color") or "#7c3aed",
                "topic_title": d.get("topic_title") or "",
                "semester": d.get("semester") or "",
                "tags": ["Document", d.get("chunk_label") or "Excerpt"],
                "source_label": d["original_filename"],
                "date": rec_date,
                "excerpt": excerpt,
                "full_content": d["content"],
                "similarity": round(sim, 4),
                "similarity_pct": int(round(max(0.0, min(1.0, sim)) * 100)),
            })

    # 3. Also search existing study_sessions (read-only bridge to Digital Memory history)
    if include_sessions and not memory_type:
        cursor.execute("""
        SELECT ss.*, t.title as topic_title, t.notes as topic_notes, t.subject_id,
               s.name as subject_name, s.color as subject_color
        FROM study_sessions ss
        JOIN topics t ON ss.topic_id = t.id
        JOIN subjects s ON t.subject_id = s.id
        WHERE ss.student_id = ?
        """, (student_id,))
        for r in cursor.fetchall():
            d = dict(r)
            if subject_id and d.get("subject_id") != subject_id:
                continue
            rec_date = d.get("study_date") or ""
            in_window = True
            if start_date and end_date and rec_date:
                in_window = start_date <= rec_date <= end_date
            combined_txt = f"{d.get('subject_name','')} {d.get('topic_title','')} {d.get('notes','')} {d.get('topic_notes','')}"
            sim = cosine_similarity_vec(q_vec, compute_embedding(combined_txt))
            hay = f"{d.get('subject_name','')} {d.get('topic_title','')}".lower()
            overlap = sum(1 for tok in q_tokens if tok in hay)
            if overlap:
                sim = min(0.99, sim + min(0.22, overlap * 0.08))
            if start_date and in_window:
                sim = min(0.99, sim + 0.25)
            elif start_date and not in_window:
                sim *= 0.55

            note_txt = (d.get("notes") or d.get("topic_notes") or "").strip()
            excerpt = f"Studied {d.get('duration_minutes', 0)} mins • Quiz score: {d.get('quiz_score', 'N/A')}% • {note_txt}"
            results.append({
                "source_type": "session",
                "source_id": d["id"],
                "memory_id": None,
                "document_id": None,
                "title": f"Study Session: {d['topic_title']}",
                "memory_type": "Study Session",
                "subject_id": d.get("subject_id"),
                "subject_name": d.get("subject_name") or "General",
                "subject_color": d.get("subject_color") or "#059669",
                "topic_title": d.get("topic_title") or "",
                "semester": "",
                "tags": ["Study Session", d.get("difficulty") or "Medium"],
                "source_label": f"Study Session ({rec_date})",
                "date": rec_date,
                "excerpt": excerpt[:260],
                "full_content": f"{d['topic_title']} ({d['subject_name']}, {rec_date}). {note_txt} {d.get('topic_notes','')}",
                "similarity": round(sim, 4),
                "similarity_pct": int(round(max(0.0, min(1.0, sim)) * 100)),
            })

    # Rank descending and keep meaningfully relevant results
    results.sort(key=lambda x: x["similarity"], reverse=True)
    filtered = [r for r in results if r["similarity"] >= 0.14][:limit]
    return {
        "query": query,
        "temporal_filter": temporal_label,
        "date_range": {"start": start_date, "end": end_date} if start_date else None,
        "model": EMBEDDING_MODEL_NAME,
        "total_candidates": len(results),
        "results": filtered,
    }


# -------------------------------------------------------------------------
# AI MEMORY ASSISTANT (STRICTLY GROUNDED RAG + OPTIONAL SERVER-SIDE GEMINI)
# -------------------------------------------------------------------------
def _try_gemini_rag_answer(question: str, citations: List[Dict[str, Any]]) -> Optional[str]:
    """Use server-side Gemini LLM strictly grounded on retrieved student context if GEMINI_API_KEY is set."""
    if not citations or not os.environ.get("GEMINI_API_KEY", "").strip():
        return None
    ctx_blocks = []
    for idx, c in enumerate(citations[:8], start=1):
        ctx_blocks.append(f"[Source {idx}] {c['title']} ({c['memory_type']}, {c['subject_name']}, {c.get('date','')})\n{c['full_content'][:900]}")
    prompt = (
        "You are the AI Digital Memory Assistant for a student. Answer ONLY using the provided student records below. "
        "Do NOT invent facts or use outside knowledge if it is not present in the sources. "
        "Always reference sources inline like [Source 1], [Source 2]. "
        "If the sources do not contain enough information, state clearly that it could not be found in the saved memories.\n\n"
        f"STUDENT QUESTION: {question}\n\n"
        "RETRIEVED STUDENT CONTEXT:\n" + "\n\n".join(ctx_blocks)
    )
    out, err = _call_gemini(prompt)
    return out if not err else None


def answer_with_memory_assistant(
    conn,
    student_id: int,
    question: str,
    compare_document_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Answer student questions strictly from retrieved memories, documents, and study sessions."""
    q = (question or "").strip()
    ql = q.lower()
    if not q:
        return {
            "answer": "Please enter a question about your saved memories, study sessions, or uploaded documents.",
            "found": False,
            "mode": "grounded-rag",
            "citations": [],
            "intent": "empty",
        }

    # 1. COMPARISON INTENT ("Compare my previous notes with this new document")
    is_compare = any(kw in ql for kw in ("compare", "difference between", "versus", "vs ")) and (
        "document" in ql or "pdf" in ql or "notes" in ql or compare_document_id
    )
    if is_compare:
        cursor = conn.cursor()
        if compare_document_id:
            cursor.execute("SELECT * FROM documents WHERE id = ? AND student_id = ?", (compare_document_id, student_id))
        else:
            cursor.execute("SELECT * FROM documents WHERE student_id = ? ORDER BY uploaded_at DESC, id DESC LIMIT 1", (student_id,))
        doc_row = cursor.fetchone()
        if not doc_row:
            return {
                "answer": "I could not find any uploaded document to compare with your previous notes. Upload a PDF, DOCX, PPTX, or TXT file in the Document Library first.",
                "found": False,
                "mode": "grounded-rag",
                "citations": [],
                "intent": "compare",
            }
        doc = dict(doc_row)
        doc_concepts = json.loads(doc.get("key_concepts_json") or "[]")
        doc_vec = compute_embedding(doc.get("extracted_text") or doc.get("summary") or doc["original_filename"])

        # Fetch prior manual memories (not generated from this same document)
        cursor.execute("""
        SELECT m.*, s.name as subject_name
        FROM memories m
        LEFT JOIN subjects s ON m.subject_id = s.id
        WHERE m.student_id = ?
          AND m.id NOT IN (SELECT memory_id FROM memory_sources WHERE student_id = ? AND document_id = ?)
        """, (student_id, student_id, doc["id"]))
        prior_mems = [dict(r) for r in cursor.fetchall()]

        if not prior_mems:
            return {
                "answer": (
                    f"I found your uploaded document **{doc['original_filename']}**, "
                    f"whose key concepts include: {', '.join(doc_concepts[:6]) or 'none extracted'}. "
                    "However, I could not find any separate previous notes in your saved memories to compare it against."
                ),
                "found": True,
                "mode": "grounded-rag",
                "intent": "compare",
                "citations": [{
                    "source_type": "document",
                    "source_id": doc["id"],
                    "document_id": doc["id"],
                    "memory_id": None,
                    "title": doc["original_filename"],
                    "memory_type": "Document",
                    "subject_name": "Uploaded Document",
                    "date": (doc.get("uploaded_at") or "")[:10],
                    "similarity_pct": 100,
                    "excerpt": (doc.get("summary") or "")[:220],
                }],
            }

        prior_text = " ".join(f"{m['title']} {m['content']}" for m in prior_mems)
        prior_concepts = extract_key_concepts(prior_text, max_items=12)
        overlap_score = int(round(max(0.0, cosine_similarity_vec(doc_vec, compute_embedding(prior_text))) * 100))

        doc_low = {c.lower(): c for c in doc_concepts}
        prior_low = {c.lower(): c for c in prior_concepts}
        shared = [doc_low[k] for k in doc_low if k in prior_low]
        new_in_doc = [doc_low[k] for k in doc_low if k not in prior_low]
        only_in_prior = [prior_low[k] for k in prior_low if k not in doc_low]

        lines = [
            f"### Comparison: Previous Notes vs `{doc['original_filename']}`",
            f"- **Semantic Overlap:** {overlap_score}% similarity across your {len(prior_mems)} prior note(s).",
            f"- **Shared Concepts:** {', '.join(shared[:6]) if shared else 'No exact shared headings — review semantic overlap above.'}",
            f"- **New in Uploaded Document:** {', '.join(new_in_doc[:6]) if new_in_doc else 'None newly detected.'}",
            f"- **Only in Your Previous Notes:** {', '.join(only_in_prior[:6]) if only_in_prior else 'None unique to prior notes.'}",
        ]
        if doc.get("summary"):
            lines.append(f"\n**Document Summary:** {doc['summary']} [Source 1]")

        citations = [{
            "source_type": "document",
            "source_id": doc["id"],
            "document_id": doc["id"],
            "memory_id": None,
            "title": doc["original_filename"],
            "memory_type": "Document",
            "subject_name": "Uploaded Document",
            "date": (doc.get("uploaded_at") or "")[:10],
            "similarity_pct": 100,
            "excerpt": (doc.get("summary") or "")[:220],
        }]
        for idx, pm in enumerate(prior_mems[:3], start=2):
            citations.append({
                "source_type": "memory",
                "source_id": pm["id"],
                "memory_id": pm["id"],
                "document_id": None,
                "title": pm["title"],
                "memory_type": pm["memory_type"],
                "subject_name": pm.get("subject_name") or "General",
                "date": pm.get("study_date") or (pm.get("created_at") or "")[:10],
                "similarity_pct": overlap_score,
                "excerpt": (pm.get("summary") or pm.get("content") or "")[:200],
            })
        return {
            "answer": "\n".join(lines),
            "found": True,
            "mode": "grounded-rag",
            "intent": "compare",
            "citations": citations,
        }

    # 2. Detect specialized query intent
    wants_formulas = any(k in ql for k in ("formula", "equation", "complexity", "derive"))
    wants_summary = any(k in ql for k in ("summarize", "summary", "everything i have studied", "overview of"))
    memory_type_filter = "Formulas" if wants_formulas else None

    search_out = semantic_search_student_knowledge(
        conn,
        student_id=student_id,
        query=q,
        limit=8,
        memory_type=memory_type_filter,
        include_sessions=True,
    )
    hits = search_out["results"]

    # If formula filter found nothing, retry broadly so formulas inside Notes/Documents still appear!
    if wants_formulas and not hits:
        search_out = semantic_search_student_knowledge(conn, student_id=student_id, query=q, limit=8, include_sessions=True)
        hits = search_out["results"]

    # Also prioritize specifically selected document chunks if user asked about it
    if compare_document_id:
        cursor = conn.cursor()
        cursor.execute("""
        SELECT c.*, doc.original_filename, doc.summary, doc.formulas_json, doc.definitions_json, doc.uploaded_at
        FROM memory_chunks c
        JOIN documents doc ON c.document_id = doc.id
        WHERE c.student_id = ? AND c.document_id = ?
        ORDER BY c.chunk_index ASC
        """, (student_id, compare_document_id))
        doc_chunks = [dict(r) for r in cursor.fetchall()]
        if doc_chunks:
            qv = compute_embedding(q)
            scored_dc = sorted(
                doc_chunks,
                key=lambda c: cosine_similarity_vec(qv, compute_embedding(c["content"])),
                reverse=True,
            )[:3]
            for dc in reversed(scored_dc):
                hits.insert(0, {
                    "source_type": "document",
                    "source_id": dc["document_id"],
                    "document_id": dc["document_id"],
                    "memory_id": dc.get("memory_id"),
                    "title": f"{dc['original_filename']} ({dc.get('chunk_label') or 'Excerpt'})",
                    "memory_type": "Document",
                    "subject_name": "Uploaded Document",
                    "date": (dc.get("uploaded_at") or "")[:10],
                    "similarity": 0.95,
                    "similarity_pct": 95,
                    "excerpt": dc["content"][:240],
                    "full_content": dc["content"],
                })

    # Strict anti-hallucination check
    if not hits or (hits[0]["similarity"] < 0.16 and not search_out["temporal_filter"]):
        return {
            "answer": (
                "I could not find relevant information about that in your saved memories, study sessions, "
                "or uploaded documents. Try saving a memory on this topic or uploading related lecture notes first."
            ),
            "found": False,
            "mode": "grounded-rag",
            "intent": "not_found",
            "citations": [],
        }

    # Check if optional server-side Gemini LLM is configured
    llm_answer = _try_gemini_rag_answer(q, hits)
    if llm_answer:
        return {
            "answer": llm_answer,
            "found": True,
            "mode": "gemini-rag",
            "intent": "formulas" if wants_formulas else ("summary" if wants_summary else "general"),
            "citations": hits[:6],
        }

    # Build strictly grounded extractive RAG response referencing [Source N]
    top_hits = hits[:5]
    lines: List[str] = []
    if search_out["temporal_filter"]:
        lines.append(f"Based on your records from **{search_out['temporal_filter']}**, here is what I found:\n")
    elif wants_formulas:
        lines.append("Here are the formulas and equations retrieved from your saved memories and documents:\n")
        found_eqs = []
        for idx, h in enumerate(top_hits, start=1):
            eqs = extract_formulas(h["full_content"], max_items=4)
            for eq in eqs:
                found_eqs.append(f"- `{eq}` [Source {idx}]")
        if found_eqs:
            lines.extend(found_eqs[:8])
        else:
            lines.append("No standalone equations were detected in matching items, so here are the closest saved notes:\n")
            for idx, h in enumerate(top_hits[:3], start=1):
                lines.append(f"- **{h['title']}** ({h['subject_name']}): {h['excerpt']} [Source {idx}]")
        return {
            "answer": "\n".join(lines),
            "found": True,
            "mode": "grounded-rag",
            "intent": "formulas",
            "citations": top_hits,
        }
    elif wants_summary:
        lines.append("Here is a grounded summary compiled from your matching memories and documents:\n")
    else:
        lines.append("Here is what I found in your saved academic memories and documents:\n")

    for idx, h in enumerate(top_hits, start=1):
        snippet = generate_summary(h["full_content"], max_sentences=2) if len(h["full_content"]) > 240 else h["full_content"].strip()
        snippet = re.sub(r"\s+", " ", snippet)[:320]
        lines.append(f"**{idx}. {h['title']}** ({h['memory_type']} • {h['subject_name']} • {h['similarity_pct']}% match)")
        lines.append(f"> {snippet} [Source {idx}]\n")

    return {
        "answer": "\n".join(lines).strip(),
        "found": True,
        "mode": "grounded-rag",
        "intent": "summary" if wants_summary else "general",
        "citations": top_hits,
    }


def generate_study_recommendations(conn, student_id: int) -> Dict[str, Any]:
    """Generate grounded, citation-backed study recommendations from saved student records."""
    cursor = conn.cursor()
    cursor.execute("""
    SELECT ss.study_date, ss.quiz_score, ss.mistakes_count, ss.difficulty, ss.notes,
           t.id as topic_id, t.title as topic_title, s.name as subject_name
    FROM study_sessions ss
    JOIN topics t ON ss.topic_id = t.id
    JOIN subjects s ON t.subject_id = s.id
    WHERE ss.student_id = ?
    ORDER BY ss.study_date DESC
    """, (student_id,))
    sessions = [dict(r) for r in cursor.fetchall()]

    cursor.execute("""
    SELECT m.id, m.title, m.memory_type, m.study_date, s.name as subject_name
    FROM memories m
    LEFT JOIN subjects s ON m.subject_id = s.id
    WHERE m.student_id = ?
    ORDER BY m.updated_at DESC
    LIMIT 10
    """, (student_id,))
    memories = [dict(r) for r in cursor.fetchall()]

    cursor.execute("SELECT id, original_filename, summary, uploaded_at FROM documents WHERE student_id = ? ORDER BY uploaded_at DESC LIMIT 5", (student_id,))
    docs = [dict(r) for r in cursor.fetchall()]

    if not sessions and not memories and not docs:
        return {
            "mode": "grounded-analytics",
            "summary": "No study records found yet. Create a memory, log a study session, or upload notes to receive personalized recommendations.",
            "recommendations": [],
        }

    recs = []
    seen_topics = set()
    now = datetime.now()
    for ss in sessions:
        tid = ss["topic_id"]
        if tid in seen_topics:
            continue
        seen_topics.add(tid)
        try:
            days_ago = max(0, (now - datetime.strptime(ss["study_date"][:10], "%Y-%m-%d")).days)
        except Exception:
            days_ago = 0
        score = ss.get("quiz_score")
        mistakes = ss.get("mistakes_count") or 0
        if (score is not None and score < 70) or mistakes >= 2 or days_ago >= 5:
            reasons = []
            if days_ago >= 5:
                reasons.append(f"{days_ago} days since last study")
            if score is not None and score < 70:
                reasons.append(f"quiz score {round(score)}%")
            if mistakes >= 2:
                reasons.append(f"{mistakes} recorded mistakes")
            recs.append({
                "priority": "HIGH" if (score is not None and score < 60) or days_ago >= 7 else "MEDIUM",
                "title": f"Revise {ss['topic_title']} ({ss['subject_name']})",
                "reason": ", ".join(reasons) or "Scheduled spaced repetition review",
                "source_type": "session",
                "source_label": f"Study Session ({ss['study_date']})",
            })

    if docs and not any(r["source_type"] == "document" for r in recs):
        d0 = docs[0]
        recs.append({
            "priority": "MEDIUM",
            "title": f"Quiz yourself on {d0['original_filename']}",
            "reason": "Recently uploaded document — active recall reinforces extracted concepts.",
            "source_type": "document",
            "document_id": d0["id"],
            "source_label": d0["original_filename"],
        })

    recs = recs[:6]
    summary_text = (
        f"Generated {len(recs)} personalized study recommendation(s) from your "
        f"{len(sessions)} session(s), {len(memories)} memory note(s), and {len(docs)} uploaded document(s)."
    )
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    mode = "grounded-analytics"
    if api_key and recs:
        try:
            from google import genai  # type: ignore
            client = genai.Client(api_key=api_key)
            resp = client.models.generate_content(
                model=_get_gemini_model(),
                contents=(
                    "Give a concise 2-sentence study coach plan strictly based on these recommendations:\n"
                    + json.dumps(recs)
                ),
            )
            txt = (getattr(resp, "text", None) or "").strip()
            if txt:
                summary_text = txt
                mode = "gemini-recommendations"
        except Exception:
            pass

    return {
        "mode": mode,
        "summary": summary_text,
        "recommendations": recs,
    }
