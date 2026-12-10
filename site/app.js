const pageSize = 50;
const labels = {
  full_time: "Full-time",
  part_time: "Part-time",
  casual_on_call: "Casual or on-call",
  daytime: "Daytime",
  evening: "Evening",
  overnight: "Overnight",
  night_unspecified: "Night, hours unspecified",
  fixed: "Fixed",
  rotating: "Rotating",
  flexible_by_agreement: "Flexible by agreement",
  on_call: "On-call",
};
const filters = document.querySelector("#filters");
const search = document.querySelector("#search");
const employment = document.querySelector("#employment");
const shift = document.querySelector("#shift");
const schedule = document.querySelector("#schedule");
const tips = document.querySelector("#tips");
const tipInclusion = document.querySelector("#tip-inclusion");
const list = document.querySelector("#job-list");
const tableWrap = document.querySelector("#table-wrap");
const count = document.querySelector("#result-count");
const empty = document.querySelector("#empty");
const clear = document.querySelector("#clear-filters");
const more = document.querySelector("#load-more");
const dateFormatter = new Intl.DateTimeFormat("en-CA", { dateStyle: "medium", timeZone: "UTC" });

let jobs = [];
let shown = pageSize;
let state = "loading";

function normalize(value) {
  return value.normalize("NFKC").toLowerCase();
}

function textElement(tag, text, className) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  return element;
}

function displayDate(value) {
  const day = /^\d{4}-\d{2}-\d{2}/.exec(value ?? "")?.[0];
  if (!day) return null;
  const date = new Date(`${day}T00:00:00Z`);
  return Number.isNaN(date.getTime()) ? null : { day, label: dateFormatter.format(date) };
}

function sourceURL(job) {
  const id = String(job.id);
  if (!/^\d+$/.test(id)) return null;
  const expected = `https://em-canada.com/classified/${id}`;
  return job.url === expected ? expected : null;
}

function valuesMatch(values, selected) {
  if (!selected) return true;
  return selected === "unknown" ? values.length === 0 : values.includes(selected);
}

function tipsMatch(value, selected) {
  if (selected === "yes") return value === true;
  if (selected === "no") return value === false;
  if (selected === "unknown") return value == null;
  return true;
}

function jobRow(job) {
  const row = textElement("tr");
  const name = job.title || "Job listing";
  const title = textElement("th", null, "job-title");
  title.scope = "row";
  const url = sourceURL(job);
  if (url) {
    const link = textElement("a", name);
    link.href = url;
    link.setAttribute("aria-label", `View original e-Maple post: ${name}`);
    title.append(link);
  } else {
    title.textContent = name;
  }

  const date = displayDate(job.updated_at);
  const updated = textElement("td", date ? null : "—", "job-date");
  if (date) {
    const time = textElement("time", date.label);
    time.dateTime = date.day;
    updated.append(time);
  }
  const periods = job.shift_periods.map((value) => labels[value]).filter(Boolean).join(", ");
  const workHours = [periods, job.hours_and_days].filter(Boolean).join(" · ");
  const tipText = job.tips_included_in_pay === true ? "Included in pay" :
    job.with_tips === true ? "Offered" : job.with_tips === false ? "No tips" : "—";
  const workTypes = job.employment_types.map((value) => labels[value]).filter(Boolean).join(", ");
  row.append(title, textElement("td", job.location || "—"), textElement("td", job.pay || "—"),
    textElement("td", workTypes || "—"), textElement("td", workHours || "—"),
    textElement("td", labels[job.schedule] || "—"), textElement("td", tipText), updated);
  return row;
}

function render() {
  const selections = [search, employment, shift, schedule, tips, tipInclusion];
  clear.hidden = state !== "ready" || selections.every((field) => !field.value);
  if (state !== "ready") return;

  const words = normalize(search.value.trim()).split(/\s+/).filter(Boolean);
  const matches = jobs.filter((job) =>
    words.every((word) => job.searchText.includes(word)) &&
    valuesMatch(job.employment_types, employment.value) &&
    valuesMatch(job.shift_periods, shift.value) &&
    (!schedule.value || job.schedule === schedule.value) &&
    tipsMatch(job.with_tips, tips.value) &&
    (!tipInclusion.value || (job.tips_included_in_pay === true) === (tipInclusion.value === "yes"))
  );

  list.replaceChildren(...matches.slice(0, shown).map(jobRow));
  tableWrap.hidden = matches.length === 0;
  more.hidden = matches.length <= shown;
  empty.hidden = matches.length > 0;
  empty.textContent = jobs.length ? "No listings match your filters." : "There are no listings to show yet.";
  const amount = matches.length.toLocaleString("en-CA");
  const visibleCount = Math.min(shown, matches.length).toLocaleString("en-CA");
  count.textContent = matches.length > shown
    ? `Showing ${visibleCount} of ${amount} jobs`
    : `${amount} ${matches.length === 1 ? "job" : "jobs"}`;
}

filters.addEventListener("submit", (event) => event.preventDefault());
filters.addEventListener("input", () => {
  shown = pageSize;
  render();
});
filters.addEventListener("reset", () => {
  shown = pageSize;
  requestAnimationFrame(() => {
    render();
    search.focus();
  });
});
more.addEventListener("click", () => {
  const firstNew = shown;
  shown += pageSize;
  render();
  const row = list.children[firstNew];
  if (row) {
    row.tabIndex = -1;
    row.focus();
  }
});

async function loadJobs() {
  try {
    const response = await fetch("./jobs.json");
    if (!response.ok) throw new Error(`Listings request returned ${response.status}`);
    const payload = await response.json();
    if (!Array.isArray(payload)) throw new Error("Expected a list of jobs");
    jobs = payload.filter((job) => job && typeof job === "object").map((job) => {
      const employmentTypes = Array.isArray(job.employment_types) ? job.employment_types : [];
      const shiftPeriods = Array.isArray(job.shift_periods) ? job.shift_periods : [];
      return {
        ...job,
        employment_types: employmentTypes,
        shift_periods: shiftPeriods,
        schedule: job.schedule || "not_stated",
        searchText: normalize([
          job.title, job.location, job.pay, job.hours_and_days,
          ...employmentTypes.map((value) => labels[value]),
          ...shiftPeriods.map((value) => labels[value]), labels[job.schedule],
        ].filter((value) => typeof value === "string").join(" ")),
      };
    });
    jobs.sort((first, second) => String(second.updated_at ?? "").localeCompare(String(first.updated_at ?? "")));
    state = "ready";
    render();
  } catch {
    state = "error";
    count.textContent = "Listings unavailable";
    empty.textContent = "Couldn’t load the listings. Refresh the page to try again.";
    empty.hidden = false;
    tableWrap.hidden = true;
  } finally {
    list.setAttribute("aria-busy", "false");
  }
}

loadJobs();
