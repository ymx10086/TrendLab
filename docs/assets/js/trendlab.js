(function () {
  'use strict';

  var DATA_URL = 'assets/data/trendlab/latest.json';
  var MOCK_URL = 'assets/data/trendlab/mock.json';
  var state = {
    report: null,
    items: [],
    filtered: [],
    dataUrl: DATA_URL
  };

  function $(id) {
    return document.getElementById(id);
  }

  function text(value, fallback) {
    if (value === null || value === undefined || value === '') return fallback || 'No data';
    return String(value);
  }

  function score(item, key) {
    var value = item && item.trendlab_score ? item.trendlab_score[key] : null;
    var number = Number(value);
    return Number.isFinite(number) ? number : 0;
  }

  function decision(item) {
    return text(item && item.trendlab_score && item.trendlab_score.decision, 'ignore');
  }

  function decisionLabel(value) {
    return {
      deep_dive: 'Deep Dive',
      quick_note: 'Quick Note',
      watchlist: 'Watchlist',
      possible_hype: 'Possible Hype',
      ignore: 'Ignore'
    }[value] || 'No data';
  }

  function escapeHtml(value) {
    return text(value).replace(/[&<>"']/g, function (ch) {
      return {
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#39;'
      }[ch];
    });
  }

  function safeUrl(value) {
    var url = text(value, '#');
    if (/^https?:\/\//i.test(url)) return url;
    return '#';
  }

  function showBanner(kind, message) {
    var el = $('stateBanner');
    el.hidden = false;
    el.className = 'tl-state ' + (kind === 'error' ? 'tl-error' : 'tl-loading');
    el.textContent = message;
  }

  function hideBanner() {
    $('stateBanner').hidden = true;
  }

  function showToast(message) {
    var toast = $('toast');
    toast.textContent = message;
    toast.hidden = false;
    window.clearTimeout(showToast.timer);
    showToast.timer = window.setTimeout(function () {
      toast.hidden = true;
    }, 1800);
  }

  function copyText(value, label) {
    var payload = text(value, '');
    if (!payload) {
      showToast('No data');
      return;
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(payload).then(function () {
        showToast(label || 'Copied');
      }).catch(function () {
        fallbackCopy(payload, label);
      });
    } else {
      fallbackCopy(payload, label);
    }
  }

  function fallbackCopy(value, label) {
    var textarea = document.createElement('textarea');
    textarea.value = value;
    textarea.setAttribute('readonly', 'readonly');
    textarea.style.position = 'fixed';
    textarea.style.opacity = '0';
    document.body.appendChild(textarea);
    textarea.select();
    try {
      document.execCommand('copy');
      showToast(label || 'Copied');
    } catch (e) {
      showToast('Copy failed');
    }
    document.body.removeChild(textarea);
  }

  function listHtml(list) {
    if (!Array.isArray(list) || list.length === 0) return '<p>No data</p>';
    return '<ul>' + list.map(function (item) {
      return '<li>' + escapeHtml(item) + '</li>';
    }).join('') + '</ul>';
  }

  function experimentText(item) {
    var plan = item.experiment_plan || {};
    return [
      'Goal: ' + text(plan.goal),
      'Baseline: ' + text(plan.baseline),
      'Variants: ' + (Array.isArray(plan.variants) && plan.variants.length ? plan.variants.join('; ') : 'No data'),
      'Metrics: ' + (Array.isArray(plan.metrics) && plan.metrics.length ? plan.metrics.join('; ') : 'No data'),
      'Difficulty: ' + text(plan.difficulty)
    ].join('\n');
  }

  function updateOverview() {
    var items = state.items;
    var counts = items.reduce(function (acc, item) {
      acc[decision(item)] = (acc[decision(item)] || 0) + 1;
      return acc;
    }, {});
    var experiments = items.filter(function (item) {
      return score(item, 'reproducibility_score') >= 5 &&
        ['low', 'medium'].indexOf(text(item.experiment_plan && item.experiment_plan.difficulty, '')) >= 0;
    }).length;

    $('metricTotal').textContent = items.length;
    $('metricDeepDive').textContent = counts.deep_dive || 0;
    $('metricQuickNote').textContent = counts.quick_note || 0;
    $('metricWatchlist').textContent = counts.watchlist || 0;
    $('metricHype').textContent = counts.possible_hype || 0;
    $('metricExperiments').textContent = experiments;
  }

  function populateSources() {
    var select = $('sourceFilter');
    var current = select.value || 'all';
    var sources = Array.from(new Set(state.items.map(function (item) {
      return text(item.source, 'unknown');
    }))).sort();
    select.innerHTML = '<option value="all">All sources</option>' + sources.map(function (source) {
      return '<option value="' + escapeHtml(source) + '">' + escapeHtml(source) + '</option>';
    }).join('');
    select.value = sources.indexOf(current) >= 0 ? current : 'all';
  }

  function cardHtml(item, index, top) {
    var d = decision(item);
    var title = escapeHtml(item.title);
    var summary = escapeHtml(item.summary);
    var source = escapeHtml(item.source);
    var overall = score(item, 'overall_score').toFixed(1);
    var creator = score(item, 'creator_value_score').toFixed(1);
    var repro = score(item, 'reproducibility_score').toFixed(1);
    var hype = score(item, 'hype_risk_score').toFixed(1);
    var cardClass = top ? 'tl-top-card' : 'tl-topic-card';
    return [
      '<article class="' + cardClass + '">',
      '<div class="tl-card-meta">',
      '<span class="tl-badge ' + d + '">' + decisionLabel(d) + '</span>',
      '<span class="tl-source">' + source + '</span>',
      '<span class="tl-score-pill">' + overall + '</span>',
      '</div>',
      '<h3 class="tl-topic-title">' + title + '</h3>',
      '<p class="tl-summary">' + summary + '</p>',
      '<div class="tl-score-row">',
      '<span class="tl-source">Creator ' + creator + '</span>',
      '<span class="tl-source">Repro ' + repro + '</span>',
      '<span class="tl-source">Hype ' + hype + '</span>',
      '</div>',
      '<div class="tl-card-actions">',
      '<button class="tl-small-button" type="button" data-action="details" data-index="' + index + '">View Details</button>',
      '<button class="tl-small-button" type="button" data-action="copy-title" data-index="' + index + '">Copy Title</button>',
      '<a class="tl-small-button" href="' + safeUrl(item.url) + '" target="_blank" rel="noopener">Open Source</a>',
      '</div>',
      '</article>'
    ].join('');
  }

  function renderTopTopics() {
    var top = state.items
      .filter(function (item) { return decision(item) === 'deep_dive'; })
      .sort(function (a, b) { return score(b, 'overall_score') - score(a, 'overall_score'); })
      .slice(0, 3);
    if (top.length === 0) {
      top = state.items.slice().sort(function (a, b) {
        return score(b, 'overall_score') - score(a, 'overall_score');
      }).slice(0, 3);
    }
    $('topTopics').innerHTML = top.length ? top.map(function (item) {
      return cardHtml(item, state.items.indexOf(item), true);
    }).join('') : '<div class="tl-empty">No data</div>';
  }

  function renderCards() {
    var container = $('topicCards');
    $('resultCount').textContent = state.filtered.length + ' shown';
    $('emptyState').hidden = state.filtered.length > 0;
    container.innerHTML = state.filtered.map(function (item) {
      return cardHtml(item, state.items.indexOf(item), false);
    }).join('');
  }

  function renderCreatorStudio() {
    var items = state.items.slice().sort(function (a, b) {
      return score(b, 'creator_value_score') - score(a, 'creator_value_score');
    }).slice(0, 10);
    $('creatorStudio').innerHTML = items.length ? items.map(function (item) {
      var topics = item.creator_topics || {};
      return [
        '<article class="tl-list-item">',
        '<h3>' + escapeHtml(topics.wechat_title || item.title) + '</h3>',
        '<p>' + escapeHtml(topics.one_sentence_hook) + '</p>',
        '<div class="tl-card-actions" style="margin-top:10px">',
        '<button class="tl-small-button" type="button" data-action="copy-title" data-index="' + state.items.indexOf(item) + '">Copy Title</button>',
        '</div>',
        '</article>'
      ].join('');
    }).join('') : '<div class="tl-empty">No data</div>';
  }

  function renderExperimentLab() {
    var items = state.items.filter(function (item) {
      return score(item, 'reproducibility_score') >= 5;
    }).sort(function (a, b) {
      return score(b, 'reproducibility_score') - score(a, 'reproducibility_score');
    }).slice(0, 8);
    $('experimentLab').innerHTML = items.length ? items.map(function (item) {
      var plan = item.experiment_plan || {};
      return [
        '<article class="tl-list-item">',
        '<h3>' + escapeHtml(item.title) + '</h3>',
        '<p>' + escapeHtml(plan.goal) + '</p>',
        '<div class="tl-card-actions" style="margin-top:10px">',
        '<button class="tl-small-button" type="button" data-action="copy-experiment" data-index="' + state.items.indexOf(item) + '">Copy Experiment Plan</button>',
        '</div>',
        '</article>'
      ].join('');
    }).join('') : '<div class="tl-empty">No data</div>';
  }

  function renderHypeRadar() {
    var items = state.items.filter(function (item) {
      return decision(item) === 'possible_hype' || score(item, 'hype_risk_score') >= 7;
    }).sort(function (a, b) {
      return score(b, 'hype_risk_score') - score(a, 'hype_risk_score');
    }).slice(0, 8);
    $('hypeRadar').innerHTML = items.length ? items.map(function (item) {
      return [
        '<article class="tl-list-item">',
        '<h3>' + escapeHtml(item.title) + '</h3>',
        '<p>Hype risk ' + score(item, 'hype_risk_score').toFixed(1) + ' · ' + escapeHtml(item.trendlab_score && item.trendlab_score.reasoning) + '</p>',
        '</article>'
      ].join('');
    }).join('') : '<div class="tl-empty">No data</div>';
  }

  function applyFilters() {
    var query = $('searchInput').value.trim().toLowerCase();
    var decisionValue = $('decisionFilter').value;
    var sourceValue = $('sourceFilter').value;
    var sortKey = $('sortSelect').value;

    state.filtered = state.items.filter(function (item) {
      if (decisionValue !== 'all' && decision(item) !== decisionValue) return false;
      if (sourceValue !== 'all' && text(item.source, 'unknown') !== sourceValue) return false;
      if (!query) return true;
      var haystack = JSON.stringify(item).toLowerCase();
      return haystack.indexOf(query) >= 0;
    }).sort(function (a, b) {
      return score(b, sortKey) - score(a, sortKey);
    });
    renderCards();
  }

  function renderAll() {
    var report = state.report || {};
    state.items = Array.isArray(report.items) ? report.items : [];
    $('reportDate').textContent = 'Report date ' + text(report.date) + ' · ' + state.items.length + ' Horizon-selected topics · TrendLab labels are display only';
    $('sourceJsonLink').href = state.dataUrl;
    updateOverview();
    populateSources();
    renderTopTopics();
    renderCreatorStudio();
    renderExperimentLab();
    renderHypeRadar();
    applyFilters();
  }

  function scoreGrid(item) {
    var keys = [
      ['topic_value_score', 'Topic value'],
      ['novelty_score', 'Novelty'],
      ['technical_depth_score', 'Technical depth'],
      ['evidence_score', 'Evidence'],
      ['reproducibility_score', 'Reproducibility'],
      ['audience_interest_score', 'Audience'],
      ['creator_value_score', 'Creator value'],
      ['hype_risk_score', 'Hype risk'],
      ['overall_score', 'Overall']
    ];
    return '<div class="tl-score-grid">' + keys.map(function (pair) {
      return '<div class="tl-score-line"><span>' + pair[1] + '</span><strong>' + score(item, pair[0]).toFixed(1) + '</strong></div>';
    }).join('') + '</div>';
  }

  function openDrawer(index) {
    var item = state.items[index];
    if (!item) return;
    var d = decision(item);
    $('drawerDecision').className = 'tl-badge ' + d;
    $('drawerDecision').textContent = decisionLabel(d);
    $('drawerTitle').textContent = text(item.title);
    var plan = item.experiment_plan || {};
    var topics = item.creator_topics || {};
    $('drawerBody').innerHTML = [
      '<section class="tl-detail-section"><h3>Summary</h3><p>' + escapeHtml(item.summary) + '</p><p><strong>Source:</strong> ' + escapeHtml(item.source) + '</p><p><strong>Reasoning:</strong> ' + escapeHtml(item.trendlab_score && item.trendlab_score.reasoning) + '</p></section>',
      '<section class="tl-detail-section"><h3>Score</h3>' + scoreGrid(item) + '</section>',
      '<section class="tl-detail-section"><h3>Angles</h3><p><strong>Content:</strong> ' + escapeHtml(item.content_angle) + '</p><p><strong>Research:</strong> ' + escapeHtml(item.research_angle) + '</p></section>',
      '<section class="tl-detail-section"><h3>Evidence Chain</h3>' + listHtml(item.evidence_chain) + '</section>',
      '<section class="tl-detail-section"><h3>Missing Evidence</h3>' + listHtml(item.missing_evidence) + '</section>',
      '<section class="tl-detail-section"><h3>Experiment Plan</h3><p><strong>Goal:</strong> ' + escapeHtml(plan.goal) + '</p><p><strong>Baseline:</strong> ' + escapeHtml(plan.baseline) + '</p><p><strong>Difficulty:</strong> ' + escapeHtml(plan.difficulty) + '</p><h3>Variants</h3>' + listHtml(plan.variants) + '<h3>Metrics</h3>' + listHtml(plan.metrics) + '<button class="tl-small-button" type="button" data-action="copy-experiment" data-index="' + index + '">Copy Experiment Plan</button></section>',
      '<section class="tl-detail-section"><h3>Creator Topics</h3><p><strong>WeChat:</strong> ' + escapeHtml(topics.wechat_title) + '</p><p><strong>Xiaohongshu:</strong> ' + escapeHtml(topics.xiaohongshu_title) + '</p><p><strong>Bilibili:</strong> ' + escapeHtml(topics.bilibili_title) + '</p><p><strong>Hook:</strong> ' + escapeHtml(topics.one_sentence_hook) + '</p><h3>Outline</h3>' + listHtml(topics.outline) + '<p><strong>Cover prompt:</strong> ' + escapeHtml(topics.cover_prompt) + '</p></section>',
      '<section class="tl-detail-section"><a class="tl-button" href="' + safeUrl(item.url) + '" target="_blank" rel="noopener">Open Source</a></section>'
    ].join('');
    $('drawerOverlay').hidden = false;
    $('detailDrawer').classList.add('open');
    $('detailDrawer').setAttribute('aria-hidden', 'false');
  }

  function closeDrawer() {
    $('drawerOverlay').hidden = true;
    $('detailDrawer').classList.remove('open');
    $('detailDrawer').setAttribute('aria-hidden', 'true');
  }

  function handleAction(event) {
    var target = event.target.closest('[data-action]');
    if (!target) return;
    var index = Number(target.getAttribute('data-index'));
    var item = state.items[index];
    var action = target.getAttribute('data-action');
    if (!item) return;
    if (action === 'details') openDrawer(index);
    if (action === 'copy-title') {
      var topics = item.creator_topics || {};
      copyText(topics.wechat_title || item.title, 'Title copied');
    }
    if (action === 'copy-experiment') copyText(experimentText(item), 'Experiment copied');
  }

  function exportJson() {
    var blob = new Blob([JSON.stringify(state.report || {}, null, 2)], { type: 'application/json' });
    var url = URL.createObjectURL(blob);
    var link = document.createElement('a');
    link.href = url;
    link.download = 'trendlab-' + text(state.report && state.report.date, 'report') + '.json';
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  }

  function fetchJson(url) {
    return fetch(url, { cache: 'no-store' }).then(function (response) {
      if (!response.ok) throw new Error('HTTP ' + response.status);
      return response.json();
    });
  }

  function loadData() {
    showBanner('loading', 'Loading TrendLab data...');
    fetchJson(DATA_URL).then(function (report) {
      state.report = report;
      state.dataUrl = DATA_URL;
      hideBanner();
      renderAll();
    }).catch(function () {
      fetchJson(MOCK_URL).then(function (report) {
        state.report = report;
        state.dataUrl = MOCK_URL;
        showBanner('loading', 'Showing mock data. Run horizon-trendlab to generate live TrendLab output.');
        renderAll();
      }).catch(function (error) {
        showBanner('error', 'Could not load TrendLab data: ' + error.message);
        state.report = { items: [] };
        renderAll();
      });
    });
  }

  document.addEventListener('DOMContentLoaded', function () {
    $('searchInput').addEventListener('input', applyFilters);
    $('decisionFilter').addEventListener('change', applyFilters);
    $('sourceFilter').addEventListener('change', applyFilters);
    $('sortSelect').addEventListener('change', applyFilters);
    $('topicCards').addEventListener('click', handleAction);
    $('topTopics').addEventListener('click', handleAction);
    $('creatorStudio').addEventListener('click', handleAction);
    $('experimentLab').addEventListener('click', handleAction);
    $('drawerBody').addEventListener('click', handleAction);
    $('closeDrawerBtn').addEventListener('click', closeDrawer);
    $('drawerOverlay').addEventListener('click', closeDrawer);
    $('exportJsonBtn').addEventListener('click', exportJson);
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') closeDrawer();
    });
    loadData();
  });
})();
