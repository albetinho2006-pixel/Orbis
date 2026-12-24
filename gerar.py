#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ORBIS — gerar.py
Gera as 200 páginas reais em p/ a partir de books.json e do modelo pagina.html.

Requisitos:
    pip install PyMuPDF requests

Uso:
    python gerar.py

Lê:
    books.json    lista de livros {id, title, category, pdf, drive, excerpt}
    pagina.html   modelo com marcadores {{...}}
    videos.json   vídeos por categoria (opcional)

Escreve:
    p/SLUG.html   uma página por livro
    books.json    atualizado com slug, url, excerpt_real (sem apagar originais)
    sitemap.xml   homepage + ferramentas + todas as p/ geradas
"""

import os
import re
import sys
import json
import time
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

TIMEOUT = 30
MAX_SECTIONS = 7
WORDS_PER_MINUTE = 200
MIN_WORDS_SHORT = 200
DOWNLOAD_RETRIES = 2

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
# Utilidades de texto
# ------------------------------------------------------------

def slugify(text):
    import unicodedata
    nfkd = unicodedata.normalize("NFKD", text or "")
    s = "".join(c for c in nfkd if not unicodedata.combining(c))
    s = s.lower()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    s = s.strip("-")
    return s or "sem-titulo"

def category_slugify(text):
    """Slug de categoria: usa slugify e remove '-e-' do meio.
    Ex: 'Saúde e bem-estar' -> 'saude-bem-estar'
    """
    s = slugify(text)
    s = re.sub(r"-e-", "-", s)
    return s

def html_escape(s):
    return html_lib.escape(str(s or ""), quote=True)

def json_escape_string(s):
    """String pronta para entrar dentro de aspas JSON (sem as aspas)."""
    return json.dumps(str(s or ""), ensure_ascii=False)[1:-1]

def first_sentence(text, max_chars=250):
    text = (text or "").strip()
    if not text:
        return ""
    m = re.match(r"^(.+?[.!?])(\s|$)", text)
    if m:
        s = m.group(1).strip()
    else:
        s = text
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
# Google Drive download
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

def download_pdf(file_id, timeout=TIMEOUT, retries=DOWNLOAD_RETRIES):
    base = "https://drive.google.com/uc?export=download&id=" + file_id
    session = requests.Session()

    for attempt in range(retries):
        try:
            r = session.get(base, stream=True, timeout=timeout, allow_redirects=True)
            if r.status_code != 200:
                time.sleep(1)
                continue

            ct = (r.headers.get("Content-Type") or "").lower()
            if "application/pdf" in ct or "application/octet-stream" in ct:
                return r.content

            if "text/html" in ct:
                # aviso de vírus / ficheiro grande
                r2 = session.get(base + "&confirm=t", stream=True, timeout=timeout)
                if r2.status_code == 200:
                    ct2 = (r2.headers.get("Content-Type") or "").lower()
                    if "pdf" in ct2 or "octet-stream" in ct2:
                        return r2.content

                m = re.search(r"confirm=([0-9A-Za-z_-]+)", r.text or "")
                if m:
                    token = m.group(1)
                    r3 = session.get(
                        "https://drive.google.com/uc?export=download&confirm="
                        + token + "&id=" + file_id,
                        stream=True, timeout=timeout,
                    )
                    if r3.status_code == 200:
                        ct3 = (r3.headers.get("Content-Type") or "").lower()
                        if "pdf" in ct3 or "octet-stream" in ct3:
                            return r3.content

                time.sleep(1)
                continue

            time.sleep(1)
            continue

        except Exception:
            time.sleep(2)
            continue

    return None

# ------------------------------------------------------------
# Extração de texto com PyMuPDF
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
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        blocks = lines
    out = []
    for b in blocks:
        b = b.strip()
        if len(b) >= 20:
            out.append(b)
    return out

# ------------------------------------------------------------
# Construção de blocos HTML e JSON
# ------------------------------------------------------------

def build_answer(text):
    a = first_two_sentences(text)
    if not a:
        a = first_sentence(text, 300)
    return a

def build_sections(paragraphs, max_sections=MAX_SECTIONS):
    if not paragraphs:
        return []
    n = min(max_sections, max(1, len(paragraphs)))
    per = max(1, len(paragraphs) // n)
    sections = []
    idx = 0
    for i in range(n):
        if i == n - 1:
            chunk = paragraphs[idx:]
        else:
            chunk = paragraphs[idx:idx + per]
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

    a2 = sec_answer(1, a1)
    a3 = sec_answer(2, a1)
    a4 = sec_answer(3, a1)
    a5 = "No fim desta página podes baixar o guia completo em PDF de 15 páginas, para ler sem internet."

    return [(q1, a1), (q2, a2), (q3, a3), (q4, a4), (q5, a5)]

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
    s = s.replace("</", "<\\/")
    return s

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
    """
    Dentro de blocos <script type="application/ld+json">, troca {{TITLE}} e
    {{DESCRIPTION}} por versões JSON-safe ({{TITLE_JSON}}, {{DESCRIPTION_JSON}}).
    Fora dos blocos, ficam como estão (para escape HTML).
    """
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
# Main
# ------------------------------------------------------------

def main():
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

    # Pré-cálculo determinístico de slug e category_slug
    for b in books:
        b["_slug"] = slugify(b.get("title") or "") + "-" + str(b.get("id") or "0")
        b["_category_slug"] = category_slugify(b.get("category") or "")
        b.setdefault("_excerpt_short", "")

    today = date.today().isoformat()

    report = {"generated": [], "failed": [], "short_text": []}

    total = len(books)
    for idx, book in enumerate(books, start=1):
        title = (book.get("title") or "").strip() or "Sem título"
        category = (book.get("category") or "").strip() or "Geral"
        category_slug = book["_category_slug"]
        slug = book["_slug"]
        bid = book.get("id")

        print("[" + str(idx) + "/" + str(total) + "] " + str(bid) + " — " + title)

        # 1. ID do Drive
        file_id = extract_drive_id(book.get("drive") or "")
        if not file_id:
            report["failed"].append(str(bid) + " (" + title + ") — sem ID do Drive")
            print("   x sem ID do Drive")
            continue

        # 2. Download
        pdf_bytes = download_pdf(file_id)
        if not pdf_bytes:
            report["failed"].append(str(bid) + " (" + title + ") — download falhou")
            print("   x download falhou")
            continue

        # 3. Texto
        pages = extract_text_pages(pdf_bytes)
        if not pages:
            report["failed"].append(str(bid) + " (" + title + ") — PDF sem texto extraível")
            print("   x PDF sem texto")
            continue

        useful_text = useful_text_from_pages(pages)
        paragraphs = split_paragraphs(useful_text)
        total_words = len(useful_text.split())

        if not paragraphs:
            report["failed"].append(
                str(bid) + " (" + title + ") — sem parágrafos utilizáveis (" + str(total_words) + " palavras)"
            )
            print("   x sem parágrafos")
            continue

        if total_words < MIN_WORDS_SHORT or len(paragraphs) < 3:
            report["short_text"].append(
                str(bid) + " (" + title + ") — " + str(total_words) + " palavras"
            )
            print("   ~ texto curto (" + str(total_words) + " palavras)")

        # 4. Blocos
        sections = build_sections(paragraphs, MAX_SECTIONS)
        answer = build_answer(useful_text)
        content_html = build_content_html(sections)
        toc_html = build_toc_html(sections)
        faqs = build_faq(title, category_slug, sections)
        faq_html = build_faq_html(faqs)
        faq_schema = build_faq_schema(faqs)
        description = build_description(answer, useful_text)
        reading_time = build_reading_time(useful_text)
        related_html = build_related_html(books, idx - 1, category_slug)
        video = pick_video(videos, category_slug)

        exc_short = (
            description[:120].rstrip(".,;:") + "…"
            if len(description) > 120
            else description
        )
        book["_excerpt_short"] = exc_short

        # 5. Mapa de substituição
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
            "PDF_EXEIO_URL": html_escape(book.get("pdf") or "#"),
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
            report["failed"].append(
                str(bid) + " (" + title + ") — marcadores restantes: " + str(sorted(set(leftovers)))
            )
            print("   x marcadores restantes: " + str(leftovers))
            continue

        # 6. Gravar
        out_path = os.path.join(OUTPUT_DIR, slug + ".html")
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(html)
        except Exception as e:
            report["failed"].append(str(bid) + " (" + title + ") — erro ao gravar: " + str(e))
            print("   x erro ao gravar: " + str(e))
            continue

        # 7. Atualizar campos do book
        book["slug"] = slug
        book["url"] = "p/" + slug + ".html"
        book["excerpt_real"] = exc_short  # preserva "excerpt" original

     ""
    if sections and sections[0]["body"]:
        a1 = first_two_sentences(sections[0]["body"][0])
    if not a1:
        a1 = "Consulta o guia completo em PDF no fim desta página."

    a2 = sec_answer(1, a1)
    a3 = sec_answer(2, a1)
    a4 = sec_answer(3, a1)
    a5 = "No fim desta página podes baixar o guia completo em PDF de 15 páginas, para ler sem internet."

    return [(q1, a1), (q2, a2), (q3, a3), (q4, a4), (q5, a5)]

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
    s = s.replace("</", "<\\/")
    return s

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
    """
    Dentro de blocos <script type="application/ld+json">, troca {{TITLE}} e
    {{DESCRIPTION}} por versões JSON-safe ({{TITLE_JSON}}, {{DESCRIPTION_JSON}}).
    Fora dos blocos, ficam como estão (para escape HTML).
    """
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
# Main
# ------------------------------------------------------------

def main():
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

    # Pré-cálculo determinístico de slug e category_slug
    for b in books:
        b["_slug"] = slugify(b.get("title") or "") + "-" + str(b.get("id") or "0")
        b["_category_slug"] = category_slugify(b.get("category") or "")
        b.setdefault("_excerpt_short", "")

    today = date.today().isoformat()

    report = {"generated": [], "failed": [], "short_text": []}

    total = len(books)
    for idx, book in enumerate(books, start=1):
        title = (book.get("title") or "").strip() or "Sem título"
        category = (book.get("category") or "").strip() or "Geral"
        category_slug = book["_category_slug"]
        slug = book["_slug"]
        bid = book.get("id")

        print("[" + str(idx) + "/" + str(total) + "] " + str(bid) + " — " + title)

        # 1. ID do Drive
        file_id = extract_drive_id(book.get("drive") or "")
        if not file_id:
            report["failed"].append(str(bid) + " (" + title + ") — sem ID do Drive")
            print("   x sem ID do Drive")
            continue

        # 2. Download
        pdf_bytes = download_pdf(file_id)
        if not pdf_bytes:
            report["failed"].append(str(bid) + " (" + title + ") — download falhou")
            print("   x download falhou")
            continue

        # 3. Texto
        pages = extract_text_pages(pdf_bytes)
        if not pages:
            report["failed"].append(str(bid) + " (" + title + ") — PDF sem texto extraível")
            print("   x PDF sem texto")
            continue

        useful_text = useful_text_from_pages(pages)
        paragraphs = split_paragraphs(useful_text)
        total_words = len(useful_text.split())

        if not paragraphs:
            report["failed"].append(
                str(bid) + " (" + title + ") — sem parágrafos utilizáveis (" + str(total_words) + " palavras)"
            )
            print("   x sem parágrafos")
            continue

        if total_words < MIN_WORDS_SHORT or len(paragraphs) < 3:
            report["short_text"].append(
                str(bid) + " (" + title + ") — " + str(total_words) + " palavras"
            )
            print("   ~ texto curto (" + str(total_words) + " palavras)")

        # 4. Blocos
        sections = build_sections(paragraphs, MAX_SECTIONS)
        answer = build_answer(useful_text)
        content_html = build_content_html(sections)
        toc_html = build_toc_html(sections)
        faqs = build_faq(title, category_slug, sections)
        faq_html = build_faq_html(faqs)
        faq_schema = build_faq_schema(faqs)
        description = build_description(answer, useful_text)
        reading_time = build_reading_time(useful_text)
        related_html = build_related_html(books, idx - 1, category_slug)
        video = pick_video(videos, category_slug)

        exc_short = (
            description[:120].rstrip(".,;:") + "…"
            if len(description) > 120
            else description
        )
        book["_excerpt_short"] = exc_short

        # 5. Mapa de substituição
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
            "PDF_EXEIO_URL": html_escape(book.get("pdf") or "#"),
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
            report["failed"].append(
                str(bid) + " (" + title + ") — marcadores restantes: " + str(sorted(set(leftovers)))
            )
            print("   x marcadores restantes: " + str(leftovers))
            continue

        # 6. Gravar
        out_path = os.path.join(OUTPUT_DIR, slug + ".html")
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(html)
        except Exception as e:
            report["failed"].append(str(bid) + " (" + title + ") — erro ao gravar: " + str(e))
            print("   x erro ao gravar: " + str(e))
            continue

        # 7. Atualizar campos do book
        book["slug"] = slug
        book["url"] = "p/" + slug + ".html"
        book["excerpt_real"] = exc_short  # preserva "excerpt" original

        report["generated"].append(str(bid) + " -> " + slug)
        print("   ok " + OUTPUT_DIR + "/" + slug + ".html")

        time.sleep(0.5)

    # 8. Gravar books.json atualizado (remover campos internos _)
    for b in books:
        for k in list(b.keys()):
            if k.startswith("_"):
                b.pop(k, None)

    with open(BOOKS_FILE, "w", encoding="utf-8") as f:
        json.dump(books, f, ensure_ascii=False, indent=2)

    # 9. Sitemap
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

    # 10. Relatório
    print("\n===== RELATORIO ORBIS =====")
    print("Geradas: " + str(len(report["generated"])))
    print("Falhadas: " + str(len(report["failed"])))
    print("Texto curto: " + str(len(report["short_text"])))
    if report["failed"]:
        print("\nFalhadas:")
        for x in report["failed"]:
            print("  - " + x)
    if report["short_text"]:
        print("\nTexto curto:")
        for x in report["short_text"]:
            print("  - " + x)
    print("\nSitemap escrito em: " + SITEMAP_FILE)
    print("books.json atualizado com slug, url, excerpt_real")


if __name__ == "__main__":
    main()
