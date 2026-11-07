import { useState, useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import { IconChevronDown, IconArrowUp, IconXml, IconClose } from "../../constants/icons";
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
};

type Props = {
  taxpayer?:          TaxpayerProfile | null;
  onUpdateTaxpayer?:  (patch: Partial<TaxpayerProfile>) => void;
  apiBase?:           string;
  dbPath?:            string | null;
  refreshKey?:        number;
};

// Annual return definitions (excluding JA which has two rows)
const ANNUAL_RETURN_KEYS: { key: string; abbr: string; labelKey: string }[] = [
  { key: "uste",           abbr: "USt",              labelKey: "returns.label_uste" },
  { key: "gewst",          abbr: "GewSt",            labelKey: "returns.label_gewst" },
  { key: "kst",            abbr: "KSt",              labelKey: "returns.label_kst" },
  { key: "ebilanz",        abbr: "JA \u00b7 ELSTER",     labelKey: "returns.label_ja_elster" },
  { key: "bundesanzeiger", abbr: "JA \u00b7 Bundesanz.", labelKey: "returns.label_ja_bundesanzeiger" },
];

export function ReturnsOverview({ taxpayer, onUpdateTaxpayer, apiBase = "", dbPath, refreshKey = 0 }: Props) {
  const { t } = useTranslation();
  const currentYear = new Date().getFullYear();

  const [open,        setOpen]        = useState(true);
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
    const sub = submissions.find(s => s.type === type && s.year === year);
    const submittedAt = sub?.submitted_at;
    const xmlFilename = sub?.xml_filename;
    const label = `${abbr} ${year}`;
    return (
      <div className="flex flex-col items-center gap-0.5">
        <button
          onClick={() => done ? requestRemove(type, year, label) : requestAdd(type, year, label)}
          disabled={loading}
          title={done
            ? `${label} \u2014 ${t("returns.tooltip_submitted")} ${submittedAt ? new Date(submittedAt).toLocaleDateString() : "?"}. ${t("returns.tooltip_remove")}.`
            : `${label} ${t("returns.tooltip_mark")}`}
          className={`w-8 h-8 mx-auto rounded border-2 flex items-center justify-center text-sm font-black transition-colors ${
            done
              ? "bg-amber-400 border-amber-500 text-black hover:bg-red-100 hover:border-red-400 cursor-pointer"
              : loading
              ? "bg-amber-50 border-amber-300 text-amber-400 cursor-wait"
              : "bg-white border-amber-200 text-black/20 hover:border-amber-500 hover:text-black/50 cursor-pointer"
          }`}
        >
          {done ? "✓" : loading ? "…" : "·"}
        </button>
        {xmlFilename && (
          <button
            onClick={() => openXml(xmlFilename, label)}
            title={`XML anzeigen: ${xmlFilename}`}
            className="text-black/30 hover:text-black transition-colors"
          >
            <IconXml className="w-3 h-3" />
          </button>
        )}
      </div>
    );
  }

  function UstvaCell({ year }: { year: number }) {
    return (
      <div className={`flex gap-0.5 justify-center flex-wrap ${ustvFreq === "monthly" ? "max-w-[7rem]" : "max-w-[4.5rem]"}`}>
        {ustvaPeriods.map(p => {
          const done    = isSubmitted(p.key, year);
          const sk      = `${p.key}|${year}`;
          const loading = saving === sk;
          return (
            <button
              key={p.key}
              onClick={() => done ? requestRemove(p.key, year, `${p.label} ${year}`) : requestAdd(p.key, year, `${p.label} ${year}`)}
              disabled={loading}
              title={`${p.label} ${year} \u2014 ${done ? t("returns.tooltip_remove") : t("returns.tooltip_mark")}`}
              className={`text-[9px] font-black px-1 py-0.5 rounded border transition-colors leading-none ${
                done
                  ? "bg-amber-400 border-amber-500 text-black hover:bg-red-100 hover:border-red-400 cursor-pointer"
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

      {open && (
        <div className="border-t border-amber-200 p-4 flex flex-col gap-4">

          {/* ── Setup prompts ─────────────────────────────────────────── */}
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
                        <UstvaCell year={y} />
                      </td>
                    ))}
                  </tr>

                  {/* Annual return rows */}
                  {ANNUAL_RETURN_KEYS.map(ret => (
                    <tr key={ret.key} className="border-t border-amber-100">
                      <td className="sticky left-0 z-10 bg-white shadow-[2px_0_0_0_#fef3c7] pr-6 py-1.5 align-middle whitespace-nowrap">
                        <span className="font-black text-black">{ret.abbr}</span>
                        <span className="block text-[10px] text-black/30 font-normal">{t(ret.labelKey)}</span>
                      </td>
                      {years.map(y => (
                        <td key={y} className="px-3 py-1.5 border-l-2 border-amber-100 align-middle">
                          <AnnualCell type={ret.key} year={y} abbr={ret.abbr} />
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
            </div>
          )}

        </div>
      )}
    </div>
  );
}
