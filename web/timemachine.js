/*
 * Codebase Time Machine — web UI + retrieval.
 *
 * Retrieval parity with the Python side (see CONTRACT.md, "Retrieval"):
 *   tokenize: lowercase, split on non-alphanumeric, drop tokens < 2 chars
 *             and the shared stopword list below (verbatim from CONTRACT.md).
 *   score:    BM25 (k1=1.5, b=0.75) over title+text with title terms x3,
 *             combined with TF-IDF cosine;
 *             final = 0.6 * norm(BM25) + 0.4 * cosine.
 *   norm(BM25) divides by the candidate max, so the top candidate always
 *   earns the full 0.6 BM25 component and the cosine term decides the
 *   not-covered call: THRESHOLD is 0.65 (Python ANSWER_THRESHOLD), since a
 *   threshold <= 0.6 could never trigger. Measured on the Python side:
 *   lone term in a long doc ~0.601 (not covered), single exact body match
 *   ~0.689, title/multi-term matches 0.73+.
 *   idf(t) = ln(1 + (N - df + 0.5) / (df + 0.5)) over the time/repo-filtered
 *   corpus; TF-IDF weights are tf * idf (title terms count x3 in tf).
 *   Time filter: doc date <= at, inclusive, day granularity.
 *
 * This file loads in Node for tests: DOM code is guarded, and the retrieval
 * API is exported via module.exports / window.TimeMachine.
 */
(function (global) {
  'use strict';

  var STOPWORDS = [
    'the', 'a', 'an', 'and', 'or', 'of', 'to', 'in', 'is', 'it',
    'for', 'on', 'with', 'as', 'at', 'by', 'from', 'this', 'that', 'be',
    'are', 'was', 'were', 'how', 'what', 'when', 'why', 'does', 'do', 'did'
  ];
  var STOPWORD_SET = {};
  STOPWORDS.forEach(function (w) { STOPWORD_SET[w] = true; });

  var THRESHOLD = 0.65; // mirrors Python ANSWER_THRESHOLD (see header)
  var BM25_K1 = 1.5;
  var BM25_B = 0.75;
  var TITLE_WEIGHT = 3;
  var INDEX_URL = '../data/index.json';
  var TREE_RENDER_CAP = 200;
  var PATH_LIST_CAP = 500;

  function tokenize(text) {
    if (text === null || text === undefined) return [];
    return String(text).toLowerCase().split(/[^a-z0-9]+/).filter(function (tok) {
      return tok.length >= 2 && !STOPWORD_SET[tok];
    });
  }

  function dayOf(iso) {
    if (!iso) return null;
    return String(iso).slice(0, 10);
  }

  /*
   * searchDocs(docs, query, atISO, repo, limit)
   *   docs:  index docs [{id, repo, type, date, title, text, url}, ...]
   *   atISO: only docs with date <= atISO (day granularity); null = no limit
   *   repo:  only docs from this repo; null/''/'all' = every repo
   * Returns ranked [{...doc, score, bm25, cosine, matchedTerms}] with
   * score > 0, best first. Callers apply THRESHOLD to the top score for the
   * honest "not covered at that point in time" state.
   */
  function searchDocs(docs, query, atISO, repo, limit) {
    var queryTerms = [];
    var seen = {};
    tokenize(query).forEach(function (t) {
      if (!seen[t]) { seen[t] = true; queryTerms.push(t); }
    });
    if (!queryTerms.length || !docs || !docs.length) return [];

    var atDay = dayOf(atISO);
    var corpus = docs.filter(function (doc) {
      if (repo && repo !== 'all' && doc.repo !== repo) return false;
      if (atDay) {
        var d = dayOf(doc.date);
        if (!d || d > atDay) return false;
      }
      return true;
    });
    var n = corpus.length;
    if (!n) return [];

    // Term frequencies (title x3), document lengths, document frequencies.
    var prepared = corpus.map(function (doc) {
      var tf = {};
      var dl = 0;
      tokenize(doc.title).forEach(function (t) {
        tf[t] = (tf[t] || 0) + TITLE_WEIGHT;
        dl += TITLE_WEIGHT;
      });
      tokenize(doc.text).forEach(function (t) {
        tf[t] = (tf[t] || 0) + 1;
        dl += 1;
      });
      return { doc: doc, tf: tf, dl: dl };
    });
    var df = {};
    prepared.forEach(function (p) {
      Object.keys(p.tf).forEach(function (t) { df[t] = (df[t] || 0) + 1; });
    });
    var avgdl = prepared.reduce(function (sum, p) { return sum + p.dl; }, 0) / n || 1;

    function idf(term) {
      var d = df[term] || 0;
      return Math.log(1 + (n - d + 0.5) / (d + 0.5));
    }
    var queryIdf = {};
    var queryNormSq = 0;
    queryTerms.forEach(function (t) {
      queryIdf[t] = idf(t);
      queryNormSq += queryIdf[t] * queryIdf[t];
    });
    var queryNorm = Math.sqrt(queryNormSq) || 1;

    var results = [];
    prepared.forEach(function (p) {
      var bm25 = 0;
      var dot = 0;
      var matched = [];
      queryTerms.forEach(function (t) {
        var tf = p.tf[t] || 0;
        if (!tf) return;
        matched.push(t);
        var denom = tf + BM25_K1 * (1 - BM25_B + BM25_B * (p.dl / avgdl));
        bm25 += queryIdf[t] * (tf * (BM25_K1 + 1)) / denom;
        dot += (tf * queryIdf[t]) * queryIdf[t];
      });
      if (!matched.length) return;
      var docNormSq = 0;
      Object.keys(p.tf).forEach(function (t) {
        var w = p.tf[t] * idf(t);
        docNormSq += w * w;
      });
      var cosine = dot / ((Math.sqrt(docNormSq) || 1) * queryNorm);
      var hit = {};
      Object.keys(p.doc).forEach(function (k) { hit[k] = p.doc[k]; });
      hit.bm25 = bm25;
      hit.cosine = cosine;
      hit.matchedTerms = matched;
      results.push(hit);
    });

    // norm(BM25) = bm25 / candidate max (parity with Python retrieval).
    var maxBm25 = results.reduce(function (m, h) { return Math.max(m, h.bm25); }, 0);
    results.forEach(function (hit) {
      hit.score = 0.6 * (maxBm25 ? hit.bm25 / maxBm25 : 0) + 0.4 * hit.cosine;
    });
    results = results.filter(function (hit) { return hit.score > 0; });

    results.sort(function (a, b) {
      if (b.score !== a.score) return b.score - a.score;
      var da = dayOf(a.date) || '';
      var db = dayOf(b.date) || '';
      if (da !== db) return da < db ? 1 : -1; // newer first on ties
      return String(a.id || '') < String(b.id || '') ? -1 : 1;
    });
    return results.slice(0, limit || 8);
  }

  function escapeHtml(value) {
    return String(value === null || value === undefined ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  var api = {
    STOPWORDS: STOPWORDS,
    THRESHOLD: THRESHOLD,
    tokenize: tokenize,
    searchDocs: searchDocs,
    escapeHtml: escapeHtml
  };
  global.TimeMachine = api;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }

  /* ------------------------------------------------------------------ */
  /* Browser UI (guarded so Node can load this file for parity tests).  */
  /* ------------------------------------------------------------------ */
  if (typeof document === 'undefined') return;

  var LANGUAGE_COLORS = [
    '#0f766e', '#9a3412', '#1e3a5f', '#713f12', '#4d7c0f',
    '#7c2d12', '#155e75', '#854d0e', '#3f6212', '#581c87',
    '#831843', '#164e63'
  ];
  var TYPE_LABELS = { commit: 'Commit', pr: 'Pull request', issue: 'Issue', file: 'File' };

  var state = {
    data: null,
    repoIndex: 0,
    eraIndex: 0,
    treeExpanded: false,
    lastQuestion: ''
  };

  function $(id) { return document.getElementById(id); }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function safeUrl(url) {
    if (!url) return null;
    var s = String(url);
    return /^https?:\/\//i.test(s) ? s : null;
  }

  function formatBytes(bytes) {
    var n = Number(bytes) || 0;
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    return (n / (1024 * 1024)).toFixed(2) + ' MB';
  }

  function currentRepo() {
    return state.data && state.data.repos[state.repoIndex];
  }

  function currentEra() {
    var repo = currentRepo();
    return repo && repo.eras[state.eraIndex];
  }

  function showState(which) {
    $('loading').hidden = which !== 'loading';
    $('load-error').hidden = which !== 'error';
    $('empty-state').hidden = which !== 'empty';
    $('app').hidden = which !== 'app';
  }

  function loadIndex() {
    showState('loading');
    fetch(INDEX_URL)
      .then(function (res) {
        if (!res.ok) throw new Error('HTTP ' + res.status + ' fetching ' + INDEX_URL);
        return res.json();
      })
      .then(function (data) {
        state.data = data;
        var repos = (data.repos || []).filter(function (r) {
          return r && Array.isArray(r.eras) && r.eras.length;
        });
        state.data.repos = repos;
        if (!repos.length) { showState('empty'); return; }
        if (data.generated_at) {
          var gen = $('generated-at');
          gen.textContent = 'Index generated ' + dayOf(data.generated_at) +
            ' · ' + repos.length + (repos.length === 1 ? ' repository' : ' repositories') +
            ' · ' + ((data.docs || []).length) + ' documents';
          gen.hidden = false;
        }
        renderRepoPicker();
        selectRepo(0);
        showState('app');
      })
      .catch(function (err) {
        $('load-error-detail').textContent =
          'Fetching ../data/index.json failed (' + (err && err.message ? err.message : err) + ').';
        showState('error');
      });
  }

  function renderRepoPicker() {
    var picker = $('repo-picker');
    picker.textContent = '';
    state.data.repos.forEach(function (repo, i) {
      var opt = el('option', null, repo.name + ' (' + repo.eras.length +
        (repo.eras.length === 1 ? ' era' : ' eras') + ')');
      opt.value = String(i);
      picker.appendChild(opt);
    });
    picker.value = String(state.repoIndex);
  }

  function selectRepo(index) {
    state.repoIndex = index;
    var repo = currentRepo();
    $('repo-picker').value = String(index);
    $('repo-description').textContent = repo.description || '';
    // Start at the latest era; scrubbing back is the point of the tool.
    state.eraIndex = repo.eras.length - 1;
    renderScrubber();
    renderEra();
  }

  function renderScrubber() {
    var repo = currentRepo();
    var scrubber = $('era-scrubber');
    scrubber.min = '0';
    scrubber.max = String(repo.eras.length - 1);
    scrubber.step = '1';
    scrubber.value = String(state.eraIndex);

    var ticks = $('era-ticks');
    ticks.textContent = '';
    var labels = $('era-tick-labels');
    labels.textContent = '';
    repo.eras.forEach(function (era, i) {
      var opt = document.createElement('option');
      opt.value = String(i);
      opt.label = 'Era ' + (i + 1) + ' ending ' + dayOf(era.end);
      ticks.appendChild(opt);
      labels.appendChild(el('span', null, dayOf(era.end)));
    });
  }

  function setEra(index) {
    var repo = currentRepo();
    state.eraIndex = Math.max(0, Math.min(index, repo.eras.length - 1));
    state.treeExpanded = false;
    $('era-scrubber').value = String(state.eraIndex);
    renderEra();
  }

  function fact(label, valueNode) {
    var wrap = el('div', 'fact');
    wrap.appendChild(el('dt', null, label));
    var dd = el('dd');
    if (typeof valueNode === 'string') dd.textContent = valueNode;
    else dd.appendChild(valueNode);
    wrap.appendChild(dd);
    return wrap;
  }

  function renderEra() {
    var repo = currentRepo();
    var era = currentEra();
    if (!repo || !era) return;
    var total = repo.eras.length;
    var start = dayOf(era.start);
    var end = dayOf(era.end);

    $('era-heading').textContent = repo.name + ' — era ' + (state.eraIndex + 1) + ' of ' + total;
    $('era-position').textContent = 'Era ' + (state.eraIndex + 1) + ' / ' + total + ' · as of ' + end;
    $('era-scrubber').setAttribute('aria-valuetext',
      'Era ' + (state.eraIndex + 1) + ' of ' + total + ', ending ' + end);
    $('era-prev').disabled = state.eraIndex === 0;
    $('era-next').disabled = state.eraIndex === total - 1;

    $('era-summary').textContent =
      'Era ' + (state.eraIndex + 1) + ' of ' + total + ' in ' + repo.name + ': ' +
      start + ' to ' + end + ', ' + (era.commit_count || 0) + ' commits, ' +
      (era.file_count != null ? era.file_count : (era.tree || []).length) +
      ' files at the closing commit. Questions below are answered as of ' + end + '.';

    var facts = $('era-facts');
    facts.textContent = '';
    facts.appendChild(fact('Date range', start + ' → ' + end));
    facts.appendChild(fact('Commits in era', String(era.commit_count || 0)));
    var sha = String(era.closing_sha || '');
    var shaNode;
    var repoUrl = safeUrl(repo.url);
    if (sha && repoUrl) {
      shaNode = el('a', null, sha.slice(0, 7));
      shaNode.href = repoUrl.replace(/\/$/, '') + '/commit/' + encodeURIComponent(sha);
      shaNode.title = 'Closing commit ' + sha;
    } else {
      shaNode = el('span', null, sha ? sha.slice(0, 7) : '—');
    }
    var shaFact = fact('Closing commit', shaNode);
    shaFact.querySelector('dd').className = 'mono';
    facts.appendChild(shaFact);
    facts.appendChild(fact('Files', String(
      era.file_count != null ? era.file_count : (era.tree || []).length)));

    renderLanguages(era);
    renderPathList('added', era.added || [], state.eraIndex === 0);
    renderPathList('removed', era.removed || [], state.eraIndex === 0);
    renderTree(era);
  }

  function renderLanguages(era) {
    var bar = $('languages-bar');
    var legend = $('languages-legend');
    bar.textContent = '';
    legend.textContent = '';
    var entries = Object.keys(era.languages || {}).map(function (lang) {
      return { lang: lang, bytes: Number(era.languages[lang]) || 0 };
    }).filter(function (e) { return e.bytes > 0; })
      .sort(function (a, b) { return b.bytes - a.bytes; });
    var total = entries.reduce(function (s, e) { return s + e.bytes; }, 0);
    if (!total) {
      bar.setAttribute('aria-label', 'No language data for this era');
      legend.appendChild(el('li', null, 'No language data for this era.'));
      return;
    }
    var summary = entries.map(function (e) {
      return e.lang + ' ' + (100 * e.bytes / total).toFixed(1) + '%';
    }).join(', ');
    bar.setAttribute('aria-label', 'Language byte share: ' + summary);
    entries.forEach(function (e, i) {
      var pct = 100 * e.bytes / total;
      var color = LANGUAGE_COLORS[i % LANGUAGE_COLORS.length];
      var seg = el('div', 'segment');
      seg.style.width = pct + '%';
      seg.style.background = color;
      seg.title = e.lang + ': ' + formatBytes(e.bytes) + ' (' + pct.toFixed(1) + '%)';
      bar.appendChild(seg);
      var item = el('li');
      var swatch = el('span', 'swatch');
      swatch.style.background = color;
      item.appendChild(swatch);
      item.appendChild(document.createTextNode(
        e.lang + ' — ' + formatBytes(e.bytes) + ' (' + pct.toFixed(1) + '%)'));
      legend.appendChild(item);
    });
  }

  function renderPathList(kind, paths, isFirstEra) {
    var list = $(kind + '-list');
    var summary = $(kind + '-summary');
    list.textContent = '';
    var label = kind === 'added' ? 'Added vs previous era' : 'Removed vs previous era';
    summary.textContent = label + ' (' + paths.length + ')' +
      (isFirstEra && kind === 'added' ? ' — first era, everything is new' : '');
    if (!paths.length) {
      list.appendChild(el('li', 'empty-note',
        kind === 'added' ? 'No paths added in this era.' : 'No paths removed in this era.'));
      return;
    }
    paths.slice(0, PATH_LIST_CAP).forEach(function (p) {
      list.appendChild(el('li', null, p));
    });
    if (paths.length > PATH_LIST_CAP) {
      list.appendChild(el('li', 'empty-note',
        '…and ' + (paths.length - PATH_LIST_CAP) + ' more (list capped for rendering).'));
    }
  }

  function renderTree(era) {
    var tree = (era.tree || []).slice().sort(function (a, b) {
      return String(a.path) < String(b.path) ? -1 : 1;
    });
    var list = $('file-tree');
    list.textContent = '';
    if (!tree.length) {
      list.appendChild(el('li', 'empty-note', 'No files recorded at this closing commit.'));
    }
    var shown = state.treeExpanded ? tree : tree.slice(0, TREE_RENDER_CAP);
    shown.forEach(function (entry) {
      var li = el('li');
      li.appendChild(el('span', 'path', entry.path));
      li.appendChild(el('span', 'size', formatBytes(entry.size)));
      list.appendChild(li);
    });
    var btn = $('tree-show-all');
    if (tree.length > TREE_RENDER_CAP) {
      btn.hidden = false;
      btn.textContent = state.treeExpanded
        ? 'Show first ' + TREE_RENDER_CAP + ' files'
        : 'Show all ' + tree.length + ' files';
    } else {
      btn.hidden = true;
    }
  }

  function excerptHtml(doc, matchedTerms) {
    var text = String(doc.text || doc.title || '');
    var lower = text.toLowerCase();
    var firstAt = -1;
    matchedTerms.forEach(function (t) {
      var at = lower.indexOf(t);
      if (at !== -1 && (firstAt === -1 || at < firstAt)) firstAt = at;
    });
    var start = 0;
    var end = Math.min(text.length, 320);
    if (firstAt > 120) {
      start = firstAt - 120;
      end = Math.min(text.length, firstAt + 220);
    }
    var slice = text.slice(start, end);
    // Escape first, then highlight: matched terms are alphanumeric-only
    // tokens, so they are safe to interpolate into the pattern.
    var html = escapeHtml(slice);
    if (matchedTerms.length) {
      var pattern = new RegExp('\\b(' + matchedTerms.join('|') + ')\\b', 'gi');
      html = html.replace(pattern, '<mark>$1</mark>');
    }
    return (start > 0 ? '…' : '') + html + (end < text.length ? '…' : '');
  }

  function renderAnswers(question) {
    var container = $('answers');
    container.textContent = '';
    var repo = currentRepo();
    var era = currentEra();
    var atDay = dayOf(era.end);
    var allRepos = $('ask-all-repos').checked;
    var scope = allRepos ? null : repo.name;
    var hits = searchDocs(state.data.docs || [], question, atDay, scope, 8);

    if (!hits.length || hits[0].score < THRESHOLD) {
      var box = el('div', 'not-covered');
      box.appendChild(el('h3', null, 'Not covered at that point in time'));
      box.appendChild(el('p', null,
        'Nothing in ' + (allRepos ? 'the indexed repositories' : repo.name) +
        ' on or before ' + atDay + ' answers “' + question + '”' +
        (hits.length
          ? ' (best match scored ' + hits[0].score.toFixed(3) +
            ', below the ' + THRESHOLD + ' threshold).'
          : '.') +
        ' Try scrubbing the timeline forward — the answer may only exist later —' +
        ' or rephrase with words the commits and docs themselves use.'));
      container.appendChild(box);
      return;
    }

    container.appendChild(el('p', 'answers-intro',
      hits.length + (hits.length === 1 ? ' cited result' : ' cited results') +
      ' as of ' + atDay + ' in ' + (allRepos ? 'all repositories' : repo.name) +
      ', best match first. Scores blend BM25 and TF-IDF cosine (threshold ' + THRESHOLD + ').'));

    hits.forEach(function (hit) {
      var card = el('article', 'answer-card');
      card.appendChild(el('h3', null, hit.title || '(untitled)'));
      var meta = el('div', 'answer-meta');
      var badge = el('span', 'type-badge type-' + String(hit.type || 'file'),
        TYPE_LABELS[hit.type] || String(hit.type || 'doc'));
      meta.appendChild(badge);
      meta.appendChild(el('span', null, dayOf(hit.date) || 'undated'));
      if (allRepos && hit.repo) meta.appendChild(el('span', null, hit.repo));
      meta.appendChild(el('span', 'score', 'score ' + hit.score.toFixed(3)));
      card.appendChild(meta);

      var excerpt = el('p', 'answer-excerpt');
      excerpt.innerHTML = excerptHtml(hit, hit.matchedTerms || []);
      card.appendChild(excerpt);

      var cite = el('p', 'answer-citation');
      var url = safeUrl(hit.url);
      if (url) {
        var link = el('a', null, 'Source: ' + (hit.id || url));
        link.href = url;
        cite.appendChild(link);
      } else {
        cite.textContent = 'Source: ' + (hit.id || 'index document');
      }
      card.appendChild(cite);
      container.appendChild(card);
    });
  }

  function init() {
    $('retry-load').addEventListener('click', loadIndex);
    $('repo-picker').addEventListener('change', function (ev) {
      selectRepo(Number(ev.target.value));
      if (state.lastQuestion) renderAnswers(state.lastQuestion);
    });
    $('era-scrubber').addEventListener('input', function (ev) {
      setEra(Number(ev.target.value));
    });
    // Re-answer once scrubbing settles, so answers track the era.
    $('era-scrubber').addEventListener('change', function () {
      if (state.lastQuestion) renderAnswers(state.lastQuestion);
    });
    $('era-prev').addEventListener('click', function () {
      setEra(state.eraIndex - 1);
      if (state.lastQuestion) renderAnswers(state.lastQuestion);
    });
    $('era-next').addEventListener('click', function () {
      setEra(state.eraIndex + 1);
      if (state.lastQuestion) renderAnswers(state.lastQuestion);
    });
    $('tree-show-all').addEventListener('click', function () {
      state.treeExpanded = !state.treeExpanded;
      renderTree(currentEra());
    });
    $('ask-form').addEventListener('submit', function (ev) {
      ev.preventDefault();
      var q = $('ask-input').value.trim();
      state.lastQuestion = q;
      if (q) renderAnswers(q);
    });
    $('ask-all-repos').addEventListener('change', function () {
      if (state.lastQuestion) renderAnswers(state.lastQuestion);
    });
    loadIndex();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(typeof window !== 'undefined' ? window : globalThis);
