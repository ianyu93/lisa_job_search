const pageSize = 50;
const labels = {
  full_time: ["フルタイム", "Full-time"],
  part_time: ["パートタイム", "Part-time"],
  casual_on_call: ["不定期・呼び出し勤務", "Casual or on-call"],
  daytime: ["日中", "Daytime"],
  evening: ["夕方・夜", "Evening"],
  overnight: ["深夜・早朝", "Overnight"],
  night_unspecified: ["夜間（詳細不明）", "Night, hours unspecified"],
  fixed: ["固定シフト", "Fixed"],
  rotating: ["交代制", "Rotating"],
  flexible_by_agreement: ["応相談", "Flexible by agreement"],
  on_call: ["呼び出し勤務", "On-call"],
};
const filters = document.querySelector("#filters");
const search = document.querySelector("#search");
const employment = document.querySelector("#employment");
const shift = document.querySelector("#shift");
const schedule = document.querySelector("#schedule");
const tips = document.querySelector("#tips");
const tipInclusion = document.querySelector("#tip-inclusion");
const maxTransit = document.querySelector("#max-transit-minutes");
const dateFrom = document.querySelector("#date-from");
const dateTo = document.querySelector("#date-to");
const datePresets = [...document.querySelectorAll("[data-recent-days]")];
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
const sortOrder = document.querySelector("#sort-order");
const commuteSortOptions = document.querySelector("#commute-sort-options");
const filterFields = [search, employment, shift, schedule, tips, tipInclusion, maxTransit, dateFrom, dateTo];
const dateFormatter = new Intl.DateTimeFormat("ja-JP", { dateStyle: "long", timeZone: "UTC" });
const torontoCalendar = new Intl.DateTimeFormat("en-CA", {
  timeZone: "America/Toronto", year: "numeric", month: "2-digit", day: "2-digit",
});
const titleCollator = new Intl.Collator("ja-JP", { numeric: true, sensitivity: "base" });

let jobs = [];
let shown = pageSize;
let state = "loading";
let publishedCommutes = null;
let privateCommutes = null;
let manualSort = false;
let fileVersion = 0;

function normalize(value) {
  return value.normalize("NFKC").toLowerCase();
}

function lowestPayNumber(pay) {
  const amounts = typeof pay === "string" && normalize(pay).match(/\d+(?:,\d{3})*(?:\.\d+)?/g);
  return amounts ? Math.min(...amounts.map((amount) => Number(amount.replaceAll(",", "")))) : null;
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

function recentDates(days) {
  const { year, month, day } = Object.fromEntries(torontoCalendar.formatToParts(new Date())
    .map(({ type, value }) => [type, value]));
  const today = `${year}-${month}-${day}`;
  const first = new Date(`${today}T00:00:00Z`);
  first.setUTCDate(first.getUTCDate() - days + 1);
  return [first.toISOString().slice(0, 10), today];
}

function setRecentDates(days) {
  [dateFrom.value, dateTo.value] = recentDates(days);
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

function parseCommutes(payload, includeAddresses = false) {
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
    const address = includeAddresses && typeof record.work_address === "string" ? record.work_address.trim() : "";
    routes.set(id, { minutes, address });
  }
  if (routes.size === 0) throw new Error("No valid commute estimates");
  return { routes, day: day.label, departure };
}

function commuteFor(job) {
  return (privateCommutes ?? publishedCommutes)?.routes.get(String(job.id));
}

function compareKnown(first, second, compare) {
  if (first == null) return second == null ? 0 : 1;
  if (second == null) return -1;
  return compare(first, second);
}

function byNewest(first, second) {
  return compareKnown(first.updated_at, second.updated_at, (left, right) => right.localeCompare(left));
}

const sortModes = {
  newest: byNewest,
  oldest: (first, second) => compareKnown(first.updated_at, second.updated_at,
    (left, right) => left.localeCompare(right)),
  title: (first, second) => compareKnown(first.sortTitle, second.sortTitle, titleCollator.compare),
  "pay-lowest": (first, second) => compareKnown(first.payNumber, second.payNumber,
    (left, right) => left - right),
  "pay-highest": (first, second) => compareKnown(first.payNumber, second.payNumber,
    (left, right) => right - left),
  "commute-shortest": (first, second) => compareKnown(commuteFor(first)?.minutes, commuteFor(second)?.minutes,
    (left, right) => left - right),
  "commute-longest": (first, second) => compareKnown(commuteFor(first)?.minutes, commuteFor(second)?.minutes,
    (left, right) => right - left),
};

function jobRow(job, hasBusinesses, hasCommutes) {
  const row = textElement("tr");
  const name = job.title || "求人情報";
  const title = textElement("th", null, "job-title");
  title.scope = "row";
  const url = sourceURL(job);
  if (url) {
    const link = textElement("a", name);
    link.href = url;
    link.setAttribute("aria-label", `e-Mapleの元の投稿を見る：${name}`);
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
  const periods = job.shift_periods.map((value) => labels[value]?.[0]).filter(Boolean).join("、");
  const workHours = [periods, job.hours_and_days].filter(Boolean).join(" · ");
  const tipText = job.tips_included_in_pay === true ? "給与に含む" :
    job.with_tips === true ? "あり" : job.with_tips === false ? "なし" : "—";
  const workTypes = job.employment_types.map((value) => labels[value]?.[0]).filter(Boolean).join("、");
  const commute = commuteFor(job);
  row.append(title);
  if (hasCommutes) row.append(textElement("td", commute ? `${commute.minutes}分` : "—", "job-transit"));
  if (hasBusinesses) row.append(textElement("td", job.business_name || "記載なし"));
  row.append(textElement("td", commute?.address || job.location || "—", "job-location"));
  row.append(textElement("td", job.pay || "—", "job-pay"),
    textElement("td", workTypes || "—"), textElement("td", workHours || "—", "job-hours"),
    textElement("td", labels[job.schedule]?.[0] || "—"), textElement("td", tipText), updated);
  return row;
}

function render() {
  const hasBusinesses = jobs.some((job) => job.business_name);
  const hasCommutes = jobs.some((job) => commuteFor(job));
  businessColumn.hidden = !hasBusinesses;
  transitColumn.hidden = transitFilter.hidden = !hasCommutes;
  commuteSortOptions.hidden = commuteSortOptions.disabled = !hasCommutes;
  tableWrap.classList.toggle("has-commutes", hasCommutes);
  if (!hasCommutes) {
    maxTransit.value = "";
    if (sortOrder.value.startsWith("commute-")) manualSort = false;
  }
  if (!manualSort) sortOrder.value = hasCommutes ? "commute-shortest" : "newest";

  const commutes = privateCommutes ?? publishedCommutes;
  if (commutes && state === "ready") {
    commuteStatus.textContent = hasCommutes
      ? `公共交通機関での通勤時間の目安（${commutes.day} ${commutes.departure}出発・トロント時間）`
      : "通勤時間ファイルに現在の求人と一致するデータがありません。";
  }

  clear.hidden = state !== "ready" || filterFields.every((field) => !field.value);
  const from = dateFrom.value;
  const to = dateTo.value;
  let activeRange = "";
  for (const preset of datePresets) {
    const [start, end] = recentDates(Number(preset.dataset.recentDays));
    const active = from === start && to === end;
    preset.setAttribute("aria-pressed", String(active));
    if (active) activeRange = preset.textContent;
  }
  if (state !== "ready") return;

  const words = normalize(search.value.trim()).split(/\s+/).filter(Boolean);
  const maximum = maxTransit.value ? Number(maxTransit.value) : null;
  const matches = jobs.filter((job) => {
    const commute = commuteFor(job);
    const searchText = commute?.address ? `${job.searchText} ${normalize(commute.address)}` : job.searchText;
    const day = job.updated_at?.slice(0, 10);
    return words.every((word) => searchText.includes(word)) &&
      ((!from && !to) || (day && (!from || day >= from) && (!to || day <= to))) &&
      valuesMatch(job.employment_types, employment.value) &&
      valuesMatch(job.shift_periods, shift.value) &&
      (!schedule.value || job.schedule === schedule.value) &&
      tipsMatch(job.with_tips, tips.value) &&
      (!tipInclusion.value || (job.tips_included_in_pay === true) === (tipInclusion.value === "yes")) &&
      (maximum === null || (commute && commute.minutes <= maximum));
  });

  const compare = sortModes[sortOrder.value] ?? byNewest;
  matches.sort((first, second) => compare(first, second) || byNewest(first, second));
  list.replaceChildren(...matches.slice(0, shown).map((job) => jobRow(job, hasBusinesses, hasCommutes)));
  tableWrap.hidden = matches.length === 0;
  more.hidden = matches.length <= shown;
  empty.hidden = matches.length > 0;
  empty.textContent = jobs.length ? "条件に一致する求人がありません。" : "掲載中の求人はありません。";
  const amount = matches.length.toLocaleString("ja-JP");
  const visibleCount = Math.min(shown, matches.length).toLocaleString("ja-JP");
  const resultCount = matches.length > shown
    ? `${amount}件中${visibleCount}件を表示`
    : `${amount}件`;
  count.textContent = activeRange ? `${activeRange}：${resultCount}` : resultCount;
}

filters.addEventListener("submit", (event) => event.preventDefault());
filters.addEventListener("input", (event) => {
  if (dateFrom.value && dateTo.value && dateFrom.value > dateTo.value) {
    if (event.target === dateFrom) dateTo.value = dateFrom.value;
    if (event.target === dateTo) dateFrom.value = dateTo.value;
  }
  shown = pageSize;
  render();
});
filters.addEventListener("click", (event) => {
  const preset = event.target.closest("[data-recent-days]");
  if (!preset) return;
  if (preset.getAttribute("aria-pressed") === "true") {
    dateFrom.value = dateTo.value = "";
  } else {
    setRecentDates(Number(preset.dataset.recentDays));
  }
  shown = pageSize;
  render();
});
filters.addEventListener("reset", (event) => {
  event.preventDefault();
  for (const field of filterFields) field.value = "";
  shown = pageSize;
  render();
  search.focus();
});
sortOrder.addEventListener("change", () => {
  manualSort = true;
  shown = pageSize;
  render();
});
commuteFile.addEventListener("change", async () => {
  const file = commuteFile.files[0];
  if (!file) return;
  const version = ++fileVersion;
  try {
    const loaded = parseCommutes(JSON.parse(await file.text()), true);
    if (version !== fileVersion) return;
    privateCommutes = loaded;
    removeCommutes.hidden = false;
    shown = pageSize;
    render();
  } catch {
    if (version === fileVersion) commuteStatus.textContent = "通勤時間ファイルを読み込めませんでした。";
  } finally {
    if (version === fileVersion) commuteFile.value = "";
  }
});
removeCommutes.addEventListener("click", () => {
  fileVersion += 1;
  commuteFile.value = "";
  privateCommutes = null;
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

async function loadPublishedCommutes() {
  try {
    const response = await fetch("./commute-times.json");
    return response.ok ? parseCommutes(await response.json()) : null;
  } catch {
    return null;
  }
}

async function loadJobs() {
  try {
    const [response, estimates] = await Promise.all([fetch("./jobs.json"), loadPublishedCommutes()]);
    if (!response.ok) throw new Error(`Listings request returned ${response.status}`);
    const payload = await response.json();
    if (!Array.isArray(payload)) throw new Error("Expected a list of jobs");
    publishedCommutes = estimates;
    jobs = payload.filter((job) => job && typeof job === "object").map((job) => {
      const employmentTypes = Array.isArray(job.employment_types) ? job.employment_types : [];
      const shiftPeriods = Array.isArray(job.shift_periods) ? job.shift_periods : [];
      const businessName = typeof job.business_name === "string" ? job.business_name.trim() : "";
      return {
        ...job,
        updated_at: typeof job.updated_at === "string" && job.updated_at ? job.updated_at : null,
        sortTitle: typeof job.title === "string" ? normalize(job.title.trim()) || null : null,
        payNumber: lowestPayNumber(job.pay),
        business_name: businessName,
        employment_types: employmentTypes,
        shift_periods: shiftPeriods,
        schedule: job.schedule || "not_stated",
        searchText: normalize([
          job.title, businessName, job.location, job.pay, job.hours_and_days,
          ...employmentTypes.flatMap((value) => labels[value] ?? []),
          ...shiftPeriods.flatMap((value) => labels[value] ?? []), ...(labels[job.schedule] ?? []),
        ].filter((value) => typeof value === "string").join(" ")),
      };
    });
    state = "ready";
    render();
  } catch {
    state = "error";
    count.textContent = "求人情報を取得できませんでした";
    empty.textContent = "ページを再読み込みして、もう一度お試しください。";
    empty.hidden = false;
    tableWrap.hidden = true;
  } finally {
    list.setAttribute("aria-busy", "false");
  }
}

setRecentDates(7);
loadJobs();
