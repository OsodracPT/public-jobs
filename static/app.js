/**
 * app.js — Job Aggregator frontend logic.
 *
 * Handles search, filtering, pagination, and rendering.
 * Talks to the FastAPI backend via /api/* endpoints.
 */

// ─── State ──────────────────────────────────────────────────────────────────
const state = {
    query: "",
    source: "",
    location: "",
    grade: "",
    sort: "newest",
    page: 1,
    perPage: 50,
    total: 0,
    jobs: [],
    loading: false,
};

// ─── DOM References ─────────────────────────────────────────────────────────
const searchInput = document.getElementById("search-input");
const jobsList = document.getElementById("jobs-list");
const resultsCount = document.getElementById("results-count");
const pageInfo = document.getElementById("page-info");
const pagination = document.getElementById("pagination");
const prevBtn = document.getElementById("prev-btn");
const nextBtn = document.getElementById("next-btn");
const pageNumbers = document.getElementById("page-numbers");
const emptyState = document.getElementById("empty-state");
const statsBar = document.getElementById("stats-bar");
const locationFilter = document.getElementById("location-filter");
const gradeFilter = document.getElementById("grade-filter");
const scrapeNotice = document.getElementById("scrape-notice");

// ─── API ────────────────────────────────────────────────────────────────────
async function fetchJobs() {
    state.loading = true;
    renderLoading();

    const params = new URLSearchParams();
    if (state.query) params.set("q", state.query);
    if (state.source) params.set("source", state.source);
    if (state.location) params.set("location", state.location);
    if (state.grade) params.set("grade", state.grade);
    if (state.sort) params.set("sort", state.sort);
    params.set("page", state.page);
    params.set("per_page", state.perPage);

    try {
        const resp = await fetch(`/api/jobs?${params}`);
        const data = await resp.json();
        state.jobs = data.jobs;
        state.total = data.total;
        state.page = data.page;
        renderJobs();
    } catch (err) {
        console.error("Failed to fetch jobs:", err);
        jobsList.innerHTML = `
            <div class="text-center py-12 text-muted text-sm">
                Failed to load jobs. Is the server running?
            </div>`;
    } finally {
        state.loading = false;
    }
}

async function fetchStats() {
    try {
        const resp = await fetch("/api/stats");
        const data = await resp.json();
        renderStats(data);
        renderLocationOptions(data.locations || []);
        renderGradeOptions(data.grades || []);
    } catch (err) {
        console.error("Failed to fetch stats:", err);
    }
}

async function triggerScrape() {
    scrapeNotice.classList.remove("hidden");
    const btn = document.getElementById("refresh-btn");
    btn.disabled = true;
    btn.classList.add("opacity-50");

    function resetBtn() {
        scrapeNotice.classList.add("hidden");
        btn.disabled = false;
        btn.classList.remove("opacity-50");
    }

    try {
        await fetch("/api/scrape", { method: "POST" });
        // Poll until new data arrives (check every 5s, up to 2min / 24 attempts)
        let attempts = 0;
        const poll = setInterval(async () => {
            attempts++;
            await fetchJobs();
            await fetchStats();
            if (attempts >= 24) {
                clearInterval(poll);
                resetBtn();
            }
        }, 5000);
    } catch (err) {
        console.error("Scrape trigger failed:", err);
        resetBtn();
    }
}

// ─── Rendering ──────────────────────────────────────────────────────────────
function renderJobs() {
    const totalPages = Math.ceil(state.total / state.perPage);

    // Empty state
    if (state.jobs.length === 0) {
        jobsList.innerHTML = "";
        emptyState.classList.remove("hidden");
        pagination.classList.add("hidden");
        resultsCount.textContent = "0 results";
        pageInfo.textContent = "";
        return;
    }

    emptyState.classList.add("hidden");
    resultsCount.textContent = `${state.total.toLocaleString()} result${state.total !== 1 ? "s" : ""}`;
    pageInfo.textContent = `Page ${state.page} of ${totalPages}`;

    // Render job cards
    jobsList.innerHTML = state.jobs
        .map((job, i) => renderJobCard(job, i))
        .join("");

    // Pagination
    if (totalPages > 1) {
        pagination.classList.remove("hidden");
        prevBtn.disabled = state.page <= 1;
        nextBtn.disabled = state.page >= totalPages;
        pageNumbers.textContent = `${state.page} / ${totalPages}`;
    } else {
        pagination.classList.add("hidden");
    }
}

// Per-source labels: short badge text, drawer badge text, site name for the apply button.
// Badge colours are the .badge-<source> classes in index.html.
const SOURCES = {
    nato: { short: "NATO", long: "NATO", site: "NATO Taleo" },
    unjobs: { short: "UN", long: "UN Jobs", site: "UNjobs.org" },
    eurobrussels: { short: "EB", long: "EuroBrussels", site: "EuroBrussels" },
    emsa: { short: "EMSA", long: "EMSA Lisbon", site: "EMSA" },
    interpol: { short: "IPOL", long: "INTERPOL", site: "INTERPOL Careers" },
    impactpool: { short: "IP", long: "Impactpool", site: "Impactpool" },
};
const sourceInfo = src => SOURCES[src] || { short: src, long: src, site: src };

function renderJobCard(job, index) {
    const sourceBadge = `<span class="badge-${escapeHtml(job.source)} text-[10px] font-mono font-bold px-2 py-0.5 rounded-full tracking-wider uppercase">${escapeHtml(sourceInfo(job.source).short)}</span>`;

    const scoreBadge = renderScoreBadge(job);

    const date = job.date_posted
        ? formatDate(job.date_posted)
        : "";

    const grade = job.grade
        ? `<span class="text-[10px] font-mono px-2 py-0.5 rounded-full bg-ink/5 text-ink/60">${escapeHtml(job.grade)}</span>`
        : "";

    const location = job.location
        ? `<span class="text-xs text-muted flex items-center gap-1">
               <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"/><circle cx="12" cy="10" r="3"/></svg>
               ${escapeHtml(job.location)}
           </span>`
        : "";

    const deadline = job.deadline
        ? `<span class="text-[10px] font-mono text-red-600/70">closes ${escapeHtml(job.deadline)}</span>`
        : "";

    const description = job.description
        ? `<p class="text-xs text-muted/80 mt-2 line-clamp-2 leading-relaxed">${escapeHtml(truncate(job.description, 200))}</p>`
        : "";

    return `
        <div onclick="showJobDetail(${job.id})"
             class="job-card block bg-white rounded-xl border border-ink/5 p-5 cursor-pointer group"
             style="animation-delay: ${index * 40}ms">
            <div class="flex items-start justify-between gap-3">
                <div class="flex-1 min-w-0">
                    <div class="flex items-center gap-2 mb-1.5 flex-wrap">
                        ${scoreBadge}
                        ${sourceBadge}
                        ${grade}
                        ${deadline}
                    </div>
                    <h3 class="text-sm font-semibold leading-snug text-ink group-hover:text-accent truncate">
                        ${escapeHtml(job.title)}
                    </h3>
                    <div class="flex items-center gap-3 mt-1.5 flex-wrap">
                        ${job.organization ? `<span class="text-xs font-medium text-ink/60">${escapeHtml(job.organization)}</span>` : ""}
                        ${location}
                    </div>
                    ${description}
                </div>
                <div class="text-right shrink-0 pl-3">
                    ${date ? `<span class="text-[11px] font-mono text-muted whitespace-nowrap">${date}</span>` : ""}
                    <div class="mt-2">
                        <span class="text-xs text-accent font-medium opacity-0 group-hover:opacity-100 transition-opacity">Details →</span>
                    </div>
                </div>
            </div>
        </div>
    `;
}

function renderScoreBadge(job) {
    if (job.relevance_score == null) return "";
    const s = job.relevance_score;
    const cls = `score-${Math.max(0, Math.min(10, s))}`;
    const reason = job.relevance_reason
        ? ` title="${escapeHtml(job.relevance_reason)}"`
        : "";
    return `<span class="score-badge ${cls}"${reason}>★ ${s}/10</span>`;
}

// ─── Job Detail Drawer ───────────────────────────────────────────────────────
const jobDrawer = document.getElementById("job-drawer");

async function showJobDetail(jobId) {
    // Show drawer in loading state
    document.getElementById("drawer-loading").classList.remove("hidden");
    document.getElementById("drawer-body").classList.add("hidden");
    document.getElementById("drawer-source-badge").textContent = "";
    document.getElementById("drawer-apply-btn").href = "#";
    jobDrawer.classList.add("open");
    document.body.style.overflow = "hidden";

    try {
        const resp = await fetch(`/api/jobs/${jobId}`);
        if (!resp.ok) throw new Error("Not found");
        const job = await resp.json();
        renderJobDetail(job);
    } catch (err) {
        console.error("Failed to load job detail:", err);
        document.getElementById("drawer-title").textContent = "Failed to load job details.";
        document.getElementById("drawer-meta").innerHTML = "";
        document.getElementById("drawer-details").innerHTML = "";
        document.getElementById("drawer-description").textContent = "";
    } finally {
        document.getElementById("drawer-loading").classList.add("hidden");
        document.getElementById("drawer-body").classList.remove("hidden");
    }
}

function closeJobDetail() {
    jobDrawer.classList.remove("open");
    document.body.style.overflow = "";
}

function renderJobDetail(job) {
    // Source badge
    const badge = document.getElementById("drawer-source-badge");
    badge.textContent = sourceInfo(job.source).long;
    badge.className = `badge-${job.source} text-[11px] font-mono font-bold px-2.5 py-1 rounded-full tracking-wider uppercase`;

    // Title
    document.getElementById("drawer-title").textContent = job.title || "";

    // Relevance score (if scored). Insert/replace a panel above meta row.
    const oldScore = document.getElementById("drawer-score");
    if (oldScore) oldScore.remove();
    if (job.relevance_score != null) {
        const titleEl = document.getElementById("drawer-title");
        const scoreEl = document.createElement("div");
        scoreEl.id = "drawer-score";
        scoreEl.className = "flex items-center gap-2 mb-3";
        const cls = `score-${Math.max(0, Math.min(10, job.relevance_score))}`;
        scoreEl.innerHTML =
            `<span class="score-badge ${cls}">★ ${job.relevance_score}/10 relevance</span>` +
            (job.relevance_reason
                ? `<span class="text-xs text-muted italic">${escapeHtml(job.relevance_reason)}</span>`
                : "");
        titleEl.parentNode.insertBefore(scoreEl, titleEl.nextSibling);
    }

    // Meta row: org, location, date posted
    const metaParts = [];
    if (job.organization) {
        metaParts.push(`<span class="font-medium text-ink/70">${escapeHtml(job.organization)}</span>`);
    }
    if (job.location) {
        metaParts.push(`
            <span class="flex items-center gap-1">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"/><circle cx="12" cy="10" r="3"/></svg>
                ${escapeHtml(job.location)}
            </span>`);
    }
    if (job.date_posted) {
        metaParts.push(`<span>Posted ${formatDate(job.date_posted)}</span>`);
    }
    document.getElementById("drawer-meta").innerHTML = metaParts.join(
        '<span class="text-ink/20">·</span>'
    );

    // Details grid: salary, grade, deadline
    const detailItems = [];
    if (job.salary)   detailItems.push(["Salary",   job.salary]);
    if (job.grade)    detailItems.push(["Grade",    job.grade]);
    if (job.deadline) detailItems.push(["Closes",   job.deadline]);

    const detailsEl = document.getElementById("drawer-details");
    if (detailItems.length > 0) {
        detailsEl.innerHTML =
            `<div class="grid grid-cols-2 gap-x-6 gap-y-4 bg-ink/[0.03] rounded-xl p-4">` +
            detailItems.map(([label, val]) => `
                <div>
                    <p class="text-[10px] font-mono text-muted/60 uppercase tracking-wider">${escapeHtml(label)}</p>
                    <p class="text-sm font-semibold text-ink mt-0.5">${escapeHtml(val)}</p>
                </div>`).join("") +
            `</div>`;
        detailsEl.classList.remove("hidden");
    } else {
        detailsEl.innerHTML = "";
        detailsEl.classList.add("hidden");
    }

    // Description (preserve line breaks)
    document.getElementById("drawer-description").textContent = job.description || "No description available.";

    // Apply button
    const applyBtn = document.getElementById("drawer-apply-btn");
    applyBtn.href = safeUrl(job.url);
    const sourceName = sourceInfo(job.source).site;
    applyBtn.innerHTML = `View full posting &amp; apply on ${escapeHtml(sourceName)}
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><line x1="7" y1="17" x2="17" y2="7"/><polyline points="7 7 17 7 17 17"/></svg>`;
}

// Close drawer on Escape key
document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && jobDrawer.classList.contains("open")) {
        closeJobDetail();
    }
});

function renderLoading() {
    jobsList.innerHTML = Array(5)
        .fill('<div class="skeleton h-28 rounded-xl"></div>')
        .join("");
    emptyState.classList.add("hidden");
}

function renderStats(data) {
    const parts = [];
    if (data.total_jobs) {
        parts.push(`<span class="stat-number font-bold text-ink">${data.total_jobs.toLocaleString()}</span> jobs`);
    }
    if (data.sources) {
        for (const [src, count] of Object.entries(data.sources)) {
            parts.push(`${escapeHtml(sourceInfo(src).short)}: ${count}`);
        }
    }
    if (data.last_scrapes) {
        const latest = Object.values(data.last_scrapes)
            .map(s => s.at)
            .sort()
            .pop();
        if (latest) {
            parts.push(`updated ${timeAgo(latest)}`);
        }
    }
    statsBar.innerHTML = parts.join('<span class="text-ink/20">|</span>');
}

function renderLocationOptions(locations) {
    // Keep the "All locations" option, add the rest
    const current = locationFilter.value;
    locationFilter.innerHTML = '<option value="">All locations</option>';
    locations.forEach(loc => {
        if (loc) {
            const opt = document.createElement("option");
            opt.value = loc;
            opt.textContent = loc;
            if (loc === current) opt.selected = true;
            locationFilter.appendChild(opt);
        }
    });
}

function renderGradeOptions(grades) {
    const current = gradeFilter.value;
    gradeFilter.innerHTML = '<option value="">All grades</option>';
    grades.forEach(g => {
        if (g) {
            const opt = document.createElement("option");
            opt.value = g;
            opt.textContent = g;
            if (g === current) opt.selected = true;
            gradeFilter.appendChild(opt);
        }
    });
}

// ─── Pagination ─────────────────────────────────────────────────────────────
function prevPage() {
    if (state.page > 1) {
        state.page--;
        fetchJobs();
        window.scrollTo({ top: 0, behavior: "smooth" });
    }
}

function nextPage() {
    const totalPages = Math.ceil(state.total / state.perPage);
    if (state.page < totalPages) {
        state.page++;
        fetchJobs();
        window.scrollTo({ top: 0, behavior: "smooth" });
    }
}

// ─── Helpers ────────────────────────────────────────────────────────────────
function safeUrl(url) {
    try {
        const u = new URL(url);
        return (u.protocol === "https:" || u.protocol === "http:") ? url : "#";
    } catch {
        return "#";
    }
}

function escapeHtml(str) {
    const div = document.createElement("div");
    div.textContent = str || "";
    return div.innerHTML;
}

function truncate(str, len) {
    if (!str) return "";
    return str.length > len ? str.slice(0, len).trim() + "…" : str;
}

function formatDate(isoDate) {
    if (!isoDate) return "";
    try {
        const d = new Date(isoDate + "T00:00:00");
        return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
    } catch {
        return isoDate;
    }
}

function timeAgo(dateStr) {
    try {
        const d = new Date(dateStr);
        const diff = Date.now() - d.getTime();
        const mins = Math.floor(diff / 60000);
        if (mins < 1) return "just now";
        if (mins < 60) return `${mins}m ago`;
        const hours = Math.floor(mins / 60);
        if (hours < 24) return `${hours}h ago`;
        const days = Math.floor(hours / 24);
        return `${days}d ago`;
    } catch {
        return "";
    }
}

// ─── Debounce ───────────────────────────────────────────────────────────────
function debounce(fn, ms) {
    let timer;
    return (...args) => {
        clearTimeout(timer);
        timer = setTimeout(() => fn(...args), ms);
    };
}

// ─── Event Listeners ────────────────────────────────────────────────────────
// Search input — debounced
searchInput.addEventListener("input", debounce(() => {
    state.query = searchInput.value.trim();
    state.page = 1;
    fetchJobs();
}, 300));

// Source filter pills
document.querySelectorAll("[data-source]").forEach(btn => {
    btn.addEventListener("click", () => {
        document.querySelectorAll("[data-source]").forEach(b => b.classList.remove("active"));
        btn.classList.add("active");
        state.source = btn.dataset.source;
        state.page = 1;
        fetchJobs();
    });
});

// Location filter
locationFilter.addEventListener("change", () => {
    state.location = locationFilter.value;
    state.page = 1;
    fetchJobs();
});

// Grade filter
gradeFilter.addEventListener("change", () => {
    state.grade = gradeFilter.value;
    state.page = 1;
    fetchJobs();
});

// Per-page selector
document.getElementById("per-page-select").addEventListener("change", (e) => {
    state.perPage = parseInt(e.target.value, 10);
    state.page = 1;
    fetchJobs();
});

// Sort selector
document.getElementById("sort-select").addEventListener("change", (e) => {
    state.sort = e.target.value;
    state.page = 1;
    fetchJobs();
});

// Keyboard shortcut: / to focus search
document.addEventListener("keydown", (e) => {
    if (e.key === "/" && document.activeElement !== searchInput) {
        e.preventDefault();
        searchInput.focus();
    }
});

// ─── Initialize ─────────────────────────────────────────────────────────────
// Initial load — start fetching after a short delay to let the server scrape
// On first load the DB might be empty while scrapers run in the background.
// We retry a few times with increasing delays.
async function init() {
    await fetchStats();
    await fetchJobs();

    // If no results yet (scrapers still running), retry after delays
    if (state.total === 0) {
        const retryDelays = [3000, 6000, 12000, 20000];
        for (const delay of retryDelays) {
            await new Promise(r => setTimeout(r, delay));
            await fetchJobs();
            await fetchStats();
            if (state.total > 0) break;
        }
    }
}

init();
