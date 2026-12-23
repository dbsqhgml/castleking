/* 방문 · 클릭 측정 (모든 페이지 공통)
   아래 두 칸에 발급받은 ID 를 넣으면 측정이 시작된다. 비어 있으면 아무것도 보내지 않는다.
   - ga4  : 구글 애널리틱스 측정 ID  (예: 'G-XXXXXXXXXX')  → 방문자 수 + 버튼 클릭 기록
   - naver: 네이버 애널리틱스 사이트 ID (예: 's_1234abcd5678')  → 방문자 수 · 유입 검색어
   기록하는 클릭: 전화(call_click), 전화번호 창 열기(call_open), 카카오톡(kakao_click), 블로그(blog_click),
                 네이버 지도(map_click), 매물 보기(view_item), 매물의뢰 접수(request_submit),
                 계산기 사용(calc_use: /calc/ 하위 페이지에서 값을 처음 바꿀 때 1회, 어느 계산기인지만) */
window.ANALYTICS = { ga4: 'G-5EW87GWSX7', naver: '' };

(function () {
  var A = window.ANALYTICS, host = location.hostname;
  var local = host === 'localhost' || host === '127.0.0.1' || location.protocol === 'file:';
  var debug = /[?&]track=debug/.test(location.search);
  var on = !local || debug;                     // 내 컴퓨터 미리보기는 통계에 넣지 않는다
  window.__trackLog = [];

  function load(src) { var s = document.createElement('script'); s.async = true; s.src = src; document.head.appendChild(s); return s; }

  // ---- 구글 애널리틱스 4
  window.dataLayer = window.dataLayer || [];
  function gtag() { window.dataLayer.push(arguments); }
  if (on && A.ga4) {
    load('https://www.googletagmanager.com/gtag/js?id=' + encodeURIComponent(A.ga4));
    gtag('set', { page_location: location.origin + path(), page_referrer: '' });
    gtag('js', new Date());
    gtag('config', A.ga4, { send_page_view: false });
  }
  // ---- 네이버 애널리틱스
  function naverView() {
    if (!(on && A.naver) || !window.wcs) return;
    if (!window.wcs_add) window.wcs_add = {};
    window.wcs_add.wa = A.naver;
    try { window.wcs_do(); } catch (e) {}
  }
  if (on && A.naver) load('https://wcs.naver.net/wcslog.js').onload = naverView;

  function path() {
    if (/^#\/request(?:[?]|$)/.test(location.hash)) return '/request';
    var item = location.hash.match(/^#\/item\/(\d+)(?:[?]|$)/);
    if (item) return '/item/' + item[1];
    return /^\/(?:item\/\d+|index|privacy|lotte-castle-sky-l65|hanyang-sujain-graciel|hillstate-cheongnyangni-thefirst|harrington-place|sangga-office)\.html$/.test(location.pathname) ? location.pathname : '/';
  }
  function pageview() {
    window.__trackLog.push(['page_view', path()]);
    if (on && A.ga4) gtag('event', 'page_view', { page_location: location.origin + path(), page_path: path(), page_title: document.title });
    naverView();
  }
  window.track = function (name, params) {
    window.__trackLog.push([name, params || {}]);
    if (debug) console.log('[track]', name, params || {});
    if (on && A.ga4) gtag('event', name, Object.assign({}, params, { page_location: location.origin + path(), page_referrer: '' }));
  };

  // ---- 화면 이동 (메인은 주소 뒤 #/item/번호 로 화면이 바뀐다)
  var last = null;
  function route() {
    var p = path();
    if (on && A.ga4) gtag('set', { page_location: location.origin + p, page_referrer: '' });
    if (p === last) return; last = p;
    setTimeout(function () {
      pageview();
      var m = location.hash.match(/^#\/item\/(\d+)/);
      if (m) window.track('view_item', { item_id: m[1], item_name: document.title.split(' | ')[0] });
    }, 50);
  }
  window.addEventListener('hashchange', route);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', route); else route();
  var sm = location.pathname.match(/\/item\/(\d+)\.html$/);
  if (sm) window.track('view_item', { item_id: sm[1], item_name: document.title.split(' | ')[0], page_type: 'static' });

  // ---- 버튼 클릭
  function where(el) {
    var s = el.closest('section, header, footer, .quick, .callbox, main');
    return s ? (s.id || (s.className || s.tagName).toString().split(' ')[0]).toLowerCase() : '';
  }
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a'); if (!a) return;
    var h = a.getAttribute('href') || '', p = { place: where(a), page: path() };
    if (a.hasAttribute('data-call')) window.track('call_open', p);
    else if (h.indexOf('tel:') === 0) { p.number = h.slice(4); window.track('call_click', p); }
    else if (h.indexOf('open.kakao.com') > -1) window.track('kakao_click', p);
    else if (h.indexOf('pf.kakao.com') > -1) window.track('channel_add_click', p);
    else if (h.indexOf('fin.land.naver.com') > -1) window.track('naver_listing_click', p);
    else if (h.indexOf('blog.naver.com') > -1) window.track('blog_click', p);
    else if (h.indexOf('map.naver.com') > -1) window.track('map_click', p);
  }, true);

  // ---- 계산기 사용 기록: 값을 처음 바꾸면 calc_use 1회 (입력값은 보내지 않는다)
  if (/^\/calc\/.+/.test(location.pathname)) {
    var calcUsed = false;
    document.addEventListener('input', function () {
      if (calcUsed) return;
      calcUsed = true;
      if (window.track) window.track('calc_use', { calc_page: location.pathname });
    }, true);
  }
})();
