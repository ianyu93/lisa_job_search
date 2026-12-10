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
const maxTransit = document.querySelector("#max-transit-minutes");
const transitFilter = document.querySelector("#transit-filter");
const transitColumn = document.querySelector("#transit-column");
const businessColumn = document.querySelector("#business-column");
const commuteFile = document.querySelector("#commute-file");
const commuteStatus = document.querySelector("#commute-status");
const removeCommutes = document.querySelector("#remove-commutes");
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
let commutes = null;
let fileVersion = 0;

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

function parseCommutes(payload) {
  const day = displayDate(payload?.service_date);
  const departure = payload?.departure_time;
  const records = payload?.routes;
  if (!day || day.day !== payload.service_date ||
      new Date(`${day.day}T00:00:00Z`).toISOString().slice(0, 10) !== day.day ||
      typeof departure !== "string" || !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(departure) ||
      !records || typeof records !== "object" || Array.isArray(records)) {
    throw new Error("Invalid commute file");
  }
  const routes = new Map();
  for (const [id, record] of Object.entries(records)) {
    const minutes = record?.transit_minutes;
    if (!/^\d+$/.test(id) || !Number.isSafeInteger(minutes) || minutes < 0) continue;
    const address = typeof record.work_address === "string" ? record.work_address.trim() : "";
    routes.set(id, { minutes, address });
  }
  if (routes.size === 0) throw new Error("No valid commute estimates");
  return { routes, day: day.label, departure };
}

function commuteFor(job) {
  return commutes?.routes.get(String(job.id));
}

function jobRow(job, hasBusinesses, hasCommutes) {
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
  const commute = commuteFor(job);
  row.append(title);
  if (hasBusinesses) row.append(textElement("td", job.business_name || "Not stated"));
  row.append(textElement("td", commute?.address || job.location || "—"));
  if (hasCommutes) row.append(textElement("td", commute ? `${commute.minutes} min` : "—", "job-transit"));
  row.append(textElement("td", job.pay || "—"),
    textElement("td", workTypes || "—"), textElement("td", workHours || "—"),
    textElement("td", labels[job.schedule] || "—"), textElement("td", tipText), updated);
  return row;
}

function render() {
  const hasBusinesses = jobs.some((job) => job.business_name);
  const hasCommutes = jobs.some((job) => commuteFor(job));
  businessColumn.hidden = !hasBusinesses;
  transitColumn.hidden = transitFilter.hidden = !hasCommutes;
  tableWrap.classList.toggle("has-commutes", hasCommutes);
  if (!hasCommutes) maxTransit.value = "";
  if (commutes && state === "ready") {
    commuteStatus.textContent = hasCommutes
      ? `Scheduled transit estimates for ${commutes.day} at ${commutes.departure} Toronto time.`
      : "The commute file has no matches in these listings.";
  }

  const selections = [search, employment, shift, schedule, tips, tipInclusion, maxTransit];
  clear.hidden = state !== "ready" || selections.every((field) => !field.value);
  if (state !== "ready") return;

  const words = normalize(search.value.trim()).split(/\s+/).filter(Boolean);
  const maximum = maxTransit.value ? Number(maxTransit.value) : null;
  const matches = jobs.filter((job) => {
    const commute = commuteFor(job);
    const searchText = commute?.address ? `${job.searchText} ${normalize(commute.address)}` : job.searchText;
    return words.every((word) => searchText.includes(word)) &&
      valuesMatch(job.employment_types, employment.value) &&
      valuesMatch(job.shift_periods, shift.value) &&
      (!schedule.value || job.schedule === schedule.value) &&
      tipsMatch(job.with_tips, tips.value) &&
      (!tipInclusion.value || (job.tips_included_in_pay === true) === (tipInclusion.value === "yes")) &&
      (maximum === null || (commute && commute.minutes <= maximum));
  });

  list.replaceChildren(...matches.slice(0, shown).map((job) => jobRow(job, hasBusinesses, hasCommutes)));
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
commuteFile.addEventListener("change", async () => {
  const file = commuteFile.files[0];
  if (!file) return;
  const version = ++fileVersion;
  try {
    const loaded = parseCommutes(JSON.parse(await file.text()));
    if (version !== fileVersion) return;
    commutes = loaded;
    removeCommutes.hidden = false;
    shown = pageSize;
    render();
  } catch {
    if (version === fileVersion) commuteStatus.textContent = "Couldn’t read that commute file.";
  } finally {
    if (version === fileVersion) commuteFile.value = "";
  }
});
removeCommutes.addEventListener("click", () => {
  fileVersion += 1;
  commuteFile.value = "";
  commutes = null;
  commuteStatus.textContent = "";
  removeCommutes.hidden = true;
  shown = pageSize;
  render();
  commuteFile.focus();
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
      const businessName = typeof job.business_name === "string" ? job.business_name.trim() : "";
      return {
        ...job,
        business_name: businessName,
        employment_types: employmentTypes,
        shift_periods: shiftPeriods,
        schedule: job.schedule || "not_stated",
        searchText: normalize([
          job.title, businessName, job.location, job.pay, job.hours_and_days,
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
