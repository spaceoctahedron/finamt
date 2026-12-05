import { useState, useEffect, useRef } from "react";
import type { CSSProperties, MouseEvent as RMouseEvent, ReactNode } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";
import {
  IconChevronDown, IconArrowUp, IconClose, IconDelete, IconCalendarCheck, IconCurrencyEur,
  IconUpload, IconFileDocument, IconFileCertificate, IconEye,
} from "../../constants/icons";
import type { TaxpayerProfile } from "../Sidebar";

// ---------------------------------------------------------------------------
// Returns Overview — Steuererklärungen auf einen Blick
// ---------------------------------------------------------------------------
type Submission = {
  type: string;
  year: number;
  submitted_at: string;
  note?: string;
  xml_filename?: string;
  use_test?: boolean;
  telenummer?: string;
  result_amount?: number | null;     // + refund received / − payment made
  copy_filename?: string | null;     // uploaded copy of what was submitted
  copy_original_name?: string | null;
  final_filename?: string | null;    // uploaded Bescheid
  final_original_name?: string | null;
};

type PopState = { type: string; year: number; label: string; rect: DOMRect; pinned: boolean };

type Props = {
  taxpayer?:          TaxpayerProfile | null;
  onUpdateTaxpayer?:  (patch: Partial<TaxpayerProfile>) => void;
  apiBase?:           string;
  dbPath?:            string | null;
  refreshKey?:        number;
  /** Hidden returns the user opted to show (keys of FREELANCE_HIDDEN_RETURNS). */
  extraReturns?:      string[];
  onToggleExtraReturn?: (key: string) => void;
  /** Individual return panels rendered as tabs next to the overview grid. */
  tabs?:              { key: string; label: string; content: ReactNode }[];
};

// Annual return definitions (excluding JA which has two rows)
const ANNUAL_RETURN_KEYS: { key: string; abbr: string; labelKey: string }[] = [
  { key: "uste",           abbr: "USt",              labelKey: "returns.label_uste" },
  { key: "gewst",          abbr: "GewSt",            labelKey: "returns.label_gewst" },
  { key: "kst",            abbr: "KSt",              labelKey: "returns.label_kst" },
  { key: "ebilanz",        abbr: "JA \u00b7 ELSTER",     labelKey: "returns.label_ja_elster" },
  { key: "bundesanzeiger", abbr: "JA \u00b7 Bundesanz.", labelKey: "returns.label_ja_bundesanzeiger" },
];

// Placeholder rows for freelancers (Freiberuflich): no GewSt / KSt / JA
const FREELANCE_RETURN_KEYS: { key: string; abbr: string; labelKey: string }[] = [
  { key: "uste", abbr: "USt", labelKey: "returns.label_uste" },
  { key: "eur",  abbr: "E\u00dcR", labelKey: "returns.label_eur" },
  { key: "est",  abbr: "ESt", labelKey: "returns.label_est" },
];

/** Returns hidden by default for freelancers; the user can opt in to each one. */
export const FREELANCE_HIDDEN_RETURNS: { key: string; abbr: string; labelKey: string }[] = [
  { key: "gewst", abbr: "GewSt", labelKey: "returns.label_gewst" },
  { key: "kst",   abbr: "KSt",   labelKey: "returns.label_kst" },
  { key: "ja",    abbr: "JA",    labelKey: "returns.hidden_ja" },
];

const annualRowByKey = (k: string) => ANNUAL_RETURN_KEYS.find(r => r.key === k)!;

export function ReturnsOverview({ taxpayer, onUpdateTaxpayer, apiBase = "", dbPath, refreshKey = 0, extraReturns = [], onToggleExtraReturn, tabs = [] }: Props) {
  const { t } = useTranslation();
  const currentYear = new Date().getFullYear();

  const [open,        setOpen]        = useState(true);
  const [tabState,    setTabState]    = useState("overview");
  const [visited,     setVisited]     = useState<Set<string>>(new Set());
  const activeTab = tabState === "overview" || tabs.some(tb => tb.key === tabState) ? tabState : "overview";
  const selectTab = (key: string) => {
    setTabState(key);
    setVisited(prev => (prev.has(key) ? prev : new Set(prev).add(key)));
  };
  const [submissions, setSubmissions] = useState<Submission[]>([]);
  const [saving,      setSaving]      = useState<string | null>(null);
  const [localStart,  setLocalStart]  = useState("");
  const [viewXml,     setViewXml]     = useState<string | null>(null);
  const [viewXmlLabel, setViewXmlLabel] = useState<string>("");

  // Confirmation dialog state
  type ConfirmState = { action: "add" | "remove"; type: string; year: number; label: string };
  const [confirm, setConfirm] = useState<ConfirmState | null>(null);

  // Derive starting year: prefer gründungsjahr, fallback to starting_year
  const startYear  = taxpayer?.gründungsjahr ?? taxpayer?.starting_year ?? null;
  const ustvFreq   = taxpayer?.ustva_frequency ?? null;
  const isFreelance = taxpayer?.rechtsform === "Freiberuflich";
  const annualRows = isFreelance
    ? [
        annualRowByKey("uste"),
        ...(extraReturns.includes("gewst") ? [annualRowByKey("gewst")] : []),
        ...(extraReturns.includes("kst")   ? [annualRowByKey("kst")]   : []),
        ...FREELANCE_RETURN_KEYS.filter(r => r.key !== "uste"),
        ...(extraReturns.includes("ja")    ? [annualRowByKey("ebilanz"), annualRowByKey("bundesanzeiger")] : []),
      ]
    : ANNUAL_RETURN_KEYS;

  // Hidden-returns popover (freelancers only)
  const [hiddenOpen, setHiddenOpen] = useState(false);
  const hiddenRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!hiddenOpen) return;
    const onDown = (e: MouseEvent) => {
      if (!hiddenRef.current?.contains(e.target as Node)) setHiddenOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setHiddenOpen(false); };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [hiddenOpen]);
  const hiddenCount = FREELANCE_HIDDEN_RETURNS.filter(r => !extraReturns.includes(r.key)).length;

  const years = startYear
    ? Array.from({ length: currentYear - startYear + 1 }, (_, i) => startYear + i)
    : [];

  // Keep the newest year (current year) in view: scroll the grid to the right
  // when it appears and whenever its width changes (years, UStVA frequency).
  const gridScrollRef = useRef<HTMLDivElement>(null);
  const gridReady = !!(startYear && ustvFreq && years.length > 0);
  useEffect(() => {
    const el = gridScrollRef.current;
    if (el) el.scrollLeft = el.scrollWidth;
  }, [open, gridReady, years.length, ustvFreq, dbPath]);

  // Load submissions whenever project/start-year changes OR a new submission was made
  // Drop data of the previous project immediately when switching
  useEffect(() => { setSubmissions([]); }, [apiBase, dbPath]);

  useEffect(() => {
    let cancelled = false;
    const qs = dbPath ? `?db=${encodeURIComponent(dbPath)}` : "";
    fetch(`${apiBase}/submissions${qs}`)
      .then(r => r.ok ? r.json() : null)
      .then(d => { if (!cancelled && d?.submissions) setSubmissions(d.submissions); })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [apiBase, dbPath, startYear, refreshKey]);

  function isSubmitted(type: string, year: number) {
    return submissions.some(s => s.type === type && s.year === year);
  }

  function requestAdd(type: string, year: number, label: string) {
    if (isSubmitted(type, year)) return;
    setConfirm({ action: "add", type, year, label });
  }

  function requestRemove(type: string, year: number, label: string) {
    setConfirm({ action: "remove", type, year, label });
  }

  async function executeConfirm(yes: boolean) {
    if (!confirm) return;
    const { action, type, year } = confirm;
    setConfirm(null);
    if (!yes) return;

    const sk = `${type}|${year}`;
    setSaving(sk);
    const qs = dbPath ? `?db=${encodeURIComponent(dbPath)}` : "";

    if (action === "add") {
      const record: Submission = { type, year, submitted_at: new Date().toISOString() };
      try {
        const res = await fetch(`${apiBase}/submissions${qs}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(record),
        });
        if (res.ok) setSubmissions(prev => [...prev, record]);
      } catch { /* ignore */ }
    } else {
      try {
        const res = await fetch(
          `${apiBase}/submissions${qs ? qs + "&" : "?"}type=${encodeURIComponent(type)}&year=${year}`,
          { method: "DELETE" },
        );
        if (res.ok) setSubmissions(prev => prev.filter(s => !(s.type === type && s.year === year)));
      } catch { /* ignore */ }
    }
    setSaving(null);
  }

  function saveStartYear() {
    const y = parseInt(localStart, 10);
    if (!isNaN(y) && y >= 1900 && y <= 2100) onUpdateTaxpayer?.({ starting_year: y });
  }

  async function openXml(filename: string, label: string) {
    const qs = dbPath ? `?db=${encodeURIComponent(dbPath)}` : "";
    try {
      const res = await fetch(`${apiBase}/submissions/file${qs ? qs + "&" : "?"}filename=${encodeURIComponent(filename)}`);
      if (res.ok) { setViewXmlLabel(label); setViewXml(await res.text()); }
    } catch { /* ignore */ }
  }

  // Detail popover: hover = preview, click = pinned
  const [pop, setPop] = useState<PopState | null>(null);
  const popRef       = useRef<HTMLDivElement>(null);
  const closeTimer   = useRef<number | null>(null);
  const uploadInput  = useRef<HTMLInputElement>(null);
  const uploadTarget = useRef<{ type: string; year: number; kind: "copy" | "final" } | null>(null);
  const [editResult,  setEditResult]  = useState(false);
  const [resultDraft, setResultDraft] = useState("");
  const [docBusy,     setDocBusy]     = useState(false);
  const [docError,    setDocError]    = useState<string | null>(null);
  const [docConfirm,  setDocConfirm]  = useState<"copy" | "final" | null>(null);

  const cancelClose = () => {
    if (closeTimer.current != null) { window.clearTimeout(closeTimer.current); closeTimer.current = null; }
  };
  const scheduleClose = () => {
    cancelClose();
    closeTimer.current = window.setTimeout(() => setPop(p => (p && !p.pinned ? null : p)), 200);
  };

  function showPop(e: RMouseEvent<HTMLElement>, type: string, year: number, label: string, pinned: boolean) {
    cancelClose();
    const rect = e.currentTarget.getBoundingClientRect();
    setPop(prev => {
      const same = !!prev && prev.type === type && prev.year === year;
      if (pinned) return same && prev!.pinned ? null : { type, year, label, rect, pinned: true };
      if (prev?.pinned && !same) return prev;            // keep a pinned popover while hovering elsewhere
      return { type, year, label, rect, pinned: same ? prev!.pinned : false };
    });
  }

  function cellHandlers(type: string, year: number, label: string, done: boolean) {
    return {
      "data-sub-cell": "",
      onMouseEnter: (e: RMouseEvent<HTMLElement>) => { if (done) showPop(e, type, year, label, false); },
      onMouseLeave: () => { if (done) scheduleClose(); },
      onClick: (e: RMouseEvent<HTMLElement>) => {
        if (done) showPop(e, type, year, label, true);
        else requestAdd(type, year, label);
      },
    };
  }

  useEffect(() => {
    if (!pop) return;
    const close = () => setPop(null);
    const onDown = (e: MouseEvent) => {
      const el = e.target as HTMLElement | null;
      if (popRef.current?.contains(el) || el?.closest?.("[data-sub-cell]")) return;
      setPop(null);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setPop(null); };
    window.addEventListener("scroll", close, true);
    window.addEventListener("resize", close);
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("scroll", close, true);
      window.removeEventListener("resize", close);
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [pop]);

  // Reset transient popover state when another cell is shown or the project changes
  useEffect(() => { setEditResult(false); setDocError(null); setDocConfirm(null); }, [pop?.type, pop?.year]);
  useEffect(() => { setPop(null); }, [apiBase, dbPath]);

  // Same record the backend treats as "the" submission: newest real one, else newest test one
  function findSub(type: string, year: number): Submission | undefined {
    const m = submissions.filter(s => s.type === type && s.year === year);
    return [...m].reverse().find(s => !s.use_test) ?? m[m.length - 1];
  }

  const eur = (n: number) => n.toLocaleString("de-DE", { style: "currency", currency: "EUR" });

  // Result computed from the receipts in the DB (UStVA periods, annual USt), keyed `type|year`
  const [calcResults, setCalcResults] = useState<Record<string, number | null>>({});
  useEffect(() => { setCalcResults({}); }, [apiBase, dbPath, refreshKey]);
  useEffect(() => {
    if (!pop) return;
    const key = `${pop.type}|${pop.year}`;
    if (key in calcResults) return;
    let cancelled = false;
    const qs = dbPath ? `&db=${encodeURIComponent(dbPath)}` : "";
    fetch(`${apiBase}/submissions/result?type=${encodeURIComponent(pop.type)}&year=${pop.year}${qs}`)
      .then(r => r.ok ? r.json() : null)
      .then(d => { if (!cancelled) setCalcResults(prev => ({ ...prev, [key]: typeof d?.amount === "number" ? d.amount : null })); })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [pop?.type, pop?.year, apiBase, dbPath, calcResults]);

  function dbQs() { return dbPath ? `&db=${encodeURIComponent(dbPath)}` : ""; }

  function openDoc(filename: string, label: string) {
    if (filename.toLowerCase().endsWith(".xml")) { openXml(filename, label); return; }
    window.open(
      `${apiBase}/submissions/file?filename=${encodeURIComponent(filename)}${dbQs()}`,
      "_blank", "noopener",
    );
  }

  async function saveResult(type: string, year: number) {
    const raw = resultDraft.trim().replace(/\s/g, "").replace("\u2212", "-");
    let val: number | null = null;
    if (raw !== "") {
      val = parseFloat(raw.includes(",") ? raw.replace(/\./g, "").replace(",", ".") : raw);
      if (isNaN(val)) return;
    }
    const qs = dbPath ? `?db=${encodeURIComponent(dbPath)}` : "";
    try {
      const res = await fetch(`${apiBase}/submissions${qs}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ type, year, result_amount: val }),
      });
      if (res.ok) { setSubmissions((await res.json()).submissions); setEditResult(false); }
    } catch { /* ignore */ }
  }

  async function uploadDoc(file: File) {
    const tgt = uploadTarget.current;
    if (!tgt) return;
    setDocBusy(true); setDocError(null);
    const fd = new FormData();
    fd.append("file", file);
    try {
      const res = await fetch(
        `${apiBase}/submissions/document?type=${encodeURIComponent(tgt.type)}&year=${tgt.year}&kind=${tgt.kind}${dbQs()}`,
        { method: "POST", body: fd },
      );
      if (res.ok) setSubmissions((await res.json()).submissions);
      else setDocError((await res.json().catch(() => null))?.detail ?? t("returns.pop_upload_failed"));
    } catch { setDocError(t("returns.pop_upload_failed")); }
    setDocBusy(false);
  }

  async function removeDoc(type: string, year: number, kind: "copy" | "final") {
    setDocConfirm(null); setDocBusy(true); setDocError(null);
    try {
      const res = await fetch(
        `${apiBase}/submissions/document?type=${encodeURIComponent(type)}&year=${year}&kind=${kind}${dbQs()}`,
        { method: "DELETE" },
      );
      if (res.ok) setSubmissions((await res.json()).submissions);
    } catch { /* ignore */ }
    setDocBusy(false);
  }

  function renderPopover() {
    if (!pop) return null;
    const sub = findSub(pop.type, pop.year);
    if (!sub) return null;

    const W = 300;
    const left = Math.min(Math.max(8, pop.rect.left + pop.rect.width / 2 - W / 2), window.innerWidth - W - 8);
    const below = window.innerHeight - pop.rect.bottom > 320;
    const style: CSSProperties = below
      ? { left, top: pop.rect.bottom + 6, width: W }
      : { left, bottom: window.innerHeight - pop.rect.top + 6, width: W };

    const pin = () => setPop(p => (p && !p.pinned ? { ...p, pinned: true } : p));
    const triggerUpload = (kind: "copy" | "final") => {
      uploadTarget.current = { type: pop.type, year: pop.year, kind };
      uploadInput.current?.click();
    };
    const calc = calcResults[`${pop.type}|${pop.year}`] ?? null;
    const res = sub.result_amount ?? calc;            // manual entry (Bescheid) wins over the computed value
    const resIsCalc = sub.result_amount == null && calc != null;
    const startEdit = () => {
      setResultDraft(res != null ? String(Math.round(res * 100) / 100).replace(".", ",") : "");
      setEditResult(true);
    };

    // Backend stores UTC without suffix; treat as UTC
    const iso = /[zZ]|[+-]\d\d:?\d\d$/.test(sub.submitted_at) ? sub.submitted_at : `${sub.submitted_at}Z`;
    const when = new Date(iso).toLocaleString("de-DE", { dateStyle: "medium", timeStyle: "short" });
    const smallBtn = "text-[10px] font-black px-2 py-0.5 rounded border border-black bg-white text-black hover:bg-amber-400 transition-colors disabled:opacity-40";
    const upBtn    = "flex items-center gap-1 text-[10px] font-black px-2 py-0.5 rounded border-2 border-amber-500 bg-amber-50 text-black hover:bg-amber-400 transition-colors disabled:opacity-40";

    // One line for a document slot (own submitted copy / final Bescheid)
    const docLine = (
      kind: "copy" | "final",
      filename: string | null | undefined,
      originalName: string | null | undefined,
      title: string,
      missingText: string,
      icon: ReactNode,
      extra?: ReactNode,
    ) => (
      <div className="flex items-center gap-2 min-w-0">
        <span className="w-4 h-4 shrink-0 flex items-center justify-center">{icon}</span>
        {filename ? (
          docConfirm === kind ? (
            <>
              <span className="flex-1 font-black text-red-700">{t("returns.pop_remove_q")}</span>
              <button className={smallBtn} onClick={() => removeDoc(pop.type, pop.year, kind)}>{t("returns.confirm_yes")}</button>
              <button className={smallBtn} onClick={() => setDocConfirm(null)}>{t("returns.confirm_no")}</button>
            </>
          ) : (
            <>
              <span className="flex-1 min-w-0 truncate font-mono" title={originalName ?? title}>{originalName ?? title}</span>
              <button
                className={`${smallBtn} flex items-center`}
                title={t("returns.pop_view")}
                aria-label={t("returns.pop_view")}
                onClick={() => openDoc(filename, `${pop.label} \u00b7 ${title}`)}
              >
                <IconEye className="w-3.5 h-3.5" />
              </button>
              {extra}
              <button className={smallBtn} disabled={docBusy} onClick={() => triggerUpload(kind)}>{t("returns.pop_replace")}</button>
              <button
                className="p-0.5 rounded border border-black bg-white hover:bg-amber-400 transition-colors"
                title={t("returns.pop_remove_doc")}
                onClick={() => setDocConfirm(kind)}
              >
                <IconClose className="w-3 h-3" />
              </button>
            </>
          )
        ) : (
          <button className={upBtn} disabled={docBusy} onClick={() => triggerUpload(kind)}>
            <IconUpload className="w-3 h-3" /> {missingText}
          </button>
        )}
      </div>
    );

    return createPortal(
      <div
        ref={popRef}
        style={style}
        className="fixed z-50 bg-white border-2 border-black shadow-[4px_4px_0_#000] rounded text-xs text-black"
        onMouseEnter={cancelClose}
        onMouseLeave={scheduleClose}
        onClick={pin}
      >
        <div className="flex items-center justify-between px-3 py-1.5 border-b-2 border-black bg-amber-50">
          <span className="font-black">
            {pop.label}
            {sub.use_test && (
              <span className="ml-2 text-[9px] font-black uppercase tracking-wider border border-black rounded px-1 py-0.5 bg-white">
                {t("returns.pop_test")}
              </span>
            )}
          </span>
          <button onClick={() => setPop(null)} className="hover:bg-amber-400 rounded p-0.5 transition-colors">
            <IconClose className="w-4 h-4" />
          </button>
        </div>

        <div className="p-3 flex flex-col gap-2.5">

          {/* 1 — submitted on */}
          <div className="flex items-center gap-2">
            <IconCalendarCheck className="w-4 h-4 shrink-0" />
            <span className="font-mono">{when}</span>
          </div>

          {/* 2 — financial result */}
          <div className="flex flex-col gap-1">
            <div className="flex items-center gap-2">
              <IconCurrencyEur className="w-4 h-4 shrink-0" />
              {editResult ? (
                <>
                  <input
                    autoFocus
                    value={resultDraft}
                    onChange={e => setResultDraft(e.target.value)}
                    onKeyDown={e => {
                      if (e.key === "Enter") saveResult(pop.type, pop.year);
                      if (e.key === "Escape") { e.stopPropagation(); setEditResult(false); }
                    }}
                    placeholder="0,00"
                    className="border border-black rounded px-2 py-0.5 w-28 font-mono text-xs focus:outline-none focus:border-amber-500"
                  />
                  <button className={smallBtn} onClick={() => saveResult(pop.type, pop.year)}>{t("returns.pop_save")}</button>
                </>
              ) : res == null ? (
                <button className={upBtn} onClick={startEdit}>{t("returns.pop_result_set")}</button>
              ) : (
                <button
                  onClick={startEdit}
                  title={t("returns.pop_result_edit")}
                  className="flex items-baseline gap-1.5 hover:underline"
                >
                  <span className={`font-black font-mono ${res < 0 ? "text-red-700" : "text-black"}`}>
                    {res > 0 ? "+" : res < 0 ? "\u2212" : ""}{eur(Math.abs(res))}
                  </span>
                  <span className="text-black/50">
                    {res > 0 ? t("returns.pop_result_refund") : res < 0 ? t("returns.pop_result_payment") : ""}
                    {resIsCalc && <span className="ml-1 text-[9px] uppercase tracking-wider">{t("returns.pop_result_calc")}</span>}
                  </span>
                </button>
              )}
            </div>
            {editResult && (
              <p className="pl-6 text-[10px] text-black/50 font-mono">{t("returns.pop_result_hint")}</p>
            )}
          </div>

          {/* 3 — what was submitted */}
          {sub.xml_filename
            ? (
              <div className="flex items-center gap-2">
                <span className="w-4 h-4 shrink-0 flex items-center justify-center"><IconFileDocument className="w-4 h-4" /></span>
                <span className="flex-1 truncate">{t("returns.pop_doc_finamt")}</span>
                <button
                  className={`${smallBtn} flex items-center`}
                  title={t("returns.pop_view")}
                  aria-label={t("returns.pop_view")}
                  onClick={() => openDoc(sub.xml_filename!, `${pop.label} \u00b7 ${t("returns.pop_doc_finamt")}`)}
                >
                  <IconEye className="w-3.5 h-3.5" />
                </button>
              </div>
            )
            : docLine(
                "copy", sub.copy_filename, sub.copy_original_name,
                t("returns.pop_doc_submitted"), t("returns.pop_doc_missing"),
                <IconFileDocument className="w-4 h-4" />,
              )}

          {/* 4 — final decision (Bescheid) */}
          {docLine(
            "final", sub.final_filename, sub.final_original_name,
            t("returns.pop_doc_final"), t("returns.pop_doc_final_missing"),
            <IconFileCertificate className="w-4 h-4" />,
          )}

          {docError && <p className="text-[10px] font-mono text-red-700">{docError}</p>}
        </div>

        <div className="px-3 py-2 border-t border-black/20">
          <button
            onClick={() => { const { type, year, label } = pop; setPop(null); requestRemove(type, year, label); }}
            className="flex items-center gap-1.5 text-[10px] font-black text-red-700 hover:underline"
          >
            <IconDelete className="w-3.5 h-3.5" /> {t("returns.pop_unmark")}
          </button>
        </div>
      </div>,
      document.body,
    );
  }

  // UStVA sub-period keys / labels
  const ustvaPeriods = ustvFreq === "monthly"
    ? Array.from({ length: 12 }, (_, i) => ({
        key: `ustva_m${String(i + 1).padStart(2, "0")}`,
        label: `M${i + 1}`,
      }))
    : Array.from({ length: 4 }, (_, i) => ({
        key: `ustva_q${i + 1}`,
        label: `Q${i + 1}`,
      }));

  // ── Cell components ──────────────────────────────────────────────────────

  function AnnualCell({ type, year, abbr }: { type: string; year: number; abbr: string }) {
    const done    = isSubmitted(type, year);
    const sk      = `${type}|${year}`;
    const loading = saving === sk;
    const label = `${abbr} ${year}`;
    const isOpen = pop?.type === type && pop.year === year;
    return (
      <div className="flex flex-col items-center gap-0.5">
        <button
          {...cellHandlers(type, year, label, done)}
          disabled={loading}
          title={done ? undefined : `${label} ${t("returns.tooltip_mark")}`}
          className={`w-8 h-8 mx-auto rounded border-2 flex items-center justify-center text-sm font-black transition-colors ${
            done
              ? `text-black cursor-pointer ${isOpen
                  ? "bg-amber-50 border-amber-500 ring-2 ring-amber-300"
                  : "bg-amber-400 border-amber-500 hover:bg-amber-50 hover:ring-2 hover:ring-amber-300"}`
              : loading
              ? "bg-amber-50 border-amber-300 text-amber-400 cursor-wait"
              : "bg-white border-amber-200 text-black/20 hover:border-amber-500 hover:text-black/50 cursor-pointer"
          }`}
        >
          {done ? "✓" : loading ? "…" : "·"}
        </button>
      </div>
    );
  }

  function UstvaCell({ year }: { year: number }) {
    return (
      <div
        className="grid gap-1 justify-center"
        style={{ gridTemplateColumns: `repeat(${ustvFreq === "monthly" ? 3 : 1}, 2rem)` }}
      >
        {ustvaPeriods.map(p => {
          const done    = isSubmitted(p.key, year);
          const sk      = `${p.key}|${year}`;
          const loading = saving === sk;
          const isOpen = pop?.type === p.key && pop.year === year;
          return (
            <button
              key={p.key}
              {...cellHandlers(p.key, year, `${p.label} ${year}`, done)}
              disabled={loading}
              title={done ? undefined : `${p.label} ${year} \u2014 ${t("returns.tooltip_mark")}`}
              className={`w-8 h-6 flex items-center justify-center text-[10px] font-black rounded border transition-colors leading-none ${
                done
                  ? `text-black cursor-pointer ${isOpen
                      ? "bg-amber-50 border-amber-500 ring-2 ring-amber-300"
                      : "bg-amber-400 border-amber-500 hover:bg-amber-50 hover:ring-2 hover:ring-amber-300"}`
                  : loading
                  ? "bg-amber-50 border-amber-300 text-amber-400 cursor-wait"
                  : "bg-white border-amber-200 text-black/25 hover:border-amber-500 hover:text-black cursor-pointer"
              }`}
            >
              {p.label}
            </button>
          );
        })}
      </div>
    );
  }

  // ── Render ────────────────────────────────────────────────────────────────
  return (
    <div className="bg-white border-2 border-amber-400 rounded">

      {/* Hidden file input shared by the detail popover (copy / Bescheid upload) */}
      <input
        ref={uploadInput}
        type="file"
        accept=".pdf,.xml,.png,.jpg,.jpeg,.txt"
        className="hidden"
        onChange={e => {
          const f = e.target.files?.[0];
          e.target.value = "";
          if (f) uploadDoc(f);
        }}
      />
      {renderPopover()}

      {/* XML viewer modal for submitted returns */}
      {viewXml && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60">
          <div className="relative bg-white border-2 border-black rounded w-[90vw] max-w-4xl h-[80vh] flex flex-col shadow-[4px_4px_0_#000]">
            <div className="flex items-center justify-between px-4 py-2 border-b-2 border-black bg-amber-50">
              <span className="text-xs font-black uppercase tracking-wider">ELSTER XML · {viewXmlLabel}</span>
              <button
                onClick={() => setViewXml(null)}
                className="text-[10px] font-black px-2 py-1 rounded border border-black hover:bg-black hover:text-white transition-colors flex items-center gap-1"
              >
                <IconClose className="w-3.5 h-3.5" /> Schließen
              </button>
            </div>
            <pre className="flex-1 overflow-auto p-4 text-[10px] font-mono text-black leading-relaxed whitespace-pre select-all">
              {viewXml}
            </pre>
          </div>
        </div>
      )}

      {/* Confirmation dialog */}
      {confirm && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/40"
          onClick={() => executeConfirm(false)}
        >
          <div
            className="bg-white border-2 border-black shadow-[4px_4px_0_#000] rounded p-5 w-72 flex flex-col gap-4"
            onClick={e => e.stopPropagation()}
          >
            <p className="text-sm font-black text-black">
              {confirm.action === "add"
                ? <>{t("returns.confirm_add")}<br /><span className="font-mono text-xs text-black/60 font-normal">{confirm.label}</span></>
                : <>{t("returns.confirm_remove")}<br /><span className="font-mono text-xs text-black/60 font-normal">{confirm.label}</span></>}
            </p>
            <div className="flex gap-3 justify-end">
              <button
                onClick={() => executeConfirm(false)}
                className="px-4 py-1.5 text-xs font-black rounded border-2 border-black/20 bg-white text-black/60 hover:border-black/40 transition-colors"
              >
                {t("returns.confirm_no")}
              </button>
              <button
                onClick={() => executeConfirm(true)}
                className={`px-4 py-1.5 text-xs font-black rounded border-2 transition-colors ${
                  confirm.action === "add"
                    ? "bg-black border-black text-amber-400 hover:bg-black/80"
                    : "bg-red-500 border-red-500 text-white hover:bg-red-600"
                }`}
              >
                {t("returns.confirm_yes")}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Panel header */}
      <button
        className="w-full flex items-center justify-between px-4 py-3 hover:bg-amber-50 transition-colors text-left"
        onClick={() => setOpen(v => !v)}
      >
        <div>
          <h3 className="text-black text-sm font-black tracking-wide">{t("returns.title")}</h3>
          <p className="text-[10px] text-black font-mono mt-0.5">
            {t("returns.subtitle")}
          </p>
        </div>
        <IconChevronDown className={`w-4 h-4 text-black shrink-0 transition-transform ${open ? "rotate-180" : ""}`} />
      </button>

      {open && tabs.length > 0 && (
        <div className="border-t border-amber-200 px-4 py-3 flex flex-wrap gap-2">
          {[{ key: "overview", label: t("returns.tab_overview") }, ...tabs].map(tb => (
            <button
              key={tb.key}
              type="button"
              onClick={() => selectTab(tb.key)}
              className={`px-4 py-1.5 text-xs font-black uppercase tracking-wider border-2 rounded transition-colors cursor-pointer ${
                activeTab === tb.key
                  ? "bg-black text-amber-400 border-black"
                  : "bg-white text-black border-amber-400 hover:bg-amber-50"
              }`}
            >
              {tb.label}
            </button>
          ))}
        </div>
      )}

      {open && activeTab === "overview" && (
        <div className="border-t border-amber-200 p-4 flex flex-col gap-4">

          {/* Setup prompts */}
          {(!startYear || !ustvFreq) && (
          <div className="flex flex-wrap gap-x-8 gap-y-4 items-center border border-amber-200 bg-amber-50 rounded p-3">

            {!startYear && (
              <div className="flex flex-col gap-1.5">
                <span className="text-[10px] font-black uppercase tracking-wider text-black/50">
                  {t("returns.setup_start_year_label")}
                </span>
                <div className="flex gap-2">
                  <input
                    type="number"
                    value={localStart}
                    onChange={e => setLocalStart(e.target.value)}
                    onKeyDown={e => e.key === "Enter" && saveStartYear()}
                    placeholder={t("returns.setup_start_year_placeholder")}
                    min={1990}
                    max={2100}
                    className="border border-black/20 rounded px-2 py-1 text-xs font-mono w-24 focus:outline-none focus:border-amber-400"
                  />
                  <button
                    onClick={saveStartYear}
                    className="bg-black text-amber-400 text-xs font-black px-3 py-1 rounded hover:bg-black/80 transition-colors"
                  >
                    {t("returns.setup_save")}
                  </button>
                </div>
                <p className="text-[9px] text-black/40 font-mono">
                  {t("returns.setup_start_year_hint")}
                </p>
              </div>
            )}

            {/* UStVA frequency: chosen here once; afterwards it is a badge in the UStVA row */}
            {!ustvFreq && (
            <div className="flex items-center gap-3">
              <span className="text-[10px] font-black uppercase tracking-wider text-black/50 whitespace-nowrap">
                {t("returns.setup_ustva_freq_label")}
              </span>
              <div className="flex gap-2">
                {(["monthly", "quarterly"] as const).map(f => (
                  <button
                    key={f}
                    onClick={() => onUpdateTaxpayer?.({ ustva_frequency: f })}
                    className="border-2 border-amber-400 bg-white text-black text-xs font-black px-3 py-1 rounded hover:bg-amber-50 transition-colors"
                  >
                    {f === "monthly" ? t("returns.setup_freq_monthly") : t("returns.setup_freq_quarterly")}
                  </button>
                ))}
              </div>
            </div>
            )}
          </div>
          )}

          {/* ── Hint when start year set but frequency missing ─────────── */}
          {startYear && !ustvFreq && (
            <p className="text-xs font-mono text-black/40 flex items-center gap-1">
              <IconArrowUp className="w-3.5 h-3.5 shrink-0" /> {t("returns.hint_missing_freq")}
            </p>
          )}

          {/* ── Main grid ─────────────────────────────────────────────── */}
          {startYear && ustvFreq && years.length > 0 && (
            <div ref={gridScrollRef} className="overflow-x-auto">
              <table className="border-collapse text-xs min-w-max">
                <thead>
                  <tr>
                    <th className="sticky left-0 z-10 bg-white shadow-[2px_0_0_0_#fef3c7] text-left text-[10px] font-black uppercase tracking-wider text-black/40 pb-2 pr-6 whitespace-nowrap">
                      {t("returns.col_return")}
                    </th>
                    {years.map(y => (
                      <th
                        key={y}
                        className="text-center text-[10px] font-black uppercase tracking-wider text-black pb-2 px-3 whitespace-nowrap border-l-2 border-amber-100"
                      >
                        {y}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>

                  {/* UStVA row */}
                  <tr className="border-t-2 border-amber-200">
                    <td className="sticky left-0 z-10 bg-white shadow-[2px_0_0_0_#fef3c7] pr-6 py-2 align-middle whitespace-nowrap">
                      <span className="font-black text-black">UStVA</span>
                      <button
                        type="button"
                        onClick={() => onUpdateTaxpayer?.({ ustva_frequency: ustvFreq === "monthly" ? "quarterly" : "monthly" })}
                        title={t("returns.tooltip_switch_freq")}
                        className="ml-1.5 align-middle border border-amber-500 bg-amber-400 text-black text-[10px] font-black px-1.5 py-0.5 rounded hover:bg-amber-500 transition-colors cursor-pointer"
                      >
                        {ustvFreq === "monthly" ? t("returns.freq_monthly") : t("returns.freq_quarterly")}
                      </button>
                      <span className="block text-[10px] text-black/30 font-normal">{t("returns.ustva_label")}</span>
                    </td>
                    {years.map(y => (
                      <td key={y} className="px-3 py-2 border-l-2 border-amber-100 align-middle">
                        {UstvaCell({ year: y })}
                      </td>
                    ))}
                  </tr>

                  {/* Annual return rows */}
                  {annualRows.map(ret => (
                    <tr key={ret.key} className="border-t border-amber-100">
                      <td className="sticky left-0 z-10 bg-white shadow-[2px_0_0_0_#fef3c7] pr-6 py-1.5 align-middle whitespace-nowrap">
                        <span className="font-black text-black">{ret.abbr}</span>
                        <span className="block text-[10px] text-black/30 font-normal">{t(ret.labelKey)}</span>
                      </td>
                      {years.map(y => (
                        <td key={y} className="px-3 py-1.5 border-l-2 border-amber-100 align-middle">
                          {AnnualCell({ type: ret.key, year: y, abbr: ret.abbr })}
                        </td>
                      ))}
                    </tr>
                  ))}

                </tbody>
              </table>
            </div>
          )}

          {/* Legend */}
          {startYear && ustvFreq && (
            <div className="flex items-center gap-4 pt-1 border-t border-amber-100">
              <div className="flex items-center gap-1.5">
                <span className="w-5 h-5 rounded border-2 bg-amber-400 border-amber-500 text-black text-[9px] font-black flex items-center justify-center">✓</span>
                <span className="text-[10px] text-black/50 font-mono">{t("returns.legend_submitted")}</span>
              </div>
              <div className="flex items-center gap-1.5">
                <span className="w-5 h-5 rounded border-2 bg-white border-amber-200 text-black/20 text-[9px] font-black flex items-center justify-center">·</span>
                <span className="text-[10px] text-black/50 font-mono">{t("returns.legend_pending")}</span>
              </div>
              {isFreelance && (
                <>
                  <span className="text-black/30">·</span>
                  <div ref={hiddenRef} className="relative">
                    <button
                      type="button"
                      onClick={() => setHiddenOpen(o => !o)}
                      className="flex items-center gap-1 text-[10px] font-mono text-black/50 hover:text-black underline underline-offset-2 cursor-pointer"
                    >
                      {hiddenCount > 0
                        ? t("returns.hidden_toggle", { count: hiddenCount })
                        : t("returns.hidden_toggle_none")}
                      <IconChevronDown className={`w-3 h-3 transition-transform ${hiddenOpen ? "rotate-180" : ""}`} />
                    </button>
                    {hiddenOpen && (
                      <div className="absolute left-0 bottom-full mb-2 z-30 w-72 bg-white border-2 border-black shadow-[4px_4px_0_#000] rounded p-3 flex flex-col gap-2">
                        <p className="text-[10px] font-black uppercase tracking-wider text-black">
                          {t("returns.hidden_title", { rechtsform: taxpayer?.rechtsform })}
                        </p>
                        <p className="text-[10px] font-mono text-black/60">{t("returns.hidden_hint")}</p>
                        {FREELANCE_HIDDEN_RETURNS.map(r => (
                          <label key={r.key} className="flex items-start gap-2 cursor-pointer">
                            <input
                              type="checkbox"
                              checked={extraReturns.includes(r.key)}
                              onChange={() => onToggleExtraReturn?.(r.key)}
                              className="mt-0.5 w-3.5 h-3.5 accent-amber-500 cursor-pointer"
                            />
                            <span className="flex flex-col leading-tight">
                              <span className="text-xs font-black text-black">{r.abbr}</span>
                              <span className="text-[10px] text-black/50">{t(r.labelKey)}</span>
                            </span>
                          </label>
                        ))}
                      </div>
                    )}
                  </div>
                </>
              )}
            </div>
          )}

        </div>
      )}

      {/* Return tabs — mounted on first visit, then kept (hidden) to preserve their state */}
      {open && tabs.map(tb => (
        (activeTab === tb.key || visited.has(tb.key)) && (
          <div key={tb.key} className={activeTab === tb.key ? "border-t border-amber-200" : "hidden"}>
            {tb.content}
          </div>
        )
      ))}
    </div>
  );
}
