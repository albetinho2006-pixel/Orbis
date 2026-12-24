/* ============================================================
   ORBIS — app.js
   Cérebro da homepage:
   - Lê books.json (formatos: lista direta ou { books: [...] })
   - Aceita nomes de campos alternativos (PT/EN)
   - Mostra últimos 12 temas na grelha
   - Pesquisa instantânea sincronizada nos dois campos (topo + hero)
   - Filtro por categoria (clique para ligar/desligar)
   - Contagem real por categoria
   - Partilha WhatsApp do link atual
   - Escapa todo o texto vindo do JSON
   - Sem bibliotecas, sem API de IA, sem chaves
   ============================================================ */
(function () {
  'use strict';

  /* ---------- Estado ---------- */
  var state = {
    books: [],
    activeCategory: null, // data-category atual, ou null
    loaded: false
  };

  /* ---------- Elementos ---------- */
  var els = {
    topicsGrid: document.getElementById('topics-grid'),
    categoriesGrid: document.getElementById('categories-grid'),
    searchInput: document.getElementById('search-input'),
    heroSearchInput: document.getElementById('hero-search-input'),
    searchSuggestions: document.getElementById('search-suggestions'),
    heroSearchSuggestions: document.getElementById('hero-search-suggestions'),
    searchClear: document.getElementById('search-clear'),
    heroSearchClear: document.getElementById('hero-search-clear'),
    whatsappShare: document.getElementById('whatsapp-share'),
    sectionTitle: document.querySelector('#temas .section__title')
  };
  var originalSectionTitle = els.sectionTitle ? els.sectionTitle.textContent : 'Últimos guias';

  /* ---------- Utilitários ---------- */
  var STOPWORDS = { e: 1, and: 1, y: 1, et: 1, und: 1, the: 1, a: 1, o: 1, de: 1, da: 1, do: 1, of: 1 };

  function normalize(s) {
    return String(s == null ? '' : s)
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .toLowerCase()
      .trim();
  }

  function slugify(s) {
    return normalize(s)
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '');
  }

  function escapeHTML(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function pick(obj, keys) {
    if (!obj || typeof obj !== 'object') return '';
    for (var i = 0; i < keys.length; i++) {
      var k = keys[i];
      if (obj[k] != null && obj[k] !== '') return obj[k];
    }
    return '';
  }

  function tokenize(s) {
    var norm = normalize(s);
    var parts = norm.split(/[^a-z0-9]+/);
    var out = [];
    for (var i = 0; i < parts.length; i++) {
      var w = parts[i];
      if (w.length >= 2 && !STOPWORDS[w]) out.push(w);
    }
    return out;
  }

  // Compara duas categorias ignorando acentos, maiúsculas e palavras
  // como "e", "de", "and", etc. Ex: "IA e tecnologia" == "ia-tecnologia"
  function catMatch(a, b) {
    var wa = tokenize(a);
    var wb = tokenize(b);
    if (!wa.length || !wb.length) return false;
    var overlap = 0;
    for (var i = 0; i < wa.length; i++) {
      if (wb.indexOf(wa[i]) !== -1) overlap++;
    }
    var needed = Math.min(2, Math.min(wa.length, wb.length));
    return overlap >= needed;
  }

  /* ---------- Leitura do books.json ---------- */
  function normalizeBook(raw) {
    if (!raw || typeof raw !== 'object') return null;
    var title = String(pick(raw, ['title', 'titulo', 'name', 'nome']) || '').trim();
    if (!title) return null;
    var category = String(pick(raw, ['category', 'categoria', 'cat']) || '').trim();
    var slug = String(pick(raw, ['slug', 'id']) || '').trim() || slugify(title);
    var url = String(pick(raw, ['url', 'link', 'href']) || '').trim();
    var excerpt = String(pick(raw, ['excerpt', 'resumo', 'description', 'descricao', 'summary']) || '').trim();
    var exeio = String(pick(raw, ['exeio', 'exe', 'download']) || '').trim();
    var pdf = String(pick(raw, ['pdf', 'pdf_url', 'drive']) || '').trim();
    return {
      title: title,
      category: category,
      slug: slug,
      url: url,
      excerpt: excerpt,
      exeio: exeio,
      pdf: pdf,
      _haystack: normalize(title + ' ' + category + ' ' + excerpt + ' ' + slug)
    };
  }

  function bookHref(book) {
    if (book.url) return book.url;
    return 'p/' + book.slug + '.html';
  }

  function fetchBooks() {
    return fetch('books.json', { cache: 'force-cache' })
      .then(function (res) {
        if (!res.ok) throw new Error('HTTP ' + res.status);
        return res.json();
      })
      .then(function (data) {
        var list = [];
        if (Array.isArray(data)) list = data;
        else if (data && Array.isArray(data.books)) list = data.books;
        else if (data && Array.isArray(data.items)) list = data.items;
        var out = [];
        for (var i = 0; i < list.length; i++) {
          var b = normalizeBook(list[i]);
          if (b) out.push(b);
        }
        return out;
      });
  }

  /* ---------- Render ---------- */
  function renderMessage(msg) {
    if (!els.topicsGrid) return;
    els.topicsGrid.classList.remove('grid--4');
    els.topicsGrid.innerHTML =
      '<div class="card tool-card"><div>' +
        '<h3 class="tool-card__name">' + escapeHTML(msg) + '</h3>' +
      '</div></div>';
  }

  function topicCardHTML(book) {
    var href = bookHref(book);
    var title = escapeHTML(book.title);
    var cat = escapeHTML(book.category || 'Guia');
    var excerpt = escapeHTML(book.excerpt || '');
    var html = '<a class="card topic-card" href="' + escapeHTML(href) + '">';
    html += '<div class="topic-card__cover" aria-hidden="true">';
    html += '<span class="topic-card__cover-text">' + title + '</span>';
    html += '</div>';
    html += '<div class="topic-card__body">';
    html += '<span class="topic-card__category">' + cat + '</span>';
    html += '<h3 class="topic-card__title">' + title + '</h3>';
    if (excerpt) html += '<p class="topic-card__excerpt">' + excerpt + '</p>';
    html += '</div>';
    html += '</a>';
    return html;
  }

  function renderTopics(list) {
    if (!els.topicsGrid) return;
    els.topicsGrid.classList.add('grid--4');
    if (!list.length) {
      renderMessage('Sem resultados.');
      return;
    }
    var html = '';
    for (var i = 0; i < list.length; i++) {
      html += topicCardHTML(list[i]);
    }
    els.topicsGrid.innerHTML = html;
  }

  function renderLatest() {
    // Assumimos books.json ordenado do mais recente para o mais antigo.
    // Mostramos os 12 primeiros.
    renderTopics(state.books.slice(0, 12));
  }

  function setSectionTitle(text) {
    if (els.sectionTitle) els.sectionTitle.textContent = text;
  }

  /* ---------- Pesquisa ---------- */
  function searchBooks(query) {
    var q = normalize(query);
    if (q.length < 2) return [];
    var tokens = q.split(/\s+/);
    var results = [];
    for (var i = 0; i < state.books.length; i++) {
      var b = state.books[i];
      var ok = true;
      for (var j = 0; j < tokens.length; j++) {
        if (tokens[j] && b._haystack.indexOf(tokens[j]) === -1) { ok = false; break; }
      }
      if (ok) results.push(b);
      if (results.length >= 8) break;
    }
    return results;
  }

  function renderSuggestionsInto(el, query) {
    if (!el) return;
    var results = searchBooks(query);
    if (!results.length) {
      el.classList.remove('is-open');
      el.innerHTML = '';
      return;
    }
    var html = '';
    for (var i = 0; i < results.length; i++) {
      var book = results[i];
      html += '<a class="suggestion" href="' + escapeHTML(bookHref(book)) + '" role="option">';
      html += '<span class="suggestion__title">' + escapeHTML(book.title) + '</span>';
      if (book.category) html += '<span class="suggestion__meta">' + escapeHTML(book.category) + '</span>';
      html += '</a>';
    }
    el.innerHTML = html;
    el.classList.add('is-open');
  }

  var searchTimer = null;

  function updateClearButtons() {
    var v1 = els.searchInput ? els.searchInput.value : '';
    var v2 = els.heroSearchInput ? els.heroSearchInput.value : '';
    if (els.searchClear) els.searchClear.classList.toggle('is-visible', v1.length > 0);
    if (els.heroSearchClear) els.heroSearchClear.classList.toggle('is-visible', v2.length > 0);
  }

  function syncSearchValues(val, exclude) {
    if (els.searchInput && els.searchInput !== exclude) els.searchInput.value = val;
    if (els.heroSearchInput && els.heroSearchInput !== exclude) els.heroSearchInput.value = val;
  }

  function onSearchInput(source) {
    var val = source.value;
    syncSearchValues(val, source);
    updateClearButtons();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(function () {
      renderSuggestionsInto(els.searchSuggestions, val);
      renderSuggestionsInto(els.heroSearchSuggestions, val);
    }, 120);
  }

  function onSearchKeydown(e, input) {
    if (e.key === 'Enter') {
      var results = searchBooks(input.value);
      if (results.length) {
        e.preventDefault();
        window.location.href = bookHref(results[0]);
      }
    } else if (e.key === 'Escape') {
      if (els.searchSuggestions) els.searchSuggestions.classList.remove('is-open');
      if (els.heroSearchSuggestions) els.heroSearchSuggestions.classList.remove('is-open');
    }
  }

  function onClearClick(inputEl) {
    if (els.searchInput) els.searchInput.value = '';
    if (els.heroSearchInput) els.heroSearchInput.value = '';
    if (els.searchSuggestions) {
      els.searchSuggestions.classList.remove('is-open');
      els.searchSuggestions.innerHTML = '';
    }
    if (els.heroSearchSuggestions) {
      els.heroSearchSuggestions.classList.remove('is-open');
      els.heroSearchSuggestions.innerHTML = '';
    }
    updateClearButtons();
    if (inputEl) inputEl.focus();
  }

  function setupSearch() {
    if (els.searchInput) {
      els.searchInput.addEventListener('input', function () { onSearchInput(els.searchInput); });
      els.searchInput.addEventListener('keydown', function (e) { onSearchKeydown(e, els.searchInput); });
    }
    if (els.heroSearchInput) {
      els.heroSearchInput.addEventListener('input', function () { onSearchInput(els.heroSearchInput); });
      els.heroSearchInput.addEventListener('keydown', function (e) { onSearchKeydown(e, els.heroSearchInput); });
    }
    if (els.searchClear) {
      els.searchClear.addEventListener('click', function () { onClearClick(els.searchInput); });
    }
    if (els.heroSearchClear) {
      els.heroSearchClear.addEventListener('click', function () { onClearClick(els.heroSearchInput); });
    }
    // Fechar sugestões quando se clica fora
    document.addEventListener('click', function (e) {
      var sIn = els.searchInput;
      var hIn = els.heroSearchInput;
      var sSug = els.searchSuggestions;
      var hSug = els.heroSearchSuggestions;
      if (sSug && sIn && !sIn.contains(e.target) && !sSug.contains(e.target)) sSug.classList.remove('is-open');
      if (hSug && hIn && !hIn.contains(e.target) && !hSug.contains(e.target)) hSug.classList.remove('is-open');
    });
  }

  /* ---------- Categorias ---------- */
  function updateCategoryCounts() {
    if (!els.categoriesGrid) return;
    var cards = els.categoriesGrid.querySelectorAll('.category-card');
    for (var i = 0; i < cards.length; i++) {
      var card = cards[i];
      var cat = card.getAttribute('data-category');
      if (!cat) continue;
      var count = 0;
      for (var j = 0; j < state.books.length; j++) {
        if (catMatch(cat, state.books[j].category)) count++;
      }
      var countEl = card.querySelector('.category-card__count');
      if (countEl && count > 0) {
        countEl.textContent = count + (count === 1 ? ' guia' : ' guias');
      }
    }
  }

  function applyCategoryFilter(cat, card) {
    var filtered = [];
    for (var i = 0; i < state.books.length; i++) {
      if (catMatch(cat, state.books[i].category)) filtered.push(state.books[i]);
    }
    var catNameEl = card ? card.querySelector('.category-card__name') : null;
    var catName = catNameEl ? catNameEl.textContent.trim() : cat;

    if (filtered.length === 0) {
      renderMessage('Ainda não há guias nesta categoria.');
      setSectionTitle(catName + ' — 0 guias');
    } else {
      renderTopics(filtered);
      setSectionTitle(catName + ' — ' + filtered.length + (filtered.length === 1 ? ' guia' : ' guias'));
    }
  }

  function onCategoryClick(card) {
    var cat = card.getAttribute('data-category');
    if (!cat) return;
    if (state.activeCategory === cat) {
      // Clicou outra vez na mesma → limpa filtro
      state.activeCategory = null;
      renderLatest();
      setSectionTitle(originalSectionTitle);
    } else {
      state.activeCategory = cat;
      applyCategoryFilter(cat, card);
    }
    var target = document.getElementById('temas');
    if (target && typeof target.scrollIntoView === 'function') {
      target.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }

  function setupCategories() {
    if (!els.categoriesGrid) return;
    els.categoriesGrid.addEventListener('click', function (e) {
      var target = e.target;
      while (target && target !== els.categoriesGrid) {
        if (target.classList && target.classList.contains('category-card')) break;
        target = target.parentNode;
      }
      if (!target || target === els.categoriesGrid) return;
      e.preventDefault();
      onCategoryClick(target);
    });
  }

  /* ---------- WhatsApp share ---------- */
  function setupShare() {
    if (!els.whatsappShare) return;
    els.whatsappShare.addEventListener('click', function (e) {
      e.preventDefault();
      var title = document.title || 'ORBIS';
      var url = window.location.href;
      var text = title + ' — ' + url;
      var wa = 'https://wa.me/?text=' + encodeURIComponent(text);
      window.open(wa, '_blank', 'noopener');
    });
  }

  /* ---------- Arranque ---------- */
  function init() {
    setupSearch();
    setupCategories();
    setupShare();

    renderMessage('A carregar guias...');

    fetchBooks()
      .then(function (books) {
        state.books = books;
        state.loaded = true;
        if (!books.length) {
          renderMessage('Ainda não há guias publicados. Volta em breve.');
          return;
        }
        if (state.activeCategory) {
          var filtered = [];
          for (var i = 0; i < books.length; i++) {
            if (catMatch(state.activeCategory, books[i].category)) filtered.push(books[i]);
          }
          renderTopics(filtered);
        } else {
          renderLatest();
        }
        updateCategoryCounts();
      })
      .catch(function (err) {
        renderMessage('Não foi possível carregar os guias agora. Tenta novamente dentro de momentos.');
        if (window.console && console.warn) console.warn('[ORBIS] books.json:', err);
      });
  }

  // O script é carregado com defer, por isso o DOM já está pronto aqui.
  init();

})();