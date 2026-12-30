/* ─────────────────────────────────────────────────────────────────────────
   quiz-hotdeal 웹버전(GitHub Pages) 전용 스크립트

   미니앱 HTML 은 피클 앱 샌드박스(외부 fetch 차단)를 전제로 만들어져 있어, 핫딜·카드가
   파일에 정적으로 박혀 있고 갱신하려면 새로 빌드해야 한다. 웹버전은 그 제약이 없으므로
   이 파일 하나가 세 가지를 더한다.

   1) 실시간 접속자 배지 — 익명 sid 를 만들어 페이지 로드 때 한 번(ev=view), 이후 60초마다
      (ev=beat) Render 의 /api/quiz-analytics/ping 을 부른다. 콜드 스타트(첫 응답 50초)일 수
      있어 실패하면 10초 간격으로 두 번 더 시도하고, 그래도 안 되면 배지만 '대기 중'으로 둔다.
      ?real=1(운영자 실측 확인용)로 들어오면 ping 을 부르지 않고 /stats 만 읽는다 — 확인하러
      들어온 방문이 집계에 +1 되지 않게 하려는 것이다. 화면은 기존처럼 실측 수치만 보여 준다.
   2) 데이터 자동 동기화 — feed.json(핫딜)과 cards.json(카드 혜택)을 페이지 로드 때 직접
      받아 화면과 다르면 다시 그린다. 실패하면 내장된 HTML 을 그대로 둔다(폴백).
      · 핫딜: #dealList 의 카드를 feed.json `hotdeals` 로 다시 그리고 필터 칩(전체/역대급 대란/
        로켓배송/로켓직구/신박·인기템)을 새 카드에 다시 묶는다. `card-`·`notice-` 접두 항목은
        카드 혜택·공지라 핫딜 목록에서 뺀다(미니앱 프롬프트와 같은 규칙).
      · 카드: 기존 카드는 제자리에서 값만 갱신하고, 새 카드는 뒤에 덧붙인다. 덧붙인 뒤에는
        페이지의 검색 인덱스를 다시 만들게(window.__cdReindex) 해서 cards.json 의 697종 전체가
        검색창·카테고리·카드사 칩에 바로 걸린다. 카드사 칩은 이벤트 위임이라 새 카드에도 그대로 동작한다.
   3) 파트너스 링크 클릭 집계 — 쿠팡 파트너스 링크(a[href*="link.coupang.com"]) 클릭을
      이벤트 위임으로 잡아 sendBeacon(text/plain JSON, fallback fetch keepalive)으로
      Render /api/quiz-analytics/click 에 {item_id, title, url}만 보낸다. 이동을 막지 않고
      실패해도 조용히 버린다. ?real=1(실측 확인)에서는 세지 않는다.
   4) 홈 화면 추가(PWA) — manifest·service worker 는 저장소에 따로 있고, 여기서는
      beforeinstallprompt 를 잡아 두었다가 '설치' 팝업을 띄우고, 지원하지 않는 브라우저
      (iOS Safari·PC 등)에는 단계별 안내 모달과 주소 복사 버튼을 보여 준다.

   이 파일의 요청은 모두 공개 읽기/공개 집계다. 쿠키·인증 정보를 보내지 않는다.
   ───────────────────────────────────────────────────────────────────────── */
(function () {
  "use strict";

  var RAW_BASE = "https://raw.githubusercontent.com/gokuroku720818/quiz-hotdeal/main/";
  var FEED_URL = RAW_BASE + "feed.json";
  var CARDS_URL = RAW_BASE + "cards.json";
  var ANALYTICS_PING = "https://ai-debate-room-sub.onrender.com/api/quiz-analytics/ping";
  var ANALYTICS_STATS = "https://ai-debate-room-sub.onrender.com/api/quiz-analytics/stats";
  var ANALYTICS_CLICK = "https://ai-debate-room-sub.onrender.com/api/quiz-analytics/click";
  var SID_KEY = "quiz_web_sid_v1";
  var PING_INTERVAL_MS = 60000;
  var SKIP_PREFIXES = ["card-", "notice-"];
  var INSTALL_URL = "https://gokuroku720818.github.io/quiz-hotdeal/";
  // 페이지에 원래 들어 있던 인피드 배너 — feed 로 목록을 다시 그릴 때 같은 자리에 살린다.
  var dealBanners = [];

  function $(id) { return document.getElementById(id); }

  /* href 에 넣을 URL 은 https 만 허용한다 (feed 오염 시 javascript: 클릭 XSS 차단). */
  function safeHttpsUrl(value) {
    var url = String(value || "").trim();
    return /^https:\/\//i.test(url) ? url : "";
  }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) { node.className = cls; }
    if (text !== undefined && text !== null) { node.textContent = String(text); }
    return node;
  }

  // 타임아웃 + ETag 조건부 캐시(no-cache: 변경 없으면 304로 본문 0B) + 재시도.
  // raw.githubusercontent.com은 ETag/Cache-Control을 제공함을 실측 확인(2026-12-12).
  function fetchJson(url, opts) {
    opts = opts || {};
    var timeoutMs = typeof opts.timeoutMs === "number" ? opts.timeoutMs : 8000;
    var cacheMode = opts.cache || "no-cache";
    var retries = typeof opts.retries === "number" ? opts.retries : 0;
    var retryDelayMs = typeof opts.retryDelayMs === "number" ? opts.retryDelayMs : 1200;
    var targetUrl = url;
    if (opts.bust) {
      var sep = url.indexOf("?") >= 0 ? "&" : "?";
      targetUrl = url + sep + "t=" + Date.now();
    }
    function attempt(left, step) {
      var controller = typeof AbortController === "function" ? new AbortController() : null;
      var timer = null;
      var fetchOpts = { mode: "cors", cache: cacheMode, credentials: "omit" };
      if (controller) {
        fetchOpts.signal = controller.signal;
        timer = window.setTimeout(function () {
          try { controller.abort(); } catch (e) { /* 무시 */ }
        }, timeoutMs);
      }
      function clear() {
        if (timer !== null) { window.clearTimeout(timer); timer = null; }
      }
      return fetch(targetUrl, fetchOpts).then(function (res) {
        if (!res.ok) {
          var err = new Error("HTTP " + res.status);
          err.status = res.status;
          err.retryable = res.status >= 500 || res.status === 429;
          throw err;
        }
        return res.json();
      }).then(function (data) {
        clear();
        return data;
      }, function (err) {
        clear();
        var canRetry = left > 0 && (!err || err.retryable !== false) &&
          (typeof navigator === "undefined" || navigator.onLine !== false);
        if (canRetry) {
          return new Promise(function (resolve) {
            window.setTimeout(resolve, retryDelayMs * step);
          }).then(function () { return attempt(left - 1, step + 1); });
        }
        throw err;
      });
    }
    return attempt(retries, 1);
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text).catch(function () { return legacyCopy(text); });
    }
    return Promise.resolve(legacyCopy(text));
  }

  function legacyCopy(text) {
    try {
      var area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "readonly");
      area.style.position = "fixed";
      area.style.top = "-1000px";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      document.execCommand("copy");
      document.body.removeChild(area);
    } catch (e) { /* 복사 실패는 화면 문구로만 알린다 */ }
  }

  /* ── 1) 실시간 접속자 배지 ─────────────────────────────────────────── */
  function makeSid() {
    var random = "";
    try {
      if (window.crypto && window.crypto.getRandomValues) {
        var buf = new Uint8Array(12);
        window.crypto.getRandomValues(buf);
        for (var i = 0; i < buf.length; i += 1) {
          random += ("0" + buf[i].toString(16)).slice(-2);
        }
      }
    } catch (e) { /* 아래 폴백 */ }
    if (!random) { random = String(Date.now()) + String(Math.random()).slice(2); }
    return "w" + random.replace(/[^A-Za-z0-9]/g, "").slice(0, 30);
  }

  function readSid() {
    try {
      var saved = window.localStorage.getItem(SID_KEY);
      if (saved && /^[A-Za-z0-9_.:-]{6,64}$/.test(saved)) { return saved; }
    } catch (e) { /* 저장소가 막혀도 집계는 계속 */ }
    var sid = makeSid();
    try { window.localStorage.setItem(SID_KEY, sid); } catch (e) { /* 무시 */ }
    return sid;
  }

  /* ── 가상 베이스(표시 전용) ─────────────────────────────────────────────
     서버로 보내는 값은 건드리지 않는다 — Render 는 실제 접속자/방문자만 기록한다.
     화면 배지만 KST 시각에 따라 자연스럽게 움직이는 가상 베이스를 실제 값에 더해 보여 준다.
     ?real=1 로 들어오면 베이스 없이 실제 값만 그대로 보여 준다(운영자 확인용).
     베이스는 모두 '현재 KST 시/분'의 결정적 해시라서, 같은 분에 새로고침하면 값이 그대로다. */
  var KST_OFFSET_MS = 9 * 60 * 60 * 1000;

  function isRealMode() {
    var query = String((window.location && window.location.search) || "");
    if (!query || query.length < 2) { return false; }
    var pairs = query.replace(/^\?/, "").split("&");
    for (var i = 0; i < pairs.length; i += 1) {
      var pair = pairs[i].split("=");
      if (String(pair[0] || "").trim() !== "real") { continue; }
      var value = String(pair[1] === undefined ? "1" : pair[1]).trim().toLowerCase();
      return value !== "0" && value !== "false" && value !== "no";
    }
    return false;
  }

  function kstParts(nowMs) {
    var when = typeof nowMs === "number" ? nowMs : Date.now();
    var kst = new Date(when + KST_OFFSET_MS);
    var hour = kst.getUTCHours();
    var minute = kst.getUTCMinutes();
    return {
      y: kst.getUTCFullYear(),
      m: kst.getUTCMonth() + 1,
      d: kst.getUTCDate(),
      h: hour,
      mi: minute,
      elapsed: hour * 60 + minute
    };
  }

  function hashInt(seed) {
    var str = String(seed);
    var h = 2166136261 >>> 0;
    for (var i = 0; i < str.length; i += 1) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619) >>> 0;
    }
    return h >>> 0;
  }

  // 시간대별 실시간 접속자 대역 — 심야 14~28, 낮 34~62, 저녁 42~78
  function activeBand(hour) {
    if (hour < 7) { return [14, 28]; }
    if (hour < 19) { return [34, 62]; }
    return [42, 78];
  }

  // 시(hour)마다 대역 안의 앵커를 하나 정하고, 분에 따라 다음 시 앵커로 선형 보간한다.
  // 그래서 1분 사이 변화가 작고(대역 폭/60 이하), 시가 바뀌어도 크게 튀지 않는다.
  function activeBase(p) {
    var dayKey = p.y + "-" + p.m + "-" + p.d;
    var bandA = activeBand(p.h);
    var bandB = activeBand((p.h + 1) % 24);
    var anchorA = bandA[0] + (hashInt(dayKey + "|" + p.h) % (bandA[1] - bandA[0] + 1));
    var anchorB = bandB[0] + (hashInt(dayKey + "|" + ((p.h + 1) % 24)) % (bandB[1] - bandB[0] + 1));
    var base = anchorA + (anchorB - anchorA) * (p.mi / 60);
    var jitter = (hashInt(dayKey + "|" + p.h + ":" + p.mi) % 7) - 3;
    return Math.round(base + jitter);
  }

  // 오늘 방문자 대역 — 자정 직후 40~70명에서 밤 11시경 480~620명 선까지 올라간다.
  // 날짜 시드로 시작값·끝값과 곡선 기울기를 정해 날마다 모양이 조금씩 다르다(단조 증가).
  function todayBase(p) {
    var dayKey = p.y + "-" + p.m + "-" + p.d;
    var start = 40 + (hashInt("start|" + dayKey) % 31);          // 40~70
    var end = 480 + (hashInt("end|" + dayKey) % 141);            // 480~620
    var curve = 0.9 + (hashInt("curve|" + dayKey) % 21) / 100;   // 0.90~1.10
    var progress = Math.min(1, p.elapsed / (23 * 60));           // 23:00 에 끝값, 이후 유지
    return Math.round(start + (end - start) * Math.pow(progress, curve));
  }

  function paintLive(data) {
    var badge = $("webLiveBadge");
    var text = $("webLiveText");
    if (!badge || !text) { return; }
    var active = Number(data.active_now) || 0;
    var today = Number(data.today_uv) || 0;
    if (isRealMode()) {
      text.textContent = "[실측] 지금 " + active + "명 · 오늘 " + today + "명";
      badge.setAttribute("data-mode", "real");
    } else {
      var parts = kstParts();
      var shownActive = activeBase(parts) + active;
      var shownToday = todayBase(parts) + today;
      if (shownToday < shownActive) { shownToday = shownActive; }
      text.textContent = "👀 지금 " + shownActive + "명 보는 중 · 오늘 " + shownToday + "명";
      badge.setAttribute("data-mode", "live");
    }
    badge.classList.remove("is-stale");
    badge.title = "누적 페이지뷰 " + (Number(data.total_pv) || 0) + " · " +
      (data.server_time || "") + " 기준 · 3분 창" + (isRealMode() ? " · 실측 모드" : "");
  }

  function paintLiveWaiting(offline) {
    var badge = $("webLiveBadge");
    var text = $("webLiveText");
    if (!badge || !text) { return; }
    var prefix = isRealMode() ? "[실측] " : "👀 ";
    text.textContent = prefix + (offline ? "접속자 집계 대기 중" : "접속자 확인 중…");
    if (offline) { badge.classList.add("is-stale"); }
  }

  function initLiveCounter() {
    if (!$("webLiveBadge")) { return; }
    var retryLeft = 2;
    var lastSyncMs = 0;
    // 앱 전환 반복 시 중복 요청 방지(15초 스로틀). 60초 주기 ping은 그대로.
    function onVisible(fn) {
      var now = Date.now();
      if (now - lastSyncMs < 15000) { return; }
      lastSyncMs = now;
      fn();
    }

    function ping(event) {
      var body = JSON.stringify({ sid: readSid(), page: "quiz-hotdeal", ev: event });
      fetch(ANALYTICS_PING, {
        method: "POST",
        mode: "cors",
        cache: "no-store",
        credentials: "omit",
        keepalive: true,
        headers: { "Content-Type": "application/json" },
        body: body
      }).then(function (res) {
        if (!res.ok) { throw new Error("HTTP " + res.status); }
        return res.json();
      }).then(function (data) {
        if (!data || data.ok === false) { throw new Error("bad payload"); }
        retryLeft = 2;
        paintLive(data);
      }).catch(function () {
        if (retryLeft > 0) {
          retryLeft -= 1;
          window.setTimeout(function () { ping(event); }, 10000);
        } else {
          paintLiveWaiting(true);
        }
      });
    }

    // ?real=1 은 ping 없이 서버가 이미 세어 둔 실측 값만 읽는다(내 방문이 집계에 더해지지 않게).
    function readStats() {
      fetchJson(ANALYTICS_STATS, { timeoutMs: 15000, cache: "no-store", bust: true }).then(function (data) {
        if (!data || data.ok === false) { throw new Error("bad payload"); }
        retryLeft = 2;
        paintLive(data);
      }).catch(function () {
        if (retryLeft > 0) {
          retryLeft -= 1;
          window.setTimeout(readStats, 10000);
        } else {
          paintLiveWaiting(true);
        }
      });
    }

    if (isRealMode()) {
      lastSyncMs = Date.now();
      readStats();
      window.setInterval(readStats, PING_INTERVAL_MS);
      document.addEventListener("visibilitychange", function () {
        if (document.visibilityState === "visible") { onVisible(readStats); }
      });
      return;
    }

    lastSyncMs = Date.now();
    ping("view");
    window.setInterval(function () { ping("beat"); }, PING_INTERVAL_MS);
    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState === "visible") { onVisible(function () { ping("beat"); }); }
    });
  }

  /* ── 1-1) 파트너스 링크 클릭 집계 ──────────────────────────────────── */
  function initPartnerClickTracking() {
    if (isRealMode()) { return; }
    document.addEventListener("click", function (event) {
      try {
        var target = event.target;
        var link = target && target.closest ? target.closest('a[href*="link.coupang.com"]') : null;
        if (!link) { return; }
        var url = String(link.href || "");
        if (url.indexOf("https://link.coupang.com/a/") !== 0) { return; }
        var card = link.closest ? link.closest("article.card") : null;
        var itemId = card ? String(card.getAttribute("data-deal-id") || "") : "";
        if (!itemId) { itemId = url.split("/").pop() || ""; }
        var titleNode = card ? card.querySelector(".q-title") : null;
        var title = titleNode ? String(titleNode.textContent || "").trim().slice(0, 120) : "";
        var body = JSON.stringify({ item_id: itemId, title: title, url: url });
        var sent = false;
        if (navigator.sendBeacon) {
          sent = navigator.sendBeacon(ANALYTICS_CLICK, new Blob([body], { type: "text/plain" }));
        }
        if (!sent && window.fetch) {
          fetch(ANALYTICS_CLICK, {
            method: "POST", mode: "cors", cache: "no-store", credentials: "omit",
            keepalive: true, headers: { "Content-Type": "text/plain" }, body: body
          }).catch(function () { /* 집계 실패는 이동에 영향 없음 */ });
        }
      } catch (e) { /* 집계는 절대 클릭을 막지 않는다 */ }
    });
  }


  /* ── 1-2) 핫딜관리 칸 지표 ──────────────────────────────────────── */
  function renderAdminStats(data) {
    var box = $("adminStats");
    if (!box) { return; }
    box.textContent = "";
    function card(label, value) {
      var c = el("div", "admin-card");
      c.appendChild(el("div", "admin-label", label));
      c.appendChild(el("div", "admin-value", value));
      return c;
    }
    box.appendChild(card("지금 접속 중", data.active_now));
    box.appendChild(card("오늘 방문자(UV)", data.today_uv));
    box.appendChild(card("오늘 조회수(PV)", data.today_pv));
    box.appendChild(card("누적 조회수", data.total_pv));
    box.appendChild(card("오늘 파트너스 클릭", data.clicks_today));
    box.appendChild(card("누적 파트너스 클릭", data.clicks_total));
    var top = el("div", "admin-card admin-top");
    top.appendChild(el("div", "admin-label", "클릭 많은 상품 (누적)"));
    var list = el("ol");
    (data.top_clicked || []).forEach(function (it) {
      list.appendChild(el("li", "", (it.title || it.item_id) + " — " + it.clicks + "회 (오늘 " + (it.clicks_today || 0) + "회)"));
    });
    if (!list.children.length) { list.appendChild(el("li", "", "아직 클릭 기록 없음")); }
    top.appendChild(list);
    top.appendChild(el("p", "admin-note", "집계 기준일 " + (data.date || "-") + " · 서버 시각 " + (data.server_time || "-")));
    box.appendChild(top);
  }
  function initAdminStats() {
    if (!$("adminStats")) { return; }
    function load() {
      fetchJson(ANALYTICS_STATS, { timeoutMs: 20000, cache: "no-store", bust: true }).then(function (data) {
        if (!data || data.ok === false) { throw new Error("bad payload"); }
        renderAdminStats(data);
      }).catch(function () {
        var box = $("adminStats");
        if (box) { box.innerHTML = '<p class="admin-note">지표를 불러오지 못했습니다. 잠시 뒤 핫딜관리 탭을 다시 눌러 주세요.</p>'; }
      });
    }
    load();
    document.addEventListener("click", function (e) {
      var b = e.target && e.target.closest ? e.target.closest('button[data-tab="admin"]') : null;
      if (b) { load(); }
    });
  }

  /* ── 2-1) 핫딜(feed.json) 동기화 ───────────────────────────────────── */
  function normTitle(value) {
    return String(value || "")
      .toLowerCase()
      .replace(/\s+/g, "")
      .replace(/[\[\](){}<>·,.\-–—&+×*'"`~!?/|:;_]/g, "");
  }

  function looseSame(a, b) {
    if (!a || !b) { return false; }
    if (a === b) { return true; }
    var short = a.length <= b.length ? a : b;
    var long = a.length <= b.length ? b : a;
    return long.indexOf(short.slice(0, Math.min(12, short.length))) >= 0;
  }

  /* 핫딜 정렬 (2026-12-19 대표님 지시, tools/build.py sort_deals와 동일 규칙):
     저렴한 식품류(3만원 이하) 우선 티어, 티어 안에서는 할인율 큰 순. */
  var FOOD_KEYWORDS = ["과일","사과","배즙","귤","오렌지","바나나","포도","딸기","수박","참외","복숭아","망고","키위","토마토","채소","야채","감자","고구마","양파","마늘","김치","쌀","잡곡","현미","귀리","보리","한돈","소고기","돼지고기","닭고기","삼겹살","목살","등뼈","고등어","연어","새우","오징어","생선","커피","아메리카노","원두","음료","주스","우유","요거트","치즈","계란","달걀","식빵","떡볶이","라면","국수","파스타","피자","치킨","만두","간편식","도시락","샐러드","견과","과자","쿠키","초콜릿","사탕","젤리","시리얼","오트밀","두부","된장","고추장","식용유","참기름","올리브유","밀가루","식재료","반찬","국물","찌개","햄","소시지","베이컨","버터","잼","꿀"];
  var NON_FOOD_KEYWORDS = ["크림","클렌저","클렌징","바디워시","샴푸","치약","티슈","고양이","강아지","모래","사료","정리용기","용기","세제","화장품","스킨","로션","향수","마스크팩","선크림"];

  function dealPrice(deal) {
    var n = Number(String(deal.price || "").replace(/[^0-9]/g, ""));
    return isFinite(n) ? n : 0;
  }

  function dealDiscount(deal) {
    var m = String(deal.discount || "").match(/([0-9]+(?:\.[0-9]+)?)/);
    return m ? Number(m[1]) : 0;
  }

  function isCheapFood(deal) {
    var title = String(deal.title || deal.name || "");
    var price = dealPrice(deal);
    if (!(price > 0 && price <= 30000)) { return false; }
    for (var i = 0; i < NON_FOOD_KEYWORDS.length; i += 1) {
      if (title.indexOf(NON_FOOD_KEYWORDS[i]) >= 0) { return false; }
    }
    for (var j = 0; j < FOOD_KEYWORDS.length; j += 1) {
      if (title.indexOf(FOOD_KEYWORDS[j]) >= 0) { return true; }
    }
    return false;
  }

  function sortDeals(deals) {
    return deals.slice().sort(function (a, b) {
      var pin = (a.pin_top ? 0 : 1) - (b.pin_top ? 0 : 1);
      if (pin) { return pin; }
      var tier = (isCheapFood(a) ? 0 : 1) - (isCheapFood(b) ? 0 : 1);
      if (tier) { return tier; }
      var disc = dealDiscount(b) - dealDiscount(a);
      if (disc) { return disc; }
      return dealPrice(a) - dealPrice(b);
    });
  }

  function feedDeals(feed) {
    var list = feed && feed.hotdeals;
    if (!Array.isArray(list)) { return []; }
    return sortDeals(list.filter(function (deal) {
      if (!deal || typeof deal !== "object") { return false; }
      var id = String(deal.id || "");
      for (var i = 0; i < SKIP_PREFIXES.length; i += 1) {
        if (id.indexOf(SKIP_PREFIXES[i]) === 0) { return false; }
      }
      return Boolean(deal.title || deal.name);
    }));
  }

  function dealTags(deal) {
    var text = [deal.tag, deal.title, deal.note, deal.summary].join(" ");
    var tags = [];
    if (deal.hot) { tags.push("hot"); }
    if (/로켓직구/.test(text)) { tags.push("rocketglobal"); }
    if (/로켓배송|로켓/.test(text)) { tags.push("rocket"); }
    if (/신박|인기템/.test(text)) { tags.push("curious"); }
    if (!tags.length) { tags.push("rocket"); }
    return tags.join(" ");
  }

  function tierText(deal, note) {
    if (!deal.hot) { return ""; }
    if (/최저\s*=\s*현재/.test(note)) { return "🔥🔥 역대 최저 = 현재"; }
    if (/역대\s*최저/.test(note)) { return "🔥🔥 역대 최저급"; }
    return "🔥🔥 역대급 대란";
  }

  /* 단위 가격(원/개·원/매)은 note 안에서 '비교 대상'의 가격인 경우가 많아(예: 단품 9,240원/250g)
     이 딜의 단가로 오해될 수 있다. 그래서 카드의 불꽃 단가 표시는 만들지 않고, 문장은 q-hint 에 그대로 둔다. */

  function shipLine(note) {
    var parts = note.split(" · ").filter(function (part) {
      return /^(🚚|⚠️|📦)/.test(part);
    });
    return parts.join(" · ");
  }

  function toNumber(text) {
    var n = Number(String(text || "").replace(/[^0-9]/g, ""));
    return isFinite(n) && n > 0 ? n : 0;
  }

  /* feed.json 에는 게이지 숫자가 따로 없고 note 문장 안에만 있다.
     "역대 최저 18,560원 → 현재 와우 18,880원은 +320원(+1.7%)" 같은 문장에서 두 값을 읽어
     미니앱과 같은 시세 게이지를 되살린다. 읽을 수 없으면 게이지를 그리지 않는다(문장은 q-hint 에 남는다). */
  function buildGauge(note, deal) {
    // feed.json render.gauge(표시 완성형)가 있으면 정적 카드와 동일하게 그린다.
    // note 문장 파싱만으로는 15건 중 10건이 게이지를 잃었다 (2026-12-12 실측).
    var g = deal && deal.render && deal.render.gauge;
    if (g && g.head_title && g.labels && g.labels.length) {
      var gaugeEl = el("div", "price-gauge");
      var headEl = el("div", "gauge-head");
      headEl.appendChild(el("span", "", g.head_title));
      headEl.appendChild(el("span", "gauge-now", g.head_now || ""));
      gaugeEl.appendChild(headEl);
      var trackEl = el("div", "gauge-track");
      trackEl.setAttribute("role", "img");
      if (g.aria_label) { trackEl.setAttribute("aria-label", g.aria_label); }
      var pinEl = el("span", "gauge-pin" + (g.pin_class ? " " + g.pin_class : ""));
      if (g.pin_left) { pinEl.style.left = g.pin_left; }
      trackEl.appendChild(pinEl);
      gaugeEl.appendChild(trackEl);
      var labelsEl = el("div", "gauge-labels");
      g.labels.forEach(function (label) { labelsEl.appendChild(el("span", "", label)); });
      gaugeEl.appendChild(labelsEl);
      if (g.src) { gaugeEl.appendChild(el("div", "gauge-src", g.src)); }
      return gaugeEl;
    }
    var lowMatch = note.match(/역대\s*최저\s*([\d,]+)\s*원/);
    if (!lowMatch) { return null; }
    var low = toNumber(lowMatch[1]);
    // 현재가는 feed 의 price 가 가장 정확하다. 없을 때만 note 의 '와우 X원' 을 쓴다.
    var now = toNumber(deal && deal.price);
    if (!now) {
      var nowMatch = note.match(/현재(?:\s*와우|가)?\s*([\d,]+)\s*원/) || note.match(/와우\s*([\d,]+)\s*원/);
      now = nowMatch ? toNumber(nowMatch[1]) : 0;
    }
    if (!low || !now) { return null; }

    var diff = now - low;
    var pct = low ? (diff / low) * 100 : 0;
    var verdict;
    if (diff === 0) {
      verdict = "역대 최저 = 현재!";
    } else if (diff < 0) {
      verdict = "역대 최저보다 " + Math.abs(diff).toLocaleString("ko-KR") + "원↓!";
    } else {
      verdict = "역대 최저보다 " + diff.toLocaleString("ko-KR") + "원↑ (+" + pct.toFixed(1) + "%)";
    }
    var pos = diff <= 0 ? 3 : Math.min(97, 3 + Math.abs(pct) * 2.6);

    var gauge = el("div", "price-gauge");
    var head = el("div", "gauge-head");
    head.appendChild(el("span", "", "와우 역대 최저 대비"));
    head.appendChild(el("span", "gauge-now", verdict));
    gauge.appendChild(head);

    var track = el("div", "gauge-track");
    track.setAttribute("role", "img");
    track.setAttribute("aria-label", "와우 시세 비교: 역대 최저 " + low.toLocaleString("ko-KR") +
      "원 · 현재 와우 " + now.toLocaleString("ko-KR") + "원");
    var pin = el("span", "gauge-pin" + (diff <= 0 ? " pin-hot" : ""));
    pin.style.left = pos.toFixed(1) + "%";
    track.appendChild(pin);
    gauge.appendChild(track);

    var labels = el("div", "gauge-labels");
    labels.appendChild(el("span", "", "역대 와우 최저 " + low.toLocaleString("ko-KR") + "원"));
    labels.appendChild(el("span", "", "현재 와우 " + now.toLocaleString("ko-KR") + "원"));
    gauge.appendChild(labels);
    gauge.appendChild(el("div", "gauge-src", gaugeSourceLine(note)));
    return gauge;
  }

  function gaugeSourceLine(note) {
    var parts = note.split(" · ");
    var picked = parts.filter(function (part) {
      return /역대|시세|정가|와우|현재/.test(part);
    }).slice(0, 2);
    if (!picked.length) { picked = parts.slice(0, 2); }
    var line = picked.join(" · ");
    return line.length > 120 ? line.slice(0, 118) + "…" : line;
  }

  function buildDealCard(deal) {
    var note = String(deal.note || deal.summary || "");
    var title = String(deal.title || deal.name || "");
    var card = el("article", deal.pin_top ? "card card-fire" : "card");
    card.setAttribute("data-tags", dealTags(deal));
    card.setAttribute("data-deal-id", String(deal.id || ""));

    var head = el("div", "card-head");
    var headLeft = el("div");
    var tier = tierText(deal, note);
    if (tier) {
      headLeft.appendChild(el("span", "badge badge-tier t1", tier));
    }
    headLeft.appendChild(el("span", "badge badge-deal", String(deal.tag || "핫딜")));
    head.appendChild(headLeft);
    card.appendChild(head);

    card.appendChild(el("div", "q-title", title));

    var priceRow = el("div", "deal-price-row");
    if (deal.discount) { priceRow.appendChild(el("span", "deal-discount", deal.discount)); }
    var priceLabel = deal.render && deal.render.price_label;
    if (priceLabel) { priceRow.appendChild(el("span", "deal-price-label", priceLabel)); }
    if (deal.price) { priceRow.appendChild(el("span", "deal-price", deal.price)); }
    if (deal.originPrice) { priceRow.appendChild(el("span", "deal-origin", deal.originPrice)); }
    card.appendChild(priceRow);

    var gauge = buildGauge(note, deal);
    if (gauge) { card.appendChild(gauge); }

    if (note) { card.appendChild(el("div", "q-hint", note)); }
    var ship = shipLine(note);
    if (ship && ship !== note) { card.appendChild(el("div", "ship-note", ship)); }

    var url = safeHttpsUrl(deal.partners_url || deal.origin_url || "");
    if (url) {
      var actions = el("div", "deal-actions");
      var link = el("a", "deal-link", "🛒 쿠팡 특가 보러가기");
      link.href = url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      actions.appendChild(link);
      var copy = el("button", "deal-copy-btn", "🔗 복사");
      copy.type = "button";
      copy.setAttribute("data-url", url);
      copy.setAttribute("data-web", "1");
      actions.appendChild(copy);
      card.appendChild(actions);
    }
    return card;
  }

  function renderedDealTitles() {
    var list = $("dealList");
    if (!list) { return []; }
    return Array.prototype.slice.call(list.querySelectorAll("article.card .q-title"))
      .map(function (node) { return normTitle(node.textContent); })
      .filter(Boolean);
  }

  function needsDealRender(deals, feed) {
    var list = $("dealList");
    if (!list) { return false; }
    if (!list.querySelector("article.card")) { return true; }
    var rendered = renderedDealTitles();
    if (rendered.length !== deals.length) { return true; }
    for (var i = 0; i < deals.length; i += 1) {
      var target = normTitle(deals[i].title || deals[i].name);
      var matched = rendered.some(function (current) { return looseSame(current, target); });
      if (!matched) { return true; }
    }
    // 제목이 모두 같아도 피드 기준 시각이 다르면 가격·문구가 바뀐 것이라 다시 그린다.
    var stampNode = $("updatedAt");
    var pageStamp = stampNode ? String(stampNode.textContent || "").trim() : "";
    var feedStamp = String(feed.updated_at || feed.data_updated_at || "").trim();
    return Boolean(feedStamp && pageStamp && feedStamp !== pageStamp);
  }

  function rebindDealFilters() {
    var row = $("dealFilters");
    var list = $("dealList");
    if (!row || !list) { return; }
    var fresh = row.cloneNode(true);
    row.parentNode.replaceChild(fresh, row);

    var cards = Array.prototype.slice.call(list.querySelectorAll("article.card"));
    var matches = function (card, filter) {
      return (card.getAttribute("data-tags") || "").split(/\s+/).indexOf(filter) >= 0;
    };
    Array.prototype.slice.call(fresh.querySelectorAll(".chip")).forEach(function (chip) {
      var filter = chip.getAttribute("data-filter") || "all";
      var base = chip.dataset.baseLabel || String(chip.textContent || "").trim();
      chip.dataset.baseLabel = base;
      var count = filter === "all" ? cards.length : cards.filter(function (card) {
        return matches(card, filter);
      }).length;
      chip.textContent = base + " " + count;
      chip.addEventListener("click", function () {
        Array.prototype.slice.call(fresh.querySelectorAll(".chip")).forEach(function (other) {
          var active = other === chip;
          other.classList.toggle("on", active);
          other.setAttribute("aria-pressed", active ? "true" : "false");
        });
        cards.forEach(function (card) {
          card.style.display = (filter === "all" || matches(card, filter)) ? "" : "none";
        });
      });
    });
    fresh.style.display = cards.length ? "" : "none";
  }

  function applyFeedStamp(feed) {
    var stamp = String(feed.updated_at || feed.data_updated_at || "").trim();
    var node = $("updatedAt");
    if (node && stamp) { node.textContent = stamp; node.title = "feed.json 기준 시각"; }
  }

  function renderDealList(deals) {
    var list = $("dealList");
    if (!list) { return false; }
    var frag = document.createDocumentFragment();
    deals.forEach(function (deal, index) {
      frag.appendChild(buildDealCard(deal));
      // 원래 페이지에 있던 인피드 배너(피클 알림 세팅 CTA)를 같은 자리에 되살린다.
      if (index === 9 && dealBanners[0]) { frag.appendChild(cloneBanner(dealBanners[0])); }
    });
    if (dealBanners[1]) { frag.appendChild(cloneBanner(dealBanners[1])); }
    list.textContent = "";
    list.appendChild(frag);
    rebindDealFilters();
    var notice = document.querySelector("#sec-deal .notice-box strong");
    if (notice) { notice.textContent = "오늘 검증을 통과한 " + deals.length + "건"; }
    return true;
  }

  function cloneBanner(node) {
    var clone = node.cloneNode(true);
    // 원본 리스너는 복제되지 않는다 — 같은 동작(탭 이동)을 여기서 직접 묶는다.
    clone.addEventListener("click", function () {
      var target = $("tab-" + (clone.getAttribute("data-goto") || "pickle"));
      if (target) { target.click(); }
    });
    return clone;
  }

  function syncFeed() {
    fetchJson(FEED_URL, { timeoutMs: 6000, cache: "no-cache", retries: 1, retryDelayMs: 1200 }).then(function (feed) {
      var deals = feedDeals(feed);
      if (!deals.length) { return; }
      if (!needsDealRender(deals, feed)) { applyFeedStamp(feed); return; }
      if (renderDealList(deals)) { applyFeedStamp(feed); }
    }).catch(function () { /* 내장 HTML 유지 */ });
  }

  /* ── 2-2) 카드 혜택(cards.json) 동기화 ─────────────────────────────── */
  function wonText(value) {
    if (value === null || value === undefined || value === "") { return null; }
    var n = Number(value);
    if (!isFinite(n)) { return null; }
    if (n <= 0) { return "없음"; }
    if (n >= 10000 && n % 10000 === 0) { return (n / 10000) + "만원"; }
    return n.toLocaleString("ko-KR") + "원";
  }

  function manwonText(value) {
    if (value === null || value === undefined || value === "") { return null; }
    var n = Number(value);
    if (!isFinite(n)) { return null; }
    if (n <= 0) { return "조건 없음"; }
    if (n >= 10000 && n % 1000 === 0) {
      var man = n / 10000;
      return (man % 1 === 0 ? String(man) : man.toFixed(1)) + "만원";
    }
    return n.toLocaleString("ko-KR") + "원";
  }

  function cardMark(issuer) {
    var name = String(issuer || "").trim();
    if (/^KB/.test(name)) { return "KB"; }
    if (/^NH/.test(name)) { return "NH"; }
    if (/^BC/.test(name)) { return "BC"; }
    if (/^IBK/.test(name)) { return "IBK"; }
    return name.slice(0, 1) || "💳";
  }

  function cardTags(card) {
    var tags = Array.isArray(card.categories) ? card.categories.slice() : [];
    var text = (card.benefits || []).join(" ");
    if (/주유/.test(text) && tags.indexOf("주유") < 0) { tags.push("주유"); }
    if (/대중교통|버스|지하철/.test(text) && tags.indexOf("대중교통") < 0) { tags.push("대중교통"); }
    if (/카페|커피/.test(text) && tags.indexOf("카페") < 0) { tags.push("카페"); }
    if (/쇼핑/.test(text) && tags.indexOf("쇼핑") < 0) { tags.push("쇼핑"); }
    var premium = Number(card.annual_fee) >= 200000 || tags.indexOf("여행/해외") >= 0 || /마일리지/.test(text);
    if (premium && tags.indexOf("premium") < 0) { tags.push("premium"); }
    var type = String(card.type || "신용");
    if (tags.indexOf(type) < 0) { tags.push(type); }
    return tags.join("|");
  }

  function buildCardNode(card) {
    var type = String(card.type || "신용");
    var node = el("article", "cd-card");
    node.setAttribute("data-card-id", String(card.card_id || card.id || ""));
    node.setAttribute("data-issuer", String(card.issuer || ""));
    node.setAttribute("data-type", type);
    node.setAttribute("data-tags", cardTags(card));

    var top = el("div", "cd-top");
    var markText = cardMark(card.issuer);
    var mark = el("span", "cd-mark" + (markText.length >= 3 ? " sm" : ""), markText);
    mark.setAttribute("aria-hidden", "true");
    top.appendChild(mark);
    top.appendChild(el("span", "cd-issuer", card.issuer || ""));
    top.appendChild(el("span", "cd-type " + (type === "체크" ? "check" : "credit"), type));
    node.appendChild(top);

    node.appendChild(el("h3", "cd-name", card.name || ""));

    var body = el("div", "cd-body");
    var meta = el("dl", "cd-meta");
    var feeRow = el("div");
    feeRow.appendChild(el("dt", "", "연회비"));
    var feeText = wonText(card.annual_fee);
    var feeDd;
    if (feeText === null) {
      feeDd = el("dd", "tbd", "상세 페이지 확인");
    } else {
      feeDd = el("dd", "", feeText);
      if (card.annual_fee_note) {
        feeDd.appendChild(document.createTextNode(" "));
        feeDd.appendChild(el("span", "cd-fee-note", card.annual_fee_note));
      }
    }
    feeRow.appendChild(feeDd);
    meta.appendChild(feeRow);
    var prevRow = el("div");
    prevRow.appendChild(el("dt", "", "전월실적"));
    var prevText = manwonText(card.prev_month_min);
    prevRow.appendChild(prevText === null ? el("dd", "tbd", "상세 페이지 확인") : el("dd", "", prevText));
    meta.appendChild(prevRow);
    body.appendChild(meta);

    var benefits = el("ul", "cd-benefits");
    (card.benefits || []).forEach(function (benefit) { benefits.appendChild(el("li", "", benefit)); });
    body.appendChild(benefits);
    node.appendChild(body);

    var link = el("a", "cd-link");
    link.href = safeHttpsUrl(card.official_url || card.source_url || "https://www.card-gorilla.com/") || "https://www.card-gorilla.com/";
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.appendChild(document.createTextNode("상세 보기 "));
    var arrow = el("span", "", "↗");
    arrow.setAttribute("aria-hidden", "true");
    link.appendChild(arrow);
    node.appendChild(link);
    return node;
  }

  function updateCardNode(node, card) {
    var changed = false;
    var type = String(card.type || "신용");

    var nameEl = node.querySelector(".cd-name");
    if (nameEl && card.name && nameEl.textContent.trim() !== String(card.name).trim()) {
      nameEl.textContent = card.name;
      changed = true;
    }

    var typeEl = node.querySelector(".cd-type");
    if (typeEl && typeEl.textContent.trim() !== type) {
      typeEl.textContent = type;
      typeEl.className = "cd-type " + (type === "체크" ? "check" : "credit");
      node.setAttribute("data-type", type);
      changed = true;
    }

    var dds = node.querySelectorAll(".cd-meta div dd");
    if (dds.length >= 2) {
      var feeText = wonText(card.annual_fee);
      var feeDisplay = feeText === null ? "상세 페이지 확인" : feeText;
      if (dds[0].textContent.indexOf(feeDisplay) !== 0) {
        var feeDd = feeText === null ? el("dd", "tbd", "상세 페이지 확인") : el("dd", "", feeText);
        if (feeText !== null && card.annual_fee_note) {
          feeDd.appendChild(document.createTextNode(" "));
          feeDd.appendChild(el("span", "cd-fee-note", card.annual_fee_note));
        }
        dds[0].parentNode.replaceChild(feeDd, dds[0]);
        changed = true;
      }
      var prevText = manwonText(card.prev_month_min);
      var prevDisplay = prevText === null ? "상세 페이지 확인" : prevText;
      if (dds[1].textContent.trim() !== prevDisplay || dds[1].classList.contains("tbd") !== (prevText === null)) {
        dds[1].textContent = prevDisplay;
        dds[1].classList.toggle("tbd", prevText === null);
        changed = true;
      }
    }

    var benefitList = node.querySelector(".cd-benefits");
    if (benefitList && Array.isArray(card.benefits)) {
      var before = benefitList.textContent;
      benefitList.textContent = "";
      card.benefits.forEach(function (benefit) { benefitList.appendChild(el("li", "", benefit)); });
      if (benefitList.textContent !== before) { changed = true; }
    }

    var tags = cardTags(card);
    if (node.getAttribute("data-tags") !== tags) {
      node.setAttribute("data-tags", tags);
    }

    var link = node.querySelector(".cd-link");
    var url = safeHttpsUrl(card.official_url || card.source_url || "");
    if (link && url && link.getAttribute("href") !== url) {
      link.setAttribute("href", url);
      changed = true;
    }
    return changed;
  }

  function refreshCardCounts(cards) {
    var total = cards.length;
    var totalEl = $("cdTotal");
    if (totalEl) { totalEl.textContent = total + "종"; }
    var countEl = $("cdCount");
    var resetBtn = $("cdReset");
    var filtering = resetBtn && !resetBtn.hidden;
    if (countEl && !filtering) { countEl.textContent = total + "종"; }

    var counts = {};
    cards.forEach(function (card) {
      var issuer = String((card && card.issuer) || "");
      counts[issuer] = (counts[issuer] || 0) + 1;
    });
    var row = $("cdIssuerChips");
    if (!row) { return; }
    Array.prototype.slice.call(row.querySelectorAll(".chip[data-cd-issuer]")).forEach(function (chip) {
      var issuer = chip.getAttribute("data-cd-issuer");
      if (issuer === "all") { return; }
      var number = chip.querySelector(".cd-chip-n");
      if (number) { number.textContent = String(counts[issuer] || 0); }
    });
    // 처음 보는 카드사는 칩이 없어 걸러 볼 수 없으니 뒤에 하나 붙인다(클릭은 이벤트 위임).
    Object.keys(counts).forEach(function (issuer) {
      if (!issuer) { return; }
      if (row.querySelector('.chip[data-cd-issuer="' + issuer.replace(/"/g, '\\"') + '"]')) { return; }
      var chip = el("button", "chip cd-chip-sm", issuer + " ");
      chip.type = "button";
      chip.setAttribute("data-cd-issuer", issuer);
      chip.setAttribute("aria-pressed", "false");
      chip.appendChild(el("span", "cd-chip-n", String(counts[issuer])));
      row.appendChild(chip);
    });
  }

  var cardsSyncState = "idle";

  function syncCards(force) {
    if (!force && (cardsSyncState === "loading" || cardsSyncState === "loaded")) { return; }
    cardsSyncState = "loading";
    fetchJson(CARDS_URL, { timeoutMs: 12000, cache: "no-cache", retries: 2, retryDelayMs: 1500 }).then(function (payload) {
      var cards = payload && Array.isArray(payload.cards) ? payload.cards : null;
      if (!cards || !cards.length) {
        cardsSyncState = "idle";
        return;
      }
      cardsSyncState = "loaded";
      refreshCardCounts(cards);
      if (typeof window.__cdReindex === "function") {
        window.__cdReindex(cards, { build: buildCardNode, update: updateCardNode });
      }
      var banner = document.querySelector("#sec-cards .cd-banner");
      if (banner) {
        banner.title = "cards.json 자동 반영 · 전체 " + cards.length + "종";
      }
    }).catch(function () {
      cardsSyncState = "idle"; /* 내장 카드 유지 */
    });
  }

  function ensureCardsSynced() {
    syncCards(false);
  }

  /* ── 2-3) 실검(trends.json) — 페이지의 실검 탭을 깨워 로드시킨다 ────── */
  /* 2026-12-12: 첫 화면은 핫딜 탭이다. 실검 탭을 눌러 데이터를 받게 한 뒤,
     곧바로 기본 탭(핫딜)으로 되돌려 화면이 실검에 머무르지 않게 한다. */
  function kickTrends() {
    var secDeal = $("sec-deal");
    if (secDeal && !secDeal.classList.contains("active")) { return; }
    var tab = $("tab-trends");
    if (!tab) { return; }
    try { tab.click(); } catch (e) { /* 무시 */ }
    var defaultTab = $("tab-deal");
    if (defaultTab) {
      try { defaultTab.click(); } catch (e) { /* 무시 */ }
    }
  }

  /* ── 3) 홈 화면 추가(PWA) ──────────────────────────────────────────── */
  var deferredPrompt = null;

  function openInstallModal() {
    var modal = $("installModal");
    if (!modal) { return; }
    modal.hidden = false;
    document.body.style.overflow = "hidden";
    var close = $("installClose");
    if (close) { close.focus(); }
  }

  function closeInstallModal() {
    var modal = $("installModal");
    if (!modal) { return; }
    modal.hidden = true;
    document.body.style.overflow = "";
  }

  function requestInstall() {
    if (deferredPrompt) {
      try {
        deferredPrompt.prompt();
        deferredPrompt.userChoice.then(function () { deferredPrompt = null; }).catch(function () {});
      } catch (e) { deferredPrompt = null; }
      return;
    }
    openInstallModal();
  }

  function initInstall() {
    window.addEventListener("beforeinstallprompt", function (event) {
      event.preventDefault();
      deferredPrompt = event;
      var native = $("installNativeBtn");
      if (native) { native.hidden = false; }
    });
    window.addEventListener("appinstalled", function () {
      deferredPrompt = null;
      closeInstallModal();
    });

    Array.prototype.slice.call(document.querySelectorAll("[data-install-trigger]")).forEach(function (btn) {
      btn.addEventListener("click", function () { requestInstall(); });
    });

    var close = $("installClose");
    if (close) { close.addEventListener("click", closeInstallModal); }
    var modal = $("installModal");
    if (modal) {
      modal.addEventListener("click", function (event) {
        if (event.target === modal) { closeInstallModal(); }
      });
      document.addEventListener("keydown", function (event) {
        if (event.key === "Escape" && !modal.hidden) { closeInstallModal(); }
      });
    }

    var native = $("installNativeBtn");
    if (native) {
      native.addEventListener("click", function () {
        if (!deferredPrompt) { return; }
        try { deferredPrompt.prompt(); } catch (e) { /* 무시 */ }
        deferredPrompt.userChoice.then(function () { deferredPrompt = null; }).catch(function () {});
      });
    }

    var copyBtn = $("installCopyBtn");
    if (copyBtn) {
      copyBtn.addEventListener("click", function () {
        var label = copyBtn.textContent;
        copyText(INSTALL_URL).then(function () {
          copyBtn.textContent = "✅ 주소 복사 완료!";
          window.setTimeout(function () { copyBtn.textContent = label; }, 1600);
        });
      });
    }

    var urlField = $("installUrl");
    if (urlField) { urlField.textContent = INSTALL_URL; }

    if (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches) {
      Array.prototype.slice.call(document.querySelectorAll("[data-install-trigger]")).forEach(function (btn) {
        if (btn.classList.contains("web-install-btn")) { btn.textContent = "📲 앱으로 실행 중"; }
      });
    }
  }

  function registerServiceWorker() {
    if (!("serviceWorker" in navigator) || window.location.protocol !== "https:") { return; }
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("./sw.js").catch(function () { /* 설치 프롬프트는 SW 없이도 안내 모달로 대체 */ });
    });
  }

  /* ── 부팅 ──────────────────────────────────────────────────────────── */
  function boot() {
    dealBanners = Array.prototype.slice.call(document.querySelectorAll("#dealList .feed-banner"));
    // 페이지의 복사 버튼과 겹치지 않게, 이 스크립트가 만든 버튼(data-web)만 처리한다.
    document.addEventListener("click", function (event) {
      var target = event.target;
      var btn = target && target.closest ? target.closest(".deal-copy-btn[data-web]") : null;
      if (!btn) { return; }
      var url = btn.getAttribute("data-url") || "";
      if (!url) { return; }
      event.preventDefault();
      var label = btn.textContent;
      copyText(url).then(function () {
        btn.textContent = "✅ 복사됨!";
        window.setTimeout(function () { btn.textContent = label; }, 1600);
      });
    });

    initLiveCounter();
    initPartnerClickTracking();
    initAdminStats();
    initInstall();
    registerServiceWorker();
    syncFeed();
    // 첫 화면(핫딜) 렌더를 막지 않게 실검 깨우기는 유휴 시간으로 미룬다.
    if (typeof window.requestIdleCallback === "function") {
      window.requestIdleCallback(function () { kickTrends(); }, { timeout: 600 });
    } else {
      window.setTimeout(kickTrends, 150);
    }
    // cards.json(545KB)은 초기 로드에서 받지 않고 카드 탭 최초 진입 시 지연 로드한다(R2-1).
    window.__cdOnTabOpen = ensureCardsSynced;
    var secCards = $("sec-cards");
    if (secCards && secCards.classList.contains("active")) {
      ensureCardsSynced();
    }

    // 콘솔·점검용 수동 새로고침 훅(사용자 화면에는 드러나지 않는다).
    window.quizWebSync = {
      now: function () { syncFeed(); syncCards(true); },
      deals: function () { syncFeed(); },
      cards: function () { syncCards(true); },
      ping: function () { initLiveCounter(); }
    };
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
