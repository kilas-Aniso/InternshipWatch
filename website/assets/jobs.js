// Shared job-feed helpers for index.html and opportunities.html.
// Loads ./jobs.json (written by the worker: open postings from the last 3
// weeks) and sorts it by posting date, newest first, falling back to the date
// we found it when a source gives no posting date. The same rules as the
// worker are applied here too (3 weeks, no US-only remote, no past terms), so
// the page is right even before a worker update reaches the feed.
// Feed data is only ever rendered as text.
(function () {
  "use strict";

  var DAY_MS = 864e5;
  var MAX_AGE_DAYS = 21;
  var US_ONLY = /\b(usa|united states|u\.s\.)|\bUS\b|\b(new york|nyc|san francisco|bay area|seattle|austin|chicago|boston|los angeles)\b/i;
  var TERM = /\b(winter|spring|summer|fall|autumn)\s*'?(20\d\d)\b/gi;
  var TERM_MONTH = { winter: 0, spring: 4, summer: 4, fall: 8, autumn: 8 };
  // SimplifyJobs title markers (🎓 grad degree, 🛂 no sponsorship, flags, 🔥).
  var MARKERS = /[\u{1F393}\u{1F6C2}\u{1F1E6}-\u{1F1FF}\u{1F525}\uFE0F]/gu;
  var CANADA = /\b(canada|canadian|toronto|vancouver|montr[eé]al|calgary|ottawa|waterloo|kitchener|edmonton|winnipeg|halifax|qu[eé]bec|ontario|british columbia|alberta|manitoba|saskatchewan|nova scotia|new brunswick|newfoundland|victoria|mississauga|markham|burnaby)\b/i;
  var PROVINCE = /(^|[\s,(])(ON|BC|AB|QC|MB|SK|NS|NB|NL|PE)(?![A-Za-z])/;   // case-sensitive: "Toronto, ON"
  var REMOTE = /\b(remote|anywhere)\b/i;
  var DATE_FMT = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric" });

  /** True if every academic term named in the title ("Winter 2026") has already started. */
  function isPastTerm(title) {
    var now = new Date(), found = false, past = true, m;
    TERM.lastIndex = 0;
    while ((m = TERM.exec(title))) {
      found = true;
      if (new Date(+m[2], TERM_MONTH[m[1].toLowerCase()], 1) > now) past = false;
    }
    return found && past;
  }

  function normalise(j) {
    if (!j || typeof j.title !== "string" || typeof j.company !== "string" ||
        typeof j.url !== "string" || !/^https?:\/\//i.test(j.url)) return null;
    var postedMs = Date.parse(j.posted_at);
    var posted = !isNaN(postedMs);
    var dateMs = posted ? postedMs : Date.parse(j.found_at);
    if (isNaN(dateMs)) return null;
    var ageDays = (Date.now() - dateMs) / DAY_MS;
    if (ageDays > MAX_AGE_DAYS) return null;
    var title = j.title.replace(MARKERS, "").replace(/\s+/g, " ").trim();
    if (!title || isPastTerm(title)) return null;
    var loc = typeof j.location === "string" ? j.location.replace(/\s+/g, " ").trim() : "";
    var isCanada = CANADA.test(loc) || PROVINCE.test(loc);
    var isRemote = REMOTE.test(loc);
    if (isRemote && !isCanada && US_ONLY.test(loc)) return null;   // US-only remote
    return {
      title: title, company: j.company.trim(), url: j.url, location: loc,
      source: typeof j.source === "string" ? j.source : "",
      dateMs: dateMs, posted: posted, ageDays: ageDays,
      isCanada: isCanada, isRemote: isRemote
    };
  }

  /** Resolve to the open jobs, newest first ([] if the file is empty); reject on fetch errors. */
  function loadJobs() {
    return fetch("./jobs.json?t=" + Date.now(), { cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (data) {
        return (Array.isArray(data) ? data : [])
          .map(normalise)
          .filter(Boolean)
          .sort(function (a, b) { return b.dateMs - a.dateMs; });
      });
  }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  }

  function jobLink(job, text) {
    var a = el("a", "", text);
    a.href = job.url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    return a;
  }

  function dateCell(job) {
    var td = el("td", "c-date");
    var time = el("time", "", DATE_FMT.format(new Date(job.dateMs)) + (job.posted ? "" : "*"));
    time.dateTime = new Date(job.dateMs).toISOString();
    if (!job.posted) {
      td.classList.add("is-found");
      time.title = "Posting date not provided by this source; this is when InternshipWatch found it";
    }
    td.appendChild(time);
    return td;
  }

  /** A table row: Company | Role (link) | Location | Date Posted [| Apply]. */
  function row(job, withApply) {
    var tr = document.createElement("tr");
    tr.setAttribute("role", "row");
    tr.appendChild(el("td", "c-company", job.company));
    var role = el("td", "c-role");
    role.appendChild(jobLink(job, job.title));
    tr.appendChild(role);
    tr.appendChild(el("td", "c-loc", job.location || "—"));
    tr.appendChild(dateCell(job));
    for (var i = 0; i < tr.children.length; i++) tr.children[i].setAttribute("role", "cell");
    if (withApply) {
      var apply = el("td", "c-apply");
      apply.setAttribute("role", "cell");
      var a = jobLink(job, "Apply →");
      a.setAttribute("aria-label", "Apply: " + job.company + ", " + job.title + " (opens in a new tab)");
      apply.appendChild(a);
      tr.appendChild(apply);
    }
    return tr;
  }

  window.InternshipWatch = { loadJobs: loadJobs, row: row, el: el, MAX_AGE_DAYS: MAX_AGE_DAYS };
})();
