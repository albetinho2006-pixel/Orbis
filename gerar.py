#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ORBIS — gerar.py

Três fases, por esta ordem:
0. PASTA: lê a pasta pública ORBIS-ENTRADA no Drive e acrescenta ao
   books.json os PDFs que ainda não lá estão.
1. NOVAS: gera p/ para livros que ainda não têm página (máx. 50 por execução),
   já com botão exe.io. Salta as que já existem.
2. ANTIGAS: em páginas que já existem em p/ e ainda apontam para o Drive no
   botão BAIXAR PDF, encontra o book pelo slug, cria o link exe.io e troca
   SÓ o href do botão. Não regenera a página, não muda texto nem visual.

Regras:
- Nunca cria link exe.io duplicado para o mesmo PDF.
- Chave só de os.environ.get("EXEIO_API_KEY"). Nunca no código.
- Se a API falhar num PDF: mantém o link que estava, avisa no registo, continua.
- books.json: acrescenta novos, guarda o link exe.io em cada um, nunca apaga antigos.
- sitemap.xml regenerado com todas as páginas.
- Sem novidades → termina sem erro e sem apagar nada.

Requisitos:
    pip install PyMuPDF requests

Uso:
    EXEIO_API_KEY=... python gerar.py
"""

import os
import re
import sys
import json
import time
import unicodedata
import html as html_lib
from datetime import date

try:
    import fitz  # PyMuPDF
except ImportError:
    print("ERRO: falta PyMuPDF. Instala com: pip install PyMuPDF")
    sys.exit(1)

try:
    import requests
except ImportError:
    print("ERRO: falta requests. Instala com: pip install requests")
    sys.exit(1)

# ------------------------------------------------------------
# Configuração
# ------------------------------------------------------------
BOOKS_FILE = "books.json"
PAGE_TEMPLATE = "pagina.html"
VIDEOS_FILE = "videos.json"
OUTPUT_DIR = "p"
SITEMAP_FILE = "sitemap.xml"
SITE_URL = "https://orbis.pages.dev"
PASTA_ENTRADA_ID = "120h6lYjeN9IBRHrYUxBaix07OBzFg9hH"

MAX_NEW_PER_RUN = 50
EXEIO_API_URL = "https://exe.io/api"
EXEIO_TIMEOUT = 20
DRIVE_TIMEOUT = 30
DRIVE_RETRIES = 2
MAX_SECTIONS = 7
WORDS_PER_MINUTE = 200
MIN_WORDS_SHORT = 200

CATEGORY_TEMPLATES = {
    "ia-tecnologia": "Como aplicar a tecnologia no dia a dia?",
    "saude-bem-estar": "Que hábitos melhorar primeiro?",
    "negocios-empreendedorismo": "Como começar passo a passo?",
    "financas-pessoais": "Como organizar as finanças?",
    "desenvolvimento-pessoal": "Como criar novos hábitos?",
    "educacao-aprendizagem": "Como estudar melhor?",
    "psicologia-relacionamentos": "Como aplicar na vida real?",
    "ciencia-cultura": "O que é mais importante saber?",
}

# ------------------------------------------------------------
# Utilidades
# ------------------------------------------------------------

def slugify(text):
    nfkd = unicodedata.normalize("NFKD", text or "")
    s = "".join(c for c in nfkd if not unicodedata.combining(c))
    s = s.lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s or "sem-titulo"

def category_slugify(text):
    s = slugify(text)
    s = re.sub(r"-e-", "-", s)
    return s

def html_escape(s):
    return html_lib.escape(str(s or ""), quote=True)

def json_escape_string(s):
    return json.dumps(str(s or ""), ensure_ascii=False)[1:-1]

def first_sentence(text, max_chars=250):
    text = (text or "").strip()
    if not text:
        return ""
    m = re.match(r"^(.+?[.!?])(\s|$)", text)
    s = m.group(1).strip() if m else text
    if len(s) > max_chars:
        s = s[:max_chars].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    return s

def first_two_sentences(text):
    text = (text or "").strip()
    if not text:
        return ""
    matches = list(re.finditer(r"[.!?](\s|$)", text))
    if len(matches) >= 2:
        return text[: matches[1].end()].strip()
    if len(matches) == 1:
        return text[: matches[0].end()].strip()
    return first_sentence(text, 300)

# ------------------------------------------------------------
# Google Drive
# ------------------------------------------------------------

def extract_drive_id(url):
    if not url:
        return None
    m = re.search(r"/file/d/([a-zA-Z0-9_-]+)", url)
    if m:
        return m.group(1)
    m = re.search(r"[?&]id=([a-zA-Z0-9_-]+)", url)
    if m:
        return m.group(1)
    return None

def drive_direct_url(file_id):
    return "https://drive.google.com/uc?export=download&id=" + file_id

def download_pdf(file_id, timeout=DRIVE_TIMEOUT, retries=DRIVE_RETRIES):
    base = drive_direct_url(file_id)
    session = requests.Session()
    for _ in range(retries):
        try:
            r = session.get(base, stream=True, timeout=timeout, allow_redirects=True)
            if r.status_code != 200:
                time.sleep(1)
                continue
            ct = (r.headers.get("Content-Type") or "").lower()
            if "application/pdf" in ct or "application/octet-stream" in ct:
                return r.content
            if "text/html" in ct:
                r2 = session.get(base + "&confirm=t", stream=True, timeout=timeout)
                if r2.status_code == 200:
                    ct2 = (r2.headers.get("Content-Type") or "").lower()
                    if "pdf" in ct2 or "octet-stream" in ct2:
                        return r2.content
                m = re.search(r"confirm=([0-9A-Za-z_-]+)", r.text or "")
                if m:
                    r3 = session.get(
                        "https://drive.google.com/uc?export=download&confirm="
                        + m.group(1) + "&id=" + file_id,
                        stream=True, timeout=timeout,
                    )
                    if r3.status_code == 200:
                        ct3 = (r3.headers.get("Content-Type") or "").lower()
                        if "pdf" in ct3 or "octet-stream" in ct3:
                            return r3.content
            time.sleep(1)
        except Exception:
            time.sleep(2)
    return None

def listar_pdfs_pasta():
    """Lista os PDFs da pasta pública. Devolve [(file_id, nome), ...]."""
    url = "https://drive.google.com/embeddedfolderview?id=" + PASTA_ENTRADA_ID + "#list"
    try:
        r = requests.get(url, timeout=DRIVE_TIMEOUT)
        if r.status_code != 200:
            print("AVISO: pasta devolveu HTTP " + str(r.status_code))
            return []
        pagina = r.text
    except Exception as e:
        print("AVISO: nao consegui ler a pasta: " + str(e))
        return []
    ficheiros = []
    vistos = set()
    for file_id, nome in re.findall(
        r'id="entry-([\w-]+)".*?flip-entry-title">([^<]+)<', pagina, re.S
    ):
        nome = html_lib.unescape(nome).strip()
        if nome.lower().endswith(".pdf") and file_id not in vistos:
            vistos.add(file_id)
            ficheiros.append((file_id, nome))
    return ficheiros

def sincronizar_pasta(books):
    """Acrescenta ao books os PDFs da pasta que ainda não lá estão."""
    conhecidos = set()
    for b in books:
        for campo in ("drive", "pdf"):
            fid = extract_drive_id(b.get(campo) or "")
            if fid:
                conhecidos.add(fid)
    maior_id = 0
    for b in books:
        try:
            maior_id = max(maior_id, int(b.get("id") or 0))
        except (TypeError, ValueError):
            pass
    proximo_id = maior_id + 1
    novos = 0
    for file_id, nome in listar_pdfs_pasta():
        if file_id in conhecidos:
            continue
        titulo = re.sub(r"\.pdf$", "", nome, flags=re.I)
        titulo = titulo.replace("_", " ").replace("-", " ").strip()
        titulo = re.sub(r"\s+", " ", titulo) or "Sem titulo"
        books.append({
            "id": proximo_id,
            "title": titulo,
            "category": "Geral",
            "drive": "https://drive.google.com/file/d/" + file_id + "/view",
        })
        conhecidos.add(file_id)
        print("[PASTA] novo: " + titulo)
        proximo_id += 1
        novos += 1
    print("PDFs novos da pasta: " + str(novos))
    return books

# ------------------------------------------------------------
# exe.io
# ------------------------------------------------------------

def shorten_exeio(target_url, api_key):
    if not api_key or not target_url:
        return None
    try:
        r = requests.get(
            EXEIO_API_URL,
            params={"api": api_key, "url": target_url, "format": "json"},
            timeout=EXEIO_TIMEOUT,
            allow_redirects=False,
        )
        if r.status_code not in (200, 201, 301, 302):
            return None
        try:
            data = r.json()
        except Exception:
            text = (r.text or "").strip()
            if text.startswith("http"):
                return text
            return None
        if isinstance(data, dict):
            for key in ("shortenedUrl", "shortened_url", "short_url", "short", "link", "result", "url"):
                val = data.get(key)
                if isinstance(val, str) and val.startswith("http"):
                    return val
            inner = data.get("data")
            if isinstance(inner, dict):
                for key in ("shortenedUrl", "shortened_url", "short_url", "short", "link"):
                    val = inner.get(key)
                    if isinstance(val, str) and val.startswith("http"):
                        return val
        return None
    except Exception:
        return None

# ------------------------------------------------------------
# Extração de texto (PyMuPDF)
# ------------------------------------------------------------

def extract_text_pages(pdf_bytes):
    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception:
        return []
    out = []
    try:
        for i in range(len(doc)):
            try:
                txt = doc[i].get_text("text") or ""
            except Exception:
                txt = ""
            out.append((i, txt))
    finally:
        try:
            doc.close()
        except Exception:
            pass
    return out

def is_cover_like(text):
    lines = [l for l in (text or "").splitlines() if l.strip()]
    return len(lines) <= 3 and len(text or "") < 200

def is_toc_like(text):
    low = (text or "").lower()
    keys = ["indice", "índice", "conteudo", "conteúdo", "sumario", "sumário",
            "table of contents", "contents"]
    if not any(k in low for k in keys):
        return False
    lines = [l for l in text.splitlines() if l.strip()]
    if len(lines) < 3:
        return False
    short = sum(1 for l in lines if len(l) < 80)
    return short / max(1, len(lines)) >= 0.5

def clean_text(text):
    text = (text or "").replace("\u00a0", " ")
    lines = []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if re.fullmatch(r"\d{1,4}", s):
            continue
        lines.append(s)
    return "\n".join(lines)

def useful_text_from_pages(pages):
    if not pages:
        return ""
    start = 0
    while start < len(pages) and start < 3:
        _, txt = pages[start]
        if is_cover_like(txt) or is_toc_like(txt):
            start += 1
        else:
            break
    if start >= len(pages):
        start = 0
    chunks = []
    for _, txt in pages[start:]:
        c = clean_text(txt)
        if c:
            chunks.append(c)
    return "\n\n".join(chunks)

def split_paragraphs(text):
    if not text:
        return []
    blocks = re.split(r"\n\s*\n+", text)
    if len(blocks) < 5:
        blocks = [l.strip() for l in text.splitlines() if l.strip()]
    return [b.strip() for b in blocks if b.strip() and len(b.strip()) >= 20]

# ------------------------------------------------------------
# Construção de blocos HTML/JSON
# ------------------------------------------------------------

def build_answer(text):
    a = first_two_sentences(text)
    return a or first_sentence(text, 300)

def build_sections(paragraphs, max_sections=MAX_SECTIONS):
    if not paragraphs:
        return []
    n = min(max_sections, max(1, len(paragraphs)))
    per = max(1, len(paragraphs) // n)
    sections = []
    idx = 0
    for i in range(n):
        chunk = paragraphs[idx:] if i == n - 1 else paragraphs[idx:idx + per]
        idx += per
        if not chunk:
            continue
        heading = first_sentence(chunk[0], 70)
        if len(heading) < 8:
            heading = "Parte " + str(i + 1)
        sections.append({"heading": heading, "body": chunk})
    return sections

def build_content_html(sections):
    parts = []
    for i, s in enumerate(sections, start=1):
        parts.append('<h2 id="seccao-' + str(i) + '">' + html_escape(s["heading"]) + "</h2>")
        for p in s["body"]:
            parts.append("<p>" + html_escape(p) + "</p>")
    return "\n".join(parts)

def build_toc_html(sections):
    if not sections:
        return ""
    items = ""
    for i, s in enumerate(sections, start=1):
        items += '<li><a href="#seccao-' + str(i) + '">' + html_escape(s["heading"]) + "</a></li>"
    return (
        '<nav class="toc" aria-label="Índice do guia">'
        '<p class="toc__title">Neste guia</p>'
        '<ol class="toc__list">' + items + "</ol>"
        "</nav>"
    )

def build_faq(title, category_slug, sections):
    q1 = "O que devo saber sobre " + title + "?"
    q2 = CATEGORY_TEMPLATES.get(category_slug, "Quais são os pontos principais?")
    q3 = "Como aplicar na prática?"
    q4 = "Quais erros evitar?"
    q5 = "Onde encontrar mais informação?"

    def sec_answer(i, fallback):
        if i < len(sections) and sections[i]["body"]:
            return first_sentence(sections[i]["body"][0], 300)
        return fallback

    a1 = ""
    if sections and sections[0]["body"]:
        a1 = first_two_sentences(sections[0]["body"][0])
    if not a1:
        a1 = "Consulta o guia completo em PDF no fim desta página."

    return [
        (q1, a1),
        (q2, sec_answer(1, a1)),
        (q3, sec_answer(2, a1)),
        (q4, sec_answer(3, a1)),
        (q5, "No fim desta página podes baixar o guia completo em PDF de 15 páginas, para ler sem internet."),
    ]

def build_faq_html(faqs):
    parts = []
    for q, a in faqs:
        parts.append(
            '<details class="faq__item">'
            "<summary>" + html_escape(q) + "</summary>"
            '<div class="faq__answer">' + html_escape(a) + "</div>"
            "</details>"
        )
    return "\n".join(parts)

def build_faq_schema(faqs):
    items = []
    for q, a in faqs:
        items.append({
            "@type": "Question",
            "name": q,
            "acceptedAnswer": {"@type": "Answer", "text": a},
        })
    s = json.dumps(items, ensure_ascii=False)
    return s.replace("</", "<\\/")

def build_description(answer, fallback_text):
    src = (answer or fallback_text or "").strip()
    if not src:
        return ""
    if len(src) <= 150:
        return src
    cut = src[:150]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(".,;:") + "…"

def build_reading_time(text):
    words = len((text or "").split())
    minutes = max(1, round(words / WORDS_PER_MINUTE))
    return str(minutes) + " min"

def build_related_html(books, current_idx, current_category):
    same = []
    same_ids = set()
    for i, b in enumerate(books):
        if i == current_idx or i in same_ids:
            continue
        if b.get("_category_slug") == current_category:
            same.append(b)
            same_ids.add(i)
        if len(same) >= 4:
            break
    if len(same) < 4:
        for i, b in enumerate(books):
            if i == current_idx or i in same_ids:
                continue
            same.append(b)
            same_ids.add(i)
            if len(same) >= 4:
                break
    parts = []
    for b in same:
        slug = b.get("_slug") or ""
        title = b.get("title") or ""
        cat = b.get("category") or ""
        exc = b.get("_excerpt_short") or ""
        parts.append(
            '<a class="card topic-card" href="../p/' + html_escape(slug) + '.html">'
            '<div class="topic-card__cover" aria-hidden="true">'
            '<span class="topic-card__cover-text">' + html_escape(title) + "</span>"
            "</div>"
            '<div class="topic-card__body">'
            '<span class="topic-card__category">' + html_escape(cat) + "</span>"
            '<h3 class="topic-card__title">' + html_escape(title) + "</h3>"
            + ('<p class="topic-card__excerpt">' + html_escape(exc) + "</p>" if exc else "")
            + "</div></a>"
        )
    return "\n".join(parts)

def pick_video(videos, category_slug):
    if not videos or not category_slug:
        return None
    for v in videos.get(category_slug, []) or []:
        if v.get("youtube_id"):
            return v
    return None

def remove_video_block(html):
    return re.sub(
        r"<!--\s*VIDEO_INICIO\s*-->.*?<!--\s*VIDEO_FIM\s*-->",
        "",
        html,
        flags=re.DOTALL,
    )

def preprocess_template_for_json(template):
    def replace_in_block(match):
        block = match.group(0)
        block = re.sub(r"\{\{\s*TITLE\s*\}\}", "{{TITLE_JSON}}", block)
        block = re.sub(r"\{\{\s*DESCRIPTION\s*\}\}", "{{DESCRIPTION_JSON}}", block)
        return block
    return re.sub(
        r'<script type="application/ld\+json">.*?</script>',
        replace_in_block,
        template,
        flags=re.DOTALL,
    )

def replace_placeholders(template, mapping):
    out = template
    for k, v in mapping.items():
        out = out.replace("{{" + k + "}}", str(v))
    return out

def find_leftover_placeholders(html):
    return re.findall(r"\{\{[A-Z0-9_]+\}\}", html or "")

# ------------------------------------------------------------
# Botão BAIXAR PDF — leitura e troca do href
# ------------------------------------------------------------

def find_btn_gold_href(html):
    pattern = re.compile(r'<a\b[^>]*\bclass="[^"]*\bbtn-gold\b[^"]*"[^>]*>', re.IGNORECASE)
    m = pattern.search(html)
    if not m:
        return None, -1, -1, ""
    anchor = m.group(0)
    hm = re.search(r'\bhref="([^"]*)"', anchor)
    if not hm:
        return None, -1, -1, anchor
    return hm.group(1), hm.start(1), hm.end(1), anchor

def replace_btn_gold_href(html, new_href):
    pattern = re.compile(r'<a\b[^>]*\bclass="[^"]*\bbtn-gold\b[^"]*"[^>]*>', re.IGNORECASE)
    m = pattern.search(html)
    if not m:
        return html, None
    anchor = m.group(0)
    hm = re.search(r'\bhref="([^"]*)"', anchor)
    if not hm:
        return html, None
    old_href = hm.group(1)
    new_anchor = anchor[:hm.start(1)] + new_href + anchor[hm.end(1):]
    new_html = html[:m.start()] + new_anchor + html[m.end():]
    return new_html, old_href

# ------------------------------------------------------------
# Geração de uma página nova
# ------------------------------------------------------------

def generate_new_page(book, books_all, idx, template, videos, today, api_key, shortened_cache):
    title = (book.get("title") or "").strip() or "Sem título"
    category = (book.get("category") or "").strip() or "Geral"
    category_slug = book["_category_slug"]
    slug = book["_slug"]

    drive_id = extract_drive_id(book.get("drive") or "") or extract_drive_id(book.get("pdf") or "")
    if not drive_id:
        return False, "sem ID do Drive", None

    exeio_url = None
    for field in ("exeio", "pdf"):
        val = book.get(field) or ""
        if val and "exe.io" in val:
            exeio_url = val
            break

    if not exeio_url:
        if not api_key:
            return False, "EXEIO_API_KEY ausente (não dá para gerar com botão exe.io)", None
        if drive_id in shortened_cache:
            exeio_url = shortened_cache[drive_id]
        else:
            direct = drive_direct_url(drive_id)
            exeio_url = shorten_exeio(direct, api_key)
            if not exeio_url:
                return False, "exe.io falhou", None
            shortened_cache[drive_id] = exeio_url

    pdf_bytes = download_pdf(drive_id)
    if not pdf_bytes:
        return False, "download falhou", exeio_url

    pages = extract_text_pages(pdf_bytes)
   200

def is_toc_like(text):
    low = (text or "").lower()
    keys = ["indice", "índice", "conteudo", "conteúdo", "sumario", "sumário",
            "table of contents", "contents"]
    if not any(k in low for k in keys):
        return False
    lines = [l for l in text.splitlines() if l.strip()]
    if len(lines) < 3:
        return False
    short = sum(1 for l in lines if len(l) < 80)
    return short / max(1, len(lines)) >= 0.5

def clean_text(text):
    text = (text or "").replace("\u00a0", " ")
    lines = []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if re.fullmatch(r"\d{1,4}", s):
            continue
        lines.append(s)
    return "\n".join(lines)

def useful_text_from_pages(pages):
    if not pages:
        return ""
    start = 0
    while start < len(pages) and start < 3:
        _, txt = pages[start]
        if is_cover_like(txt) or is_toc_like(txt):
            start += 1
        else:
            break
    if start >= len(pages):
        start = 0
    chunks = []
    for _, txt in pages[start:]:
        c = clean_text(txt)
        if c:
            chunks.append(c)
    return "\n\n".join(chunks)

def split_paragraphs(text):
    if not text:
        return []
    blocks = re.split(r"\n\s*\n+", text)
    if len(blocks) < 5:
        blocks = [l.strip() for l in text.splitlines() if l.strip()]
    return [b.strip() for b in blocks if b.strip() and len(b.strip()) >= 20]

# ------------------------------------------------------------
# Construção de blocos HTML/JSON
# ------------------------------------------------------------

def build_answer(text):
    a = first_two_sentences(text)
    return a or first_sentence(text, 300)

def build_sections(paragraphs, max_sections=MAX_SECTIONS):
    if not paragraphs:
        return []
    n = min(max_sections, max(1, len(paragraphs)))
    per = max(1, len(paragraphs) // n)
    sections = []
    idx = 0
    for i in range(n):
        chunk = paragraphs[idx:] if i == n - 1 else paragraphs[idx:idx + per]
        idx += per
        if not chunk:
            continue
        heading = first_sentence(chunk[0], 70)
        if len(heading) < 8:
            heading = "Parte " + str(i + 1)
        sections.append({"heading": heading, "body": chunk})
    return sections

def build_content_html(sections):
    parts = []
    for i, s in enumerate(sections, start=1):
        parts.append('<h2 id="seccao-' + str(i) + '">' + html_escape(s["heading"]) + "</h2>")
        for p in s["body"]:
            parts.append("<p>" + html_escape(p) + "</p>")
    return "\n".join(parts)

def build_toc_html(sections):
    if not sections:
        return ""
    items = ""
    for i, s in enumerate(sections, start=1):
        items += '<li><a href="#seccao-' + str(i) + '">' + html_escape(s["heading"]) + "</a></li>"
    return (
        '<nav class="toc" aria-label="Índice do guia">'
        '<p class="toc__title">Neste guia</p>'
        '<ol class="toc__list">' + items + "</ol>"
        "</nav>"
    )

def build_faq(title, category_slug, sections):
    q1 = "O que devo saber sobre " + title + "?"
    q2 = CATEGORY_TEMPLATES.get(category_slug, "Quais são os pontos principais?")
    q3 = "Como aplicar na prática?"
    q4 = "Quais erros evitar?"
    q5 = "Onde encontrar mais informação?"

    def sec_answer(i, fallback):
        if i < len(sections) and sections[i]["body"]:
            return first_sentence(sections[i]["body"][0], 300)
        return fallback

    a1 = ""
    if sections and sections[0]["body"]:
        a1 = first_two_sentences(sections[0]["body"][0])
    if not a1:
        a1 = "Consulta o guia completo em PDF no fim desta página."

    return [
        (q1, a1),
        (q2, sec_answer(1, a1)),
        (q3, sec_answer(2, a1)),
        (q4, sec_answer(3, a1)),
        (q5, "No fim desta página podes baixar o guia completo em PDF de 15 páginas, para ler sem internet."),
    ]

def build_faq_html(faqs):
    parts = []
    for q, a in faqs:
        parts.append(
            '<details class="faq__item">'
            "<summary>" + html_escape(q) + "</summary>"
            '<div class="faq__answer">' + html_escape(a) + "</div>"
            "</details>"
        )
    return "\n".join(parts)

def build_faq_schema(faqs):
    items = []
    for q, a in faqs:
        items.append({
            "@type": "Question",
            "name": q,
            "acceptedAnswer": {"@type": "Answer", "text": a},
        })
    s = json.dumps(items, ensure_ascii=False)
    return s.replace("</", "<\\/")

def build_description(answer, fallback_text):
    src = (answer or fallback_text or "").strip()
    if not src:
        return ""
    if len(src) <= 150:
        return src
    cut = src[:150]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(".,;:") + "…"

def build_reading_time(text):
    words = len((text or "").split())
    minutes = max(1, round(words / WORDS_PER_MINUTE))
    return str(minutes) + " min"

def build_related_html(books, current_idx, current_category):
    same = []
    same_ids = set()
    for i, b in enumerate(books):
        if i == current_idx or i in same_ids:
            continue
        if b.get("_category_slug") == current_category:
            same.append(b)
            same_ids.add(i)
        if len(same) >= 4:
            break
    if len(same) < 4:
        for i, b in enumerate(books):
            if i == current_idx or i in same_ids:
                continue
            same.append(b)
            same_ids.add(i)
            if len(same) >= 4:
                break
    parts = []
    for b in same:
        slug = b.get("_slug") or ""
        title = b.get("title") or ""
        cat = b.get("category") or ""
        exc = b.get("_excerpt_short") or ""
        parts.append(
            '<a class="card topic-card" href="../p/' + html_escape(slug) + '.html">'
            '<div class="topic-card__cover" aria-hidden="true">'
            '<span class="topic-card__cover-text">' + html_escape(title) + "</span>"
            "</div>"
            '<div class="topic-card__body">'
            '<span class="topic-card__category">' + html_escape(cat) + "</span>"
            '<h3 class="topic-card__title">' + html_escape(title) + "</h3>"
            + ('<p class="topic-card__excerpt">' + html_escape(exc) + "</p>" if exc else "")
            + "</div></a>"
        )
    return "\n".join(parts)

def pick_video(videos, category_slug):
    if not videos or not category_slug:
        return None
    for v in videos.get(category_slug, []) or []:
        if v.get("youtube_id"):
            return v
    return None

def remove_video_block(html):
    return re.sub(
        r"<!--\s*VIDEO_INICIO\s*-->.*?<!--\s*VIDEO_FIM\s*-->",
        "",
        html,
        flags=re.DOTALL,
    )

def preprocess_template_for_json(template):
    def replace_in_block(match):
        block = match.group(0)
        block = re.sub(r"\{\{\s*TITLE\s*\}\}", "{{TITLE_JSON}}", block)
        block = re.sub(r"\{\{\s*DESCRIPTION\s*\}\}", "{{DESCRIPTION_JSON}}", block)
        return block
    return re.sub(
        r'<script type="application/ld\+json">.*?</script>',
        replace_in_block,
        template,
        flags=re.DOTALL,
    )

def replace_placeholders(template, mapping):
    out = template
    for k, v in mapping.items():
        out = out.replace("{{" + k + "}}", str(v))
    return out

def find_leftover_placeholders(html):
    return re.findall(r"\{\{[A-Z0-9_]+\}\}", html or "")

# ------------------------------------------------------------
# Botão BAIXAR PDF — leitura e troca do href
# ------------------------------------------------------------

def find_btn_gold_href(html):
    pattern = re.compile(r'<a\b[^>]*\bclass="[^"]*\bbtn-gold\b[^"]*"[^>]*>', re.IGNORECASE)
    m = pattern.search(html)
    if not m:
        return None, -1, -1, ""
    anchor = m.group(0)
    hm = re.search(r'\bhref="([^"]*)"', anchor)
    if not hm:
        return None, -1, -1, anchor
    return hm.group(1), hm.start(1), hm.end(1), anchor

def replace_btn_gold_href(html, new_href):
    pattern = re.compile(r'<a\b[^>]*\bclass="[^"]*\bbtn-gold\b[^"]*"[^>]*>', re.IGNORECASE)
    m = pattern.search(html)
    if not m:
        return html, None
    anchor = m.group(0)
    hm = re.search(r'\bhref="([^"]*)"', anchor)
    if not hm:
        return html, None
    old_href = hm.group(1)
    new_anchor = anchor[:hm.start(1)] + new_href + anchor[hm.end(1):]
    new_html = html[:m.start()] + new_anchor + html[m.end():]
    return new_html, old_href

# ------------------------------------------------------------
# Geração de uma página nova
# ------------------------------------------------------------

def generate_new_page(book, books_all, idx, template, videos, today, api_key, shortened_cache):
    title = (book.get("title") or "").strip() or "Sem título"
    category = (book.get("category") or "").strip() or "Geral"
    category_slug = book["_category_slug"]
    slug = book["_slug"]

    drive_id = extract_drive_id(book.get("drive") or "") or extract_drive_id(book.get("pdf") or "")
    if not drive_id:
        return False, "sem ID do Drive", None

    exeio_url = None
    for field in ("exeio", "pdf"):
        val = book.get(field) or ""
        if val and "exe.io" in val:
            exeio_url = val
            break

    if not exeio_url:
        if not api_key:
            return False, "EXEIO_API_KEY ausente (não dá para gerar com botão exe.io)", None
        if drive_id in shortened_cache:
            exeio_url = shortened_cache[drive_id]
        else:
            direct = drive_direct_url(drive_id)
            exeio_url = shorten_exeio(direct, api_key)
            if not exeio_url:
                return False, "exe.io falhou", None
            shortened_cache[drive_id] = exeio_url

    pdf_bytes = download_pdf(drive_id)
    if not pdf_bytes:
        return False, "download falhou", exeio_url

    pages = extract_text_pages(pdf_bytes)
    i in range(n):
        chunk = paragraphs[idx:] if i == n - 1 else paragraphs[idx:idx + per]
        idx += per
        if not chunk:
            continue
        heading = first_sentence(chunk[0], 70)
        if len(heading) < 8:
            heading = "Parte " + str(i + 1)
        sections.append({"heading": heading, "body": chunk})
    return sections

def build_content_html(sections):
    parts = []
    for i, s in enumerate(sections, start=1):
        parts.append('<h2 id="seccao-' + str(i) + '">' + html_escape(s["heading"]) + "</h2>")
        for p in s["body"]:
            parts.append("<p>" + html_escape(p) + "</p>")
    return "\n".join(parts)

def build_toc_html(sections):
    if not sections:
        return ""
    items = ""
    for i, s in enumerate(sections, start=1):
        items += '<li><a href="#seccao-' + str(i) + '">' + html_escape(s["heading"]) + "</a></li>"
    return (
        '<nav class="toc" aria-label="Índice do guia">'
        '<p class="toc__title">Neste guia</p>'
        '<ol class="toc__list">' + items + "</ol>"
        "</nav>"
    )

def build_faq(title, category_slug, sections):
    q1 = "O que devo saber sobre " + title + "?"
    q2 = CATEGORY_TEMPLATES.get(category_slug, "Quais são os pontos principais?")
    q3 = "Como aplicar na prática?"
    q4 = "Quais erros evitar?"
    q5 = "Onde encontrar mais informação?"

    def sec_answer(i, fallback):
        if i < len(sections) and sections[i]["body"]:
            return first_sentence(sections[i]["body"][0], 300)
        return fallback

    a1 = ""
    if sections and sections[0]["body"]:
        a1 = first_two_sentences(sections[0]["body"][0])
    if not a1:
        a1 = "Consulta o guia completo em PDF no fim desta página."

    return [
        (q1, a1),
        (q2, sec_answer(1, a1)),
        (q3, sec_answer(2, a1)),
        (q4, sec_answer(3, a1)),
        (q5, "No fim desta página podes baixar o guia completo em PDF de 15 páginas, para ler sem internet."),
    ]

def build_faq_html(faqs):
    parts = []
    for q, a in faqs:
        parts.append(
            '<details class="faq__item">'
            "<summary>" + html_escape(q) + "</summary>"
            '<div class="faq__answer">' + html_escape(a) + "</div>"
            "</details>"
        )
    return "\n".join(parts)

def build_faq_schema(faqs):
    items = []
    for q, a in faqs:
        items.append({
            "@type": "Question",
            "name": q,
            "acceptedAnswer": {"@type": "Answer", "text": a},
        })
    s = json.dumps(items, ensure_ascii=False)
    return s.replace("</", "<\\/")

def build_description(answer, fallback_text):
    src = (answer or fallback_text or "").strip()
    if not src:
        return ""
    if len(src) <= 150:
        return src
    cut = src[:150]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(".,;:") + "…"

def build_reading_time(text):
    words = len((text or "").split())
    minutes = max(1, round(words / WORDS_PER_MINUTE))
    return str(minutes) + " min"

def build_related_html(books, current_idx, current_category):
    same = []
    same_ids = set()
    for i, b in enumerate(books):
        if i == current_idx or i in same_ids:
            continue
        if b.get("_category_slug") == current_category:
            same.append(b)
            same_ids.add(i)
        if len(same) >= 4:
            break
    if len(same) < 4:
        for i, b in enumerate(books):
            if i == current_idx or i in same_ids:
                continue
            same.append(b)
            same_ids.add(i)
            if len(same) >= 4:
                break
    parts = []
    for b in same:
        slug = b.get("_slug") or ""
        title = b.get("title") or ""
        cat = b.get("category") or ""
        exc = b.get("_excerpt_short") or ""
        parts.append(
            '<a class="card topic-card" href="../p/' + html_escape(slug) + '.html">'
            '<div class="topic-card__cover" aria-hidden="true">'
            '<span class="topic-card__cover-text">' + html_escape(title) + "</span>"
            "</div>"
            '<div class="topic-card__body">'
            '<span class="topic-card__category">' + html_escape(cat) + "</span>"
            '<h3 class="topic-card__title">' + html_escape(title) + "</h3>"
            + ('<p class="topic-card__excerpt">' + html_escape(exc) + "</p>" if exc else "")
            + "</div></a>"
        )
    return "\n".join(parts)

def pick_video(videos, category_slug):
    if not videos or not category_slug:
        return None
    for v in videos.get(category_slug, []) or []:
        if v.get("youtube_id"):
            return v
    return None

def remove_video_block(html):
    return re.sub(
        r"<!--\s*VIDEO_INICIO\s*-->.*?<!--\s*VIDEO_FIM\s*-->",
        "",
        html,
        flags=re.DOTALL,
    )

def preprocess_template_for_json(template):
    def replace_in_block(match):
        block = match.group(0)
        block = re.sub(r"\{\{\s*TITLE\s*\}\}", "{{TITLE_JSON}}", block)
        block = re.sub(r"\{\{\s*DESCRIPTION\s*\}\}", "{{DESCRIPTION_JSON}}", block)
        return block
    return re.sub(
        r'<script type="application/ld\+json">.*?</script>',
        replace_in_block,
        template,
        flags=re.DOTALL,
    )

def replace_placeholders(template, mapping):
    out = template
    for k, v in mapping.items():
        out = out.replace("{{" + k + "}}", str(v))
    return out

def find_leftover_placeholders(html):
    return re.findall(r"\{\{[A-Z0-9_]+\}\}", html or "")

# ------------------------------------------------------------
# Botão BAIXAR PDF — leitura e troca do href
# ------------------------------------------------------------

def find_btn_gold_href(html):
    """Encontra o href do primeiro <a> com class="btn-gold". Devolve (href, span_start, span_end, anchor_string)."""
    pattern = re.compile(r'<a\b[^>]*\bclass="[^"]*\bbtn-gold\b[^"]*"[^>]*>', re.IGNORECASE)
    m = pattern.search(html)
    if not m:
        return None, -1, -1, ""
    anchor = m.group(0)
    hm = re.search(r'\bhref="([^"]*)"', anchor)
    if not hm:
        return None, -1, -1, anchor
    return hm.group(1), hm.start(1), hm.end(1), anchor

def replace_btn_gold_href(html, new_href):
    """Troca o href do primeiro botão btn-gold. Devolve (novo_html, href_antigo)."""
    href, s, e, _ = find_btn_gold_href(html)
    if href is None or s < 0:
        return html, None
    # Reconstrói o anchor com o novo href, preservando tudo o resto
    anchor_start = html.rfind("<a", 0, html.find('class="btn-gold"', 0) if 'class="btn-gold"' in html else len(html))
    # Mais simples: substitui só o valor entre as posições s..e do primeiro btn-gold
    # Como find_btn_gold_href já devolveu o span dentro do anchor, precisamos do offset
    # do anchor no html completo.
    pattern = re.compile(r'<a\b[^>]*\bclass="[^"]*\bbtn-gold\b[^"]*"[^>]*>', re.IGNORECASE)
    m = pattern.search(html)
    if not m:
        return html, None
    anchor = m.group(0)
    hm = re.search(r'\bhref="([^"]*)"', anchor)
    if not hm:
        return html, None
    old_href = hm.group(1)
    new_anchor = anchor[:hm.start(1)] + new_href + anchor[hm.end(1):]
    new_html = html[:m.start()] + new_anchor + html[m.end():]
    return new_html, old_href

# ------------------------------------------------------------
# Geração de uma página nova
# ------------------------------------------------------------

def generate_new_page(book, books_all, idx, template, videos, today, api_key, shortened_cache):
    """Gera p/SLUG.html para um livro. Devolve (ok, motivo, exeio_url)."""
    title = (book.get("title") or "").strip() or "Sem título"
    category = (book.get("category") or "").strip() or "Geral"
    category_slug = book["_category_slug"]
    slug = book["_slug"]

    # Drive ID
    drive_id = extract_drive_id(book.get("drive") or "") or extract_drive_id(book.get("pdf") or "")
    if not drive_id:
        return False, "sem ID do Drive", None

    # Link exe.io: reaproveita se já existir no book; senão cria
    exeio_url = None
    for field in ("exeio", "pdf"):
        val = book.get(field) or ""
        if val and "exe.io" in val:
            exeio_url = val
            break

    if not exeio_url:
        if not api_key:
            return False, "EXEIO_API_KEY ausente (não dá para gerar com botão exe.io)", None
        if drive_id in shortened_cache:
            exeio_url = shortened_cache[drive_id]
        else:
            direct = drive_direct_url(drive_id)
            exeio_url = shorten_exeio(direct, api_key)
            if not exeio_url:
                return False, "exe.io falhou", None
            shortened_cache[drive_id] = exeio_url

    # Download do PDF
    pdf_bytes = download_pdf(drive_id)
    if not pdf_bytes:
        return False, "download falhou", exeio_url

    # Extração
    pages = extract_text_pages(pdf_bytes)
    if not pages:
        return False, "PDF sem texto extraível", exeio_url

    useful_text = useful_text_from_pages(pages)
    paragraphs = split_paragraphs(useful_text)
    if not paragraphs:
        return False, "sem parágrafos utilizáveis", exeio_url

    total_words = len(useful_text.split())
    short_flag = (total_words < MIN_WORDS_SHORT or len(paragraphs) < 3)

    sections = build_sections(paragraphs, MAX_SECTIONS)
    answer = build_answer(useful_text)
    content_html = build_content_html(sections)
    toc_html = build_toc_html(sections)
    faqs = build_faq(title, category_slug, sections)
    faq_html = build_faq_html(faqs)
    faq_schema = build_faq_schema(faqs)
    description = build_description(answer, useful_text)
    reading_time = build_reading_time(useful_text)
    related_html = build_related_html(books_all, idx, category_slug)
    video = pick_video(videos, category_slug)

    exc_short = description[:120].rstrip(".,;:") + "…" if len(description) > 120 else description
    book["_excerpt_short"] = exc_short

    mapping = {
        "TITLE": html_escape(title),
        "TITLE_JSON": json_escape_string(title),
        "DESCRIPTION": html_escape(description),
        "DESCRIPTION_JSON": json_escape_string(description),
        "CATEGORY": html_escape(category),
        "CATEGORY_SLUG": category_slug,
        "SLUG": slug,
        "ANSWER": html_escape(answer),
        "CONTENT": content_html,
        "FAQ_HTML": faq_html,
        "FAQ_SCHEMA": faq_schema,
        "VIDEO_ID": (video["youtube_id"] if video else ""),
        "VIDEO_TITLE": (html_escape(video.get("title") or "") if video else ""),
        "PDF_EXEIO_URL": html_escape(exeio_url),
        "RELATED_HTML": related_html,
        "READING_TIME": reading_time,
        "DATE": today,
        "TOC_HTML": toc_html,
    }

    html = replace_placeholders(template, mapping)
    if not video:
        html = remove_video_block(html)

    leftovers = find_leftover_placeholders(html)
    if leftovers:
        return False, "marcadores restantes: " + str(sorted(set(leftovers))), exeio_url

    out_path = os.path.join(OUTPUT_DIR, slug + ".html")
    try:
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(html)
    except Exception as e:
        return False, "erro ao gravar: " + str(e), exeio_url

    # Atualiza book
    book["slug"] = slug
    book["url"] = "p/" + slug + ".html"
    book["pdf"] = exeio_url
    book["exeio"] = exeio_url
    if short_flag:
        return True, "texto curto (" + str(total_words) + " palavras)", exeio_url
    return True, "ok", exeio_url

# ------------------------------------------------------------
# Fase 2 — Swap Drive -> exe.io nas páginas existentes
# ------------------------------------------------------------

def swap_existing_page(book, page_path, api_key, shortened_cache):
    """Lê a página existente. Se o botão apontar para o Drive, troca para exe.io.
    Devolve (status, motivo) onde status é 'swapped' | 'skipped' | 'error'.
    """
    try:
        with open(page_path, "r", encoding="utf-8") as f:
            html = f.read()
    except Exception as e:
        return "error", "não consegui ler: " + str(e)

    href, _, _, _ = find_btn_gold_href(html)
    if href is None:
        return "skipped", "sem botão btn-gold"

    low = href.lower()
    if "exe.io" in low:
        return "skipped", "já tem exe.io"
    if "drive.google" not in low:
        return "skipped", "href não é Drive nem exe.io"

    # Encontrar Drive ID a partir do href ou do book
    drive_id = extract_drive_id(href) or extract_drive_id(book.get("drive") or "")
    if not drive_id:
        return "error", "sem ID do Drive"

    # Reaproveita exe.io se já existir no book
    exeio_url = None
    for field in ("exeio", "pdf"):
        val = book.get(field) or ""
        if val and "exe.io" in val:
            exeio_url = val
            break

    if not exeio_url:
        if not api_key:
            return "error", "EXEIO_API_KEY ausente (mantém link antigo)"
        if drive_id in shortened_cache:
            exeio_url = shortened_cache[drive_id]
        else:
            direct = drive_direct_url(drive_id)
            exeio_url = shorten_exeio(direct, api_key)
            if not exeio_url:
                return "error", "exe.io falhou (mantém link antigo)"
            shortened_cache[drive_id] = exeio_url

    # Troca só o href
    new_html, old_href = replace_btn_gold_href(html, exeio_url)
    if old_href is None:
        return "error", "não encontrei href para trocar"

    try:
        with open(page_path, "w", encoding="utf-8") as f:
            f.write(new_html)
    except Exception as e:
        return "error", "erro ao gravar: " + str(e)

    book["pdf"] = exeio_url
    book["exeio"] = exeio_url
    return "swapped", "ok"

# ------------------------------------------------------------
# Main
# ------------------------------------------------------------

def main():
    api_key = (os.environ.get("EXEIO_API_KEY") or "").strip()

    if not os.path.exists(BOOKS_FILE):
        print("ERRO: falta " + BOOKS_FILE)
        sys.exit(1)
    if not os.path.exists(PAGE_TEMPLATE):
        print("ERRO: falta " + PAGE_TEMPLATE)
        sys.exit(1)

    with open(BOOKS_FILE, "r", encoding="utf-8") as f:
        books = json.load(f)
    with open(PAGE_TEMPLATE, "r", encoding="utf-8") as f:
        template = f.read()
    template = preprocess_template_for_json(template)

    videos = {}
    if os.path.exists(VIDEOS_FILE):
        try:
            with open(VIDEOS_FILE, "r", encoding="utf-8") as f:
                videos = json.load(f) or {}
        except Exception:
            videos = {}

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    today = date.today().isoformat()

    # Pré-cálculo de slug e categoria
    for b in books:
        b["_slug"] = slugify(b.get("title") or "") + "-" + str(b.get("id") or "0")
        b["_category_slug"] = category_slugify(b.get("category") or "")
        b.setdefault("_excerpt_short", "")

    # Separar novos vs existentes
    new_books = []
    existing_books = []
    for i, b in enumerate(books):
        page_path = os.path.join(OUTPUT_DIR, b["_slug"] + ".html")
        if os.path.exists(page_path):
            existing_books.append((i, b, page_path))
        else:
            new_books.append((i, b))

    print("Livros no books.json: " + str(len(books)))
    print("Ja tem pagina em p/: " + str(len(existing_books)))
    print("Sem pagina (a gerar ate " + str(MAX_NEW_PER_RUN) + "): " + str(len(new_books)))
    print("EXEIO_API_KEY: " + ("definida" if api_key else "AUSENTE"))

    if not api_key:
        print("AVISO: sem EXEIO_API_KEY. Nada sera gerado nem trocado. Termino sem erro.")

    # Cache partilhada Drive ID -> exe.io
    shortened_cache = {}

    # Contadores de relatorio
    new_generated = 0
    new_short = 0
    new_limit_skipped = 0
    new_errors = []          # (id, title, motivo)
    swap_updated = 0
    swap_skipped = []        # (id, title, motivo)
    swap_errors = []         # (id, title, motivo)

    # --------------------------------------------------------
    # FASE 1 — NOVAS (máx. 50 por execução)
    # --------------------------------------------------------
    if api_key and new_books:
        print("\n--- FASE 1: gerar novas paginas ---")
        for idx, book in new_books:
            if new_generated >= MAX_NEW_PER_RUN:
                new_limit_skipped += 1
                continue
            bid = book.get("id")
            title = (book.get("title") or "").strip() or "Sem titulo"
            print("[NEW " + str(new_generated + 1) + "/" + str(MAX_NEW_PER_RUN) + "] id=" + str(bid) + " — " + title)
            ok, motivo, _ = generate_new_page(
                book, books, idx, template, videos, today, api_key, shortened_cache
            )
            if ok:
                new_generated += 1
                if motivo.startswith("texto curto"):
                    new_short += 1
                    print("   ~ " + motivo)
                else:
                    print("   ok")
            else:
                new_errors.append((str(bid), title, motivo))
                print("   x " + motivo)
            time.sleep(0.3)

    # --------------------------------------------------------
    # FASE 2 — ANTIGAS (swap Drive -> exe.io)
    # --------------------------------------------------------
    if existing_books:
        print("\n--- FASE 2: swap Drive -> exe.io nas paginas existentes ---")
        for idx, book, page_path in existing_books:
            bid = book.get("id")
            title = (book.get("title") or "").strip() or "Sem titulo"
            status, motivo = swap_existing_page(book, page_path, api_key, shortened_cache)
            if status == "swapped":
                swap_updated += 1
                print("[SWAP] id=" + str(bid) + " — " + title + " -> exe.io")
            elif status == "skipped":
                swap_skipped.append((str(bid), title, motivo))
            else:
                swap_errors.append((str(bid), title, motivo))
                print("[ERR ] id=" + str(bid) + " — " + title + " : " + motivo)
            time.sleep(0.2)

    # --------------------------------------------------------
    # Gravar books.json (sem campos internos _)
    # --------------------------------------------------------
    for b in books:
        for k in list(b.keys()):
            if k.startswith("_"):
                b.pop(k, None)

    with open(BOOKS_FILE, "w", encoding="utf-8") as f:
        json.dump(books, f, ensure_ascii=False, indent=2)

    # --------------------------------------------------------
    # Sitemap
    # --------------------------------------------------------
    urls = [
        (SITE_URL + "/", "1.0", today),
        (SITE_URL + "/ferramentas.html", "0.8", today),
    ]
    for b in books:
        if b.get("slug"):
            urls.append((SITE_URL + "/p/" + b["slug"] + ".html", "0.7", today))

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for loc, prio, lastmod in urls:
        lines.append("  <url>")
        lines.append("    <loc>" + loc + "</loc>")
        lines.append("    <lastmod>" + lastmod + "</lastmod>")
        lines.append("    <priority>" + prio + "</priority>")
        lines.append("  </url>")
    lines.append("</urlset>")
    with open(SITEMAP_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    # --------------------------------------------------------
    # Relatório final
    # --------------------------------------------------------
    print("\n===== RELATORIO ORBIS =====")
    print("Novas geradas: " + str(new_generated))
    print("  - das quais texto curto: " + str(new_short))
    print("  - saltadas por limite (" + str(MAX_NEW_PER_RUN) + "/run): " + str(new_limit_skipped))
    print("  - erros: " + str(len(new_errors)))
    print("Antigas atualizadas (Drive -> exe.io): " + str(swap_updated))
    print("Antigas saltadas: " + str(len(swap_skipped)))
    print("Antigas com erro (link mantido): " + str(len(swap_errors)))
    print("Total no books.json: " + str(len(books)))

    if new_errors:
        print("\nNovas — erros:")
        for bid, title, motivo in new_errors:
            print("  - " + bid + " (" + title + "): " + motivo)

    if swap_errors:
        print("\nAntigas — erros:")
        for bid, title, motivo in swap_errors:
            print("  - " + bid + " (" + title + "): " + motivo)

    if swap_skipped:
        print("\nAntigas — saltadas:")
        for bid, title, motivo in swap_skipped:
            print("  - " + bid + " (" + title + "): " + motivo)

    print("\nSitemap escrito em: " + SITEMAP_FILE)
    print("books.json atualizado com exeio por livro")


if __name__ == "__main__":
    main()
