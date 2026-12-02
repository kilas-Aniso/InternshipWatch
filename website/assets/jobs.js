// Shared job-feed helpers for index.html and opportunities.html.
// Loads ./jobs.json (written by the worker), keeps internships POSTED in the
// last 3 weeks (falling back to the date we found it when a source gives no
// posting date), newest first. Feed data is only ever rendered as text.
(function () {
  "use strict";

  var WINDOW_DAYS = 21;
  var CANADA = /\b(canada|canadian|toronto|vancouver|montr[eé]al|calgary|ottawa|waterloo|kitchener|edmonton|winnipeg|halifax|qu[eé]bec|ontario|british columbia|alberta|manitoba|saskatchewan|nova scotia|new brunswick|newfoundland|victoria|mississauga|markham|burnaby)\b/i;
  var PROVINCE = /(^|[\s,(])(ON|BC|AB|QC|MB|SK|NS|NB|NL|PE)(?![A-Za-z])/;   // case-sensitive: "Toronto, ON"
  var REMOTE = /\b(remote|anywhere)\b/i;
  var DATE_FMT = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric" });

  function normalise(j, cutoff) {
    if (!j || typeof j.title !== "string" || typeof j.company !== "string" ||
        typeof j.url !== "string" || !/^https?:\/\//i.test(j.url)) return null;
    var postedMs = Date.parse(j.posted_at);
    var posted = !isNaN(postedMs);
    var dateMs = posted ? postedMs : Date.parse(j.found_at);
    if (isNaN(dateMs) || dateMs < cutoff) return null;
    var loc = typeof j.location === "string" ? j.location : "";
    return {
      title: j.title, company: j.company, url: j.url, location: loc,
      source: typeof j.source === "string" ? j.source : "",
      dateMs: dateMs, posted: posted,
      isCanada: CANADA.test(loc) || PROVINCE.test(loc),
      isRemote: REMOTE.test(loc)
    };
  }

  /** Resolve to the jobs in the window, newest first ([] if the file is empty); reject on fetch errors. */
  function loadJobs() {
    return fetch("./jobs.json?t=" + Date.now(), { cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (data) {
        var cutoff = Date.now() - WINDOW_DAYS * 864e5;
        return (Array.isArray(data) ? data : [])
          .map(function (j) { return normalise(j, cutoff); })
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
    tr.appendChild(el("td", "c-company", job.company));
    var role = el("td", "c-role");
    role.appendChild(jobLink(job, job.title));
    tr.appendChild(role);
    tr.appendChild(el("td", "c-loc", job.location || "—"));
    tr.appendChild(dateCell(job));
    if (withApply) {
      var apply = el("td", "c-apply");
      var a = jobLink(job, "Apply →");
      a.setAttribute("aria-label", "Apply: " + job.company + ", " + job.title + " (opens in a new tab)");
      apply.appendChild(a);
      tr.appendChild(apply);
    }
    return tr;
  }

  window.InternshipWatch = { loadJobs: loadJobs, row: row, el: el, WINDOW_DAYS: WINDOW_DAYS };
})();
